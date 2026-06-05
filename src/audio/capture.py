"""Audio capture from microphone or system loopback."""

import logging
import threading
import time
from enum import Enum
from typing import Optional, Callable

import numpy as np

try:
    import pyaudio
    HAS_PYAUDIO = True
    FORMAT = pyaudio.paInt16       # 16-bit PCM — most widely supported
except ImportError:
    HAS_PYAUDIO = False
    FORMAT = None                  # set lazily; start() raises a clear error

from .ring_buffer import RingBuffer
from .device_manager import device_manager, AudioDevice

logger = logging.getLogger(__name__)

# Audio format constants
SAMPLE_RATE = 16000                 # ASR target rate (iFlytek / Whisper expect 16kHz)
CHANNELS = 1
CHUNK_SIZE = 1024                   # Samples per callback (~64ms at 16kHz)


class AudioSource(Enum):
    MICROPHONE = "mic"
    SYSTEM = "system"


def _find_supported_rate(pyaudio_obj, device_index: int, target: int) -> int:
    """Find a sample rate actually supported by the device, closest to target.

    PyAudio raises if we ask for 16000 on a device that only does 44100/48000
    (this is the common case for built-in macOS microphones). Whatever rate we
    pick here, the capture callback resamples to SAMPLE_RATE before downstream
    use, so the only goal is to choose a rate the hardware will actually open.

    Returns the chosen capture rate.
    """
    standard_rates = [8000, 11025, 16000, 22050, 44100, 48000, 96000]
    # Try the target first
    try:
        ok = pyaudio_obj.is_format_supported(
            target, input_device=device_index,
            input_channels=CHANNELS, input_format=FORMAT,
        )
        if ok:
            return target
    except Exception:
        pass
    # Fallback: try each standard rate, nearest to target first
    for rate in sorted(standard_rates, key=lambda r: abs(r - target)):
        try:
            ok = pyaudio_obj.is_format_supported(
                rate, input_device=device_index,
                input_channels=CHANNELS, input_format=FORMAT,
            )
            if ok:
                logger.info("Device does not support %d Hz — capturing at %d Hz (will resample)", target, rate)
                return rate
        except Exception:
            continue
    # Last resort: use the device's reported default rate (always openable on macOS)
    try:
        info = pyaudio_obj.get_device_info_by_index(device_index)
        default_rate = int(info.get("defaultSampleRate", target))
        if default_rate > 0:
            logger.info("Falling back to device default rate %d Hz (will resample)", default_rate)
            return default_rate
    except Exception:
        pass
    logger.warning("Could not determine supported rate — using %d (may fail)", target)
    return target


def _resample_linear(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample mono float32 audio from src_rate to dst_rate via linear interpolation.

    No external dependency (avoids scipy). Quality is more than sufficient for
    speech recognition. Returns float32 audio at dst_rate.
    """
    if src_rate == dst_rate or len(audio) == 0:
        return audio
    dst_len = int(round(len(audio) * dst_rate / src_rate))
    if dst_len <= 0:
        return np.array([], dtype=np.float32)
    # Map each output sample back to a fractional input index
    src_index = np.linspace(0.0, len(audio) - 1, dst_len)
    resampled = np.interp(src_index, np.arange(len(audio)), audio)
    return resampled.astype(np.float32)


class AudioCapture:
    """Captures audio from microphone or system loopback.

    Runs a PyAudio stream in a background thread and writes captured
    audio to a RingBuffer for downstream processing.
    """

    def __init__(
        self,
        source: AudioSource = AudioSource.MICROPHONE,
        sample_rate: int = SAMPLE_RATE,
        buffer_capacity_seconds: float = 15.0,
    ):
        """
        Args:
            source: Audio input source (mic or system loopback).
            sample_rate: Target sample rate in Hz (16000 for Whisper).
            buffer_capacity_seconds: Ring buffer capacity.
        """
        self.source = source
        self.sample_rate = sample_rate
        self.buffer = RingBuffer(
            capacity_seconds=buffer_capacity_seconds,
            sample_rate=sample_rate,
        )
        self._effective_rate = sample_rate  # actual rate after negotiation

        self._stream = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._device_index: Optional[int] = None
        self._on_error: Optional[Callable[[str], None]] = None

        # Runtime stats for GUI monitoring (thread-safe enough for GUI reads)
        self.current_rms: float = 0.0
        self.total_chunks: int = 0
        self._rms_alpha: float = 0.3

        # Diagnostics
        self._diagnostic: str = ""
        self._pyaudio_ref = None  # keep alive for thread lifetime

    @property
    def diagnostic(self) -> str:
        """Human-readable diagnostic string for the audio monitor."""
        return self._diagnostic

    @property
    def current_level_percent(self) -> int:
        """Current audio level 0-100 for the level meter."""
        level = min(100, int(self.current_rms * 600))  # int16 has higher range
        return max(0, level)

    def set_error_callback(self, callback: Callable[[str], None]):
        self._on_error = callback

    def set_device(self, device_index: int):
        self._device_index = device_index

    def start(self):
        if self._running:
            logger.warning("Audio capture already running")
            return

        if not HAS_PYAUDIO:
            msg = (
                "PyAudio is not installed — cannot capture microphone audio.\n"
                "Install it with:  pip install pyaudio\n"
                "On macOS you must first install PortAudio:  brew install portaudio"
            )
            self._diagnostic = "PyAudio not installed"
            logger.error(msg)
            if self._on_error:
                self._on_error(msg)
            return

        self._running = True
        self._diagnostic = "Starting..."
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        logger.info("Audio capture started (source=%s)", self.source.value)

    def stop(self):
        self._running = False
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception as e:
                logger.warning("Error closing stream: %s", e)
            self._stream = None

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

        logger.info("Audio capture stopped")

    # ── Device selection ────────────────────────────────────────

    def _select_device(self, pa) -> Optional[int]:
        """Select an input device, scanning all available devices."""
        if self._device_index is not None:
            self._diagnostic = f"Using device index {self._device_index}"
            return self._device_index

        # System audio
        if self.source == AudioSource.SYSTEM:
            loopback_devices = device_manager.find_loopback_devices()
            if loopback_devices:
                idx = loopback_devices[0].index
                self._diagnostic = f"Loopback: {loopback_devices[0].name}"
                return idx
            logger.warning("No loopback device — falling back to microphone")
            self.source = AudioSource.MICROPHONE

        # Scan all devices with input channels
        candidates = []
        device_manager.refresh()  # ensure fresh list
        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
                if info.get("maxInputChannels", 0) >= 1:
                    candidates.append((i, info))
            except Exception:
                pass

        if not candidates:
            self._diagnostic = "NO input devices found on this system"
            return None

        # Prefer the system default
        try:
            default_info = pa.get_default_input_device_info()
            default_idx = default_info.get("index")
            if default_idx is not None:
                for idx, info in candidates:
                    if idx == default_idx:
                        self._diagnostic = f"Default: {info.get('name', '?')}"
                        return idx
        except Exception:
            pass

        # Fallback: first available
        idx, info = candidates[0]
        self._diagnostic = f"First available: {info.get('name', '?')}"
        return idx

    def _audio_callback(self, in_data, frame_count, time_info, status):
        """PyAudio stream callback — called from audio thread."""
        if status:
            logger.debug("Audio callback status flags: %s", status)

        if in_data and self._running:
            # Convert int16 → float32 for downstream
            audio_i16 = np.frombuffer(in_data, dtype=np.int16)
            audio_f32 = audio_i16.astype(np.float32) / 32768.0

            # Resample from the device's capture rate to the 16kHz the buffer
            # and ASR expect. Built-in mics (esp. on macOS) rarely run at 16kHz,
            # so without this the audio would be the wrong speed/pitch and ASR
            # would return garbage or nothing.
            if self._effective_rate != self.sample_rate:
                audio_f32 = _resample_linear(
                    audio_f32, self._effective_rate, self.sample_rate
                )

            self.buffer.write(audio_f32)

            # RMS for the GUI meter (use float32 range)
            rms = float(np.sqrt(np.mean(np.square(audio_f32))))
            self.current_rms = (
                self._rms_alpha * rms + (1 - self._rms_alpha) * self.current_rms
            )
            self.total_chunks += 1

        return (None, pyaudio.paContinue)

    def _capture_loop(self):
        """Main capture loop — runs in background thread."""
        pa = None
        try:
            pa = pyaudio.PyAudio()
            self._pyaudio_ref = pa

            device_index = self._select_device(pa)
            if device_index is None:
                self._diagnostic = "No input device"
                if self._on_error:
                    self._on_error("No audio input device found. Connect a microphone and restart.")
                return

            device_info = pa.get_device_info_by_index(device_index)
            name = device_info.get("name", "?")
            max_ch = device_info.get("maxInputChannels", 0)
            self._diagnostic = f"Device: {name}"

            # Negotiate sample rate
            self._effective_rate = _find_supported_rate(pa, device_index, self.sample_rate)

            logger.info(
                "Opening stream: device=[%d] %s, ch=%d, rate=%d, format=int16",
                device_index, name, max_ch, self._effective_rate,
            )

            self._stream = pa.open(
                format=FORMAT,
                channels=CHANNELS,
                rate=self._effective_rate,
                input=True,
                input_device_index=device_index,
                frames_per_buffer=CHUNK_SIZE,
                stream_callback=self._audio_callback,
            )
            self._diagnostic = f"Stream active: {name}"
            self._stream.start_stream()

            # Block while running
            while self._running and self._stream and self._stream.is_active():
                time.sleep(0.1)

        except Exception as e:
            msg = f"Audio error: {e}"
            self._diagnostic = msg
            logger.error(msg)
            if self._on_error:
                self._on_error(msg)
        finally:
            if self._stream:
                try: self._stream.stop_stream()
                except Exception: pass
                try: self._stream.close()
                except Exception: pass
                self._stream = None
            if pa:
                try: pa.terminate()
                except Exception: pass
                self._pyaudio_ref = None

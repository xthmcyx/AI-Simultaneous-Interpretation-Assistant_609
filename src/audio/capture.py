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
INITIAL_CHANNELS = 1                # Preferred: single-channel capture
CHUNK_SIZE = 1024                   # Samples per callback (~64ms at 16kHz)


class AudioSource(Enum):
    MICROPHONE = "mic"
    SYSTEM = "system"


def _find_supported_rate(pyaudio_obj, device_index: int, target: int, channels: int = INITIAL_CHANNELS) -> int:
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
            input_channels=channels, input_format=FORMAT,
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
                input_channels=channels, input_format=FORMAT,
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


def _get_host_name(pa, device_info: dict) -> str:
    """Return the host API name for a device (e.g. 'Windows DirectSound')."""
    host_api = device_info.get("hostApi", -1)
    if host_api >= 0:
        try:
            host_info = pa.get_host_api_info_by_index(host_api)
            return host_info.get("name", "unknown")
        except Exception:
            pass
    return "unknown"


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

        # Actual channel count used to open the stream (may differ from
        # INITIAL_CHANNELS when the device only works with multi-channel input).
        self._actual_channels: int = INITIAL_CHANNELS

        # Runtime stats for GUI monitoring (thread-safe enough for GUI reads)
        self.current_rms: float = 0.0
        self.total_chunks: int = 0
        self._rms_alpha: float = 0.3

        # Zero-data detection — helps diagnose Windows silent-mic problems
        self._zero_chunk_count: int = 0
        self._non_zero_chunk_count: int = 0
        self._max_observed_rms: float = 0.0
        self._silence_warning_emitted: bool = False
        self._zero_consecutive: int = 0

        # Diagnostics
        self._diagnostic: str = ""
        self._pyaudio_ref = None  # keep alive for thread lifetime

    @property
    def diagnostic(self) -> str:
        """Human-readable diagnostic string for the audio monitor.

        When zero-data is detected, the string includes actionable info
        to help users (especially on Windows) self-troubleshoot.
        """
        base = self._diagnostic
        # Append zero-data warning when the stream is active but silent
        if self._zero_consecutive > 0 and self.total_chunks > 10:
            secs = self._zero_consecutive * CHUNK_SIZE / SAMPLE_RATE
            base += (
                f" ⚠ 已连续 {secs:.0f} 秒无声音 — "
                "请检查麦克风权限、设备选择或切换主机API"
            )
        return base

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
        # Signal the read loop to exit, then wait for the capture thread to
        # finish. The thread closes the stream itself (in _capture_loop's
        # finally), so we never close it from another thread while a blocking
        # read is in flight — that avoids a teardown race / crash.
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

        # Safety net: if the thread didn't close the stream (e.g. join timed
        # out), close it here.
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception as e:
                logger.warning("Error closing stream: %s", e)
            self._stream = None

        logger.info("Audio capture stopped")

    # ── Device selection ────────────────────────────────────────

    def _select_device(self, pa) -> Optional[int]:
        """Select an input device, preferring DirectSound with native 16kHz.

        On Windows, MME host often returns silence for multi-channel microphone
        arrays (Intel Smart Sound Technology), and WASAPI usually forces 48000 Hz
        (causing resampling overhead and ring-buffer overflow). DirectSound with
        full channel count + downmix is the most reliable combination.

        Sets self._actual_channels to the device's max input channels so
        multi-channel arrays work natively.
        """
        specified_index = self._device_index

        # System audio
        if self.source == AudioSource.SYSTEM:
            loopback_devices = device_manager.find_loopback_devices()
            if loopback_devices:
                idx = loopback_devices[0].index
                self._diagnostic = f"Loopback: {loopback_devices[0].name}"
                return idx
            logger.warning("No loopback device — falling back to microphone")
            self.source = AudioSource.MICROPHONE

        device_manager.refresh()

        # Get the default input device name as match anchor
        default_name = ""
        try:
            default_info = pa.get_default_input_device_info()
            default_name = (default_info.get("name") or "").lower()
        except Exception:
            pass

        # If user explicitly chose a device, build its info and return it
        if specified_index is not None:
            try:
                info = pa.get_device_info_by_index(specified_index)
                max_ch = info.get("maxInputChannels", 1)
                name = info.get("name", str(specified_index))
                host_name = _get_host_name(pa, info)
                self._diagnostic = f"Device: {name} [{host_name}]"
                self._actual_channels = max_ch
                logger.info(
                    "Using specified device [%d] %s (%d ch, %s)",
                    specified_index, name, max_ch, host_name,
                )
                return specified_index
            except Exception:
                logger.warning(
                    "Specified device %d unavailable — auto-detecting",
                    specified_index,
                )
                self._device_index = None

        # Auto-detect: score candidates by rate match + host API
        candidates = self._score_candidates(pa)

        if not candidates:
            self._diagnostic = "NO input devices found on this system"
            return None

        # Prefer candidate matching the system default device name
        best = candidates[0]
        if default_name:
            sig = default_name[:25]
            top_score = best[0]
            for c in candidates:
                if c[0] > top_score + 0.3:
                    break
                if sig in c[3].lower():
                    best = c
                    break
            else:
                for c in candidates:
                    if sig in c[3].lower():
                        best = c
                        break

        idx, max_ch, name = best[1], best[2], best[3]
        # Get host API name for the auto-selected device for diagnostics
        host_name = ""
        try:
            info = pa.get_device_info_by_index(idx)
            host_name = f" [{_get_host_name(pa, info)}]"
        except Exception:
            pass
        self._diagnostic = f"Device: {name}{host_name}"
        self._actual_channels = max_ch
        return idx

    @staticmethod
    def _score_candidates(pa) -> list[tuple[float, int, int, str]]:
        """Build and score all input-capable devices.

        Lower score = better. Factors:
          - DirectSound and WASAPI preferred over MME/WDM-KS
          - Default sample rate closer to SAMPLE_RATE (16000 Hz) preferred
          - Multi-channel is a slight bonus (for array downmix)
        """
        candidates: list[tuple[float, int, int, str]] = []
        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
            except Exception:
                continue
            max_ch = info.get("maxInputChannels", 0)
            if max_ch < 1:
                continue
            host_name = _get_host_name(pa, info)
            name = info.get("name", "")
            default_rate = int(info.get("defaultSampleRate", 44100))

            hn = host_name.lower()
            if "directsound" in hn:
                host_base = 0.0
            elif "wasapi" in hn and "wdm-ks" not in hn:
                host_base = 0.1
            elif "mme" in hn:
                host_base = 1.0
            else:
                host_base = 2.0

            rate_penalty = abs(default_rate - SAMPLE_RATE) / SAMPLE_RATE
            ch_bonus = -0.01 * max(0, max_ch - 1)

            # Penalize Bluetooth mics (AirPods etc.): when used as input, macOS
            # switches them to the Hands-Free profile — 16kHz telephone-quality
            # audio that badly hurts ASR accuracy. Prefer the built-in mic.
            # (Still selectable manually from the toolbar dropdown.)
            nm = name.lower()
            bt_penalty = 3.0 if any(
                k in nm for k in ("airpods", "bluetooth", "hands-free", "handsfree")
            ) else 0.0

            score = host_base + rate_penalty + ch_bonus + bt_penalty
            candidates.append((score, i, max_ch, name))

        candidates.sort(key=lambda x: x[0])
        return candidates

    def _process_chunk(self, in_data):
        """Process one captured audio chunk (called from our own read thread)."""
        if in_data and self._running:
            # Convert int16 → float32
            audio_i16 = np.frombuffer(in_data, dtype=np.int16)
            audio_f32 = audio_i16.astype(np.float32) / 32768.0

            # Downmix multi-channel to mono (average all channels).
            # Microphone arrays with n channels deliver interleaved samples:
            #   [ch0_s0, ch1_s0, ..., chN_s0, ch0_s1, ch1_s1, ..., chN_s1, ...]
            # We reshape to (total_samples, n_channels) and mean across columns.
            ch = self._actual_channels
            if ch > 1 and len(audio_f32) >= ch:
                audio_f32 = audio_f32.reshape(-1, ch).mean(axis=1)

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

            # ── Zero-data detection (Windows silent-mic troubleshooting) ──
            # Track consecutive zero-chunks to detect when the mic is
            # connected but delivering silence (common on Windows with MME
            # multi-channel arrays or stale device preferences).
            if rms < 1e-8:
                self._zero_chunk_count += 1
                self._zero_consecutive += 1
            else:
                self._non_zero_chunk_count += 1
                self._zero_consecutive = 0
                if rms > self._max_observed_rms:
                    self._max_observed_rms = rms

            # Emit a warning after ~3 seconds of continuous silence
            SILENCE_THRESHOLD_CHUNKS = 50  # ~3.2s at 64ms/chunk
            if (
                self._zero_consecutive >= SILENCE_THRESHOLD_CHUNKS
                and not self._silence_warning_emitted
            ):
                self._silence_warning_emitted = True
                logger.warning(
                    "Zero audio for %d consecutive chunks (~%.1fs) — "
                    "microphone may be muted, in use by another app, or "
                    "device index is stale. Try: (1) Select a different "
                    "mic in the toolbar dropdown, (2) Check Windows mic "
                    "privacy settings, (3) Click 'Refresh Devices'.",
                    self._zero_consecutive,
                    self._zero_consecutive * CHUNK_SIZE / SAMPLE_RATE,
                )
            elif self._zero_consecutive == 0 and self._silence_warning_emitted:
                # Audio returned — reset warning so we can alert again later
                self._silence_warning_emitted = False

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
            host_name = _get_host_name(pa, device_info)
            self._diagnostic = f"Device: {name} [{host_name}]"

            self._effective_rate = _find_supported_rate(
                pa, device_index, self.sample_rate, channels=self._actual_channels,
            )
            self._open_stream(pa, device_index, name, self._actual_channels)
            self._stream.start_stream()

            self._diagnostic = (
                f"Stream active: {name} ({self._actual_channels}ch"
                f"@{self._effective_rate}Hz) [{host_name}]"
            )
            logger.info(
                "Audio stream opened: [%d] %s, %dch @ %dHz",
                device_index, name, self._actual_channels, self._effective_rate,
            )

            # Actively pull audio on THIS thread (blocking read). Each read
            # returns ~64ms of audio, so we re-check self._running frequently
            # and shut down promptly without CoreAudio calling into Python.
            while self._running and self._stream is not None:
                try:
                    data = self._stream.read(
                        CHUNK_SIZE, exception_on_overflow=False
                    )
                except Exception as e:
                    if not self._running:
                        break
                    logger.debug("Audio read error (continuing): %s", e)
                    continue
                if data:
                    self._process_chunk(data)

        except Exception as e:
            msg = f"Audio error: {e}"
            self._diagnostic = msg
            logger.error(msg)
            if self._on_error:
                self._on_error(msg)
        finally:
            self._close_stream()
            if pa:
                try: pa.terminate()
                except Exception: pass
                self._pyaudio_ref = None

    def _open_stream(self, pa, device_index: int, name: str, channels: int):
        """Open the PyAudio input stream."""
        logger.info(
            "Opening stream: device=[%d] %s, ch=%d, rate=%d, format=int16",
            device_index, name, channels, self._effective_rate,
        )
        # Blocking mode (NO stream_callback): we pull audio ourselves from a
        # plain Python thread via stream.read(). Callback mode lets CoreAudio's
        # realtime IO thread call back into Python and take the GIL, which
        # crashes with SIGTRAP on macOS when that thread is torn down (e.g.
        # AirPods switching to 16kHz comms mode). Blocking mode avoids it.
        self._stream = pa.open(
            format=FORMAT,
            channels=channels,
            rate=self._effective_rate,
            input=True,
            input_device_index=device_index,
            frames_per_buffer=CHUNK_SIZE,
        )

    def _close_stream(self):
        """Safely close the audio stream."""
        if self._stream:
            try:
                self._stream.stop_stream()
            except Exception:
                pass
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None

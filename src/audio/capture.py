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
except ImportError:
    HAS_PYAUDIO = False

from .ring_buffer import RingBuffer
from .device_manager import device_manager, AudioDevice

logger = logging.getLogger(__name__)

# Audio format constants
FORMAT = pyaudio.paFloat32
CHANNELS = 1
SAMPLE_RATE = 16000  # Whisper works best at 16kHz
CHUNK_SIZE = 1024    # Samples per callback


class AudioSource(Enum):
    MICROPHONE = "mic"
    SYSTEM = "system"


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
            sample_rate: Sample rate in Hz (16000 recommended for Whisper).
            buffer_capacity_seconds: Ring buffer capacity.
        """
        self.source = source
        self.sample_rate = sample_rate
        self.buffer = RingBuffer(
            capacity_seconds=buffer_capacity_seconds,
            sample_rate=sample_rate,
        )

        self._stream: Optional[pyaudio.Stream] = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._device_index: Optional[int] = None
        self._on_error: Optional[Callable[[str], None]] = None

        # Runtime stats for GUI monitoring
        self.current_rms: float = 0.0
        self.total_chunks: int = 0
        self._rms_alpha: float = 0.3  # smoothing factor for RMS meter

    @property
    def current_level_percent(self) -> int:
        """Current audio level 0-100 for the level meter."""
        # RMS of silence is ~0.001, normal speech ~0.1-0.3, clipping 0.5+
        level = min(100, int(self.current_rms * 300))
        return max(0, level)

    def set_error_callback(self, callback: Callable[[str], None]):
        """Set a callback for error notifications."""
        self._on_error = callback

    def set_device(self, device_index: int):
        """Set the audio input device by index."""
        self._device_index = device_index

    def start(self):
        """Start audio capture."""
        if self._running:
            logger.warning("Audio capture already running")
            return

        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        logger.info("Audio capture started (source=%s)", self.source.value)

    def stop(self):
        """Stop audio capture."""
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

    def _select_device(self, pyaudio_instance) -> Optional[int]:
        """Select the appropriate audio device."""
        if self._device_index is not None:
            return self._device_index

        if self.source == AudioSource.SYSTEM:
            loopback_devices = device_manager.find_loopback_devices()
            if loopback_devices:
                return loopback_devices[0].index
            logger.warning(
                "No loopback device found, falling back to microphone"
            )
            self.source = AudioSource.MICROPHONE

        default = device_manager.get_default_input_device()
        if default:
            return default.index

        return None

    def _audio_callback(self, in_data, frame_count, time_info, status):
        """PyAudio stream callback - called from audio thread."""
        if status:
            logger.debug("Audio callback status: %s", status)

        if in_data and self._running:
            audio_array = np.frombuffer(in_data, dtype=np.float32)
            self.buffer.write(audio_array)

            # Update RMS level for the GUI meter
            rms = float(np.sqrt(np.mean(np.square(audio_array))))
            self.current_rms = (
                self._rms_alpha * rms + (1 - self._rms_alpha) * self.current_rms
            )
            self.total_chunks += 1

        return (None, pyaudio.paContinue)

    def _capture_loop(self):
        """Main capture loop running in background thread."""
        try:
            pyaudio_instance = pyaudio.PyAudio()
            device_index = self._select_device(pyaudio_instance)

            if device_index is None:
                error_msg = "No audio input device available"
                logger.error(error_msg)
                if self._on_error:
                    self._on_error(error_msg)
                return

            device_info = pyaudio_instance.get_device_info_by_index(device_index)
            logger.info(
                "Using audio device: %s (channels=%d, rate=%d)",
                device_info.get("name", "Unknown"),
                device_info.get("maxInputChannels", 0),
                int(device_info.get("defaultSampleRate", 0)),
            )

            # Use supported sample rate
            supported_rate = int(device_info.get("defaultSampleRate", SAMPLE_RATE))
            if supported_rate != self.sample_rate:
                logger.info(
                    "Device sample rate %d differs from target %d, using %d",
                    supported_rate,
                    self.sample_rate,
                    self.sample_rate,
                )

            self._stream = pyaudio_instance.open(
                format=FORMAT,
                channels=CHANNELS,
                rate=self.sample_rate,
                input=True,
                input_device_index=device_index,
                frames_per_buffer=CHUNK_SIZE,
                stream_callback=self._audio_callback,
            )

            self._stream.start_stream()

            # Keep thread alive while stream is active
            while self._running and self._stream.is_active():
                time.sleep(0.1)

        except Exception as e:
            error_msg = f"Audio capture error: {e}"
            logger.error(error_msg)
            if self._on_error:
                self._on_error(error_msg)
        finally:
            if self._stream:
                try:
                    self._stream.stop_stream()
                    self._stream.close()
                except Exception:
                    pass
            try:
                pyaudio_instance.terminate()
            except Exception:
                pass

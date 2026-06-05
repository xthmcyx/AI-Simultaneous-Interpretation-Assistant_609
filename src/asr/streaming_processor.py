"""Streaming ASR processor with built-in VAD and chunk-based transcription.

Provides real-time speech recognition using faster-whisper directly,
with a built-in streaming strategy that accumulates audio and periodically
transcribes the buffer to extract newly committed text.

The buffer grows up to max_segment_length, then resets. Each transcription
pass produces text; text that persists across consecutive passes is
considered "committed" (stable), implementing a simple LocalAgreement-like policy.
"""

import logging
import threading
import time
from typing import Optional, Callable

import numpy as np

from .engine import ASRSegment

logger = logging.getLogger(__name__)


class StreamingASRProcessor:
    """Real-time streaming ASR with Voice Activity Detection.

    Uses faster-whisper directly for chunk-based streaming transcription.
    Implements a simple stability policy: text that appears in consecutive
    transcription passes is considered committed and emitted as a segment.
    """

    def __init__(
        self,
        model_size: str = "distil-large-v3",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "en",
        min_chunk_size: float = 1.0,
        max_segment_length: float = 15.0,
        vad_enabled: bool = True,
        vad_aggressiveness: int = 2,
    ):
        """
        Args:
            model_size: Whisper model size (tiny, base, small, medium, large-v3, turbo, distil-large-v3).
            device: cpu or cuda.
            compute_type: int8, float16, float32.
            language: Source language code.
            min_chunk_size: Minimum audio chunk size in seconds before processing.
            max_segment_length: Maximum segment length in seconds before forced flush.
            vad_enabled: Enable voice activity detection to skip silence.
            vad_aggressiveness: VAD mode 0-3 (higher = more aggressive).
        """
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.min_chunk_size = min_chunk_size
        self.max_segment_length = max_segment_length
        self.vad_enabled = vad_enabled
        self.vad_aggressiveness = vad_aggressiveness

        # Internal state
        self._model = None
        self._vad = None
        self._running = False
        self._buffer = np.array([], dtype=np.float32)
        self._sample_rate = 16000
        self._processed_time = 0.0
        self._segment_counter = 0

        # Stability tracking for word-level self-correction
        self._last_text = ""        # Previous transcription pass result
        self._last_committed = ""   # Text already committed (emitted)
        self._pending_text = ""     # Text seen only once (not yet stable)

        # Callbacks
        self._on_segment: Optional[Callable[[ASRSegment], None]] = None
        self._on_partial: Optional[Callable[[str], None]] = None

    def set_segment_callback(self, callback: Callable[[ASRSegment], None]):
        """Set callback for finalized speech segments."""
        self._on_segment = callback

    def set_partial_callback(self, callback: Callable[[str], None]):
        """Set callback for partial (uncommitted) transcription."""
        self._on_partial = callback

    def start(self):
        """Initialize and start the streaming ASR processor."""
        if self._running:
            return

        logger.info("Starting streaming ASR processor...")

        # Load faster-whisper model
        from faster_whisper import WhisperModel

        logger.info(
            "Loading Whisper model: %s (device=%s, compute=%s)",
            self.model_size, self.device, self.compute_type,
        )
        start = time.perf_counter()

        try:
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                num_workers=2,
            )
        except Exception as e:
            error_msg = str(e)
            if "CERTIFICATE" in error_msg or "SSL" in error_msg or "ConnectError" in error_msg:
                logger.warning(
                    "SSL certificate error downloading model. "
                    "Retrying with SSL verification disabled..."
                )
                self._apply_ssl_workaround()
                # Retry once
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    num_workers=2,
                )
            else:
                raise

        elapsed = time.perf_counter() - start
        logger.info("Model loaded in %.1f seconds", elapsed)

        # Initialize VAD if enabled
        if self.vad_enabled:
            try:
                import webrtcvad
                self._vad = webrtcvad.Vad(self.vad_aggressiveness)
                logger.info("VAD enabled (aggressiveness=%d)", self.vad_aggressiveness)
            except (ImportError, ModuleNotFoundError):
                logger.warning("webrtcvad not available, VAD disabled")
                self._vad = None
                self.vad_enabled = False

        self._running = True
        self._buffer = np.array([], dtype=np.float32)
        self._processed_time = 0.0
        self._last_text = ""
        self._last_committed = ""
        self._pending_text = ""

        logger.info("Streaming ASR processor started")

    def stop(self):
        """Stop the streaming ASR processor."""
        if not self._running:
            return

        # Flush remaining buffer
        if len(self._buffer) > 512:
            self._force_flush()

        self._running = False
        self._model = None
        self._vad = None
        logger.info("Streaming ASR processor stopped")

    def add_audio(self, audio: np.ndarray):
        """Add audio data to the processing buffer.

        Args:
            audio: Float32 numpy array at 16kHz.
        """
        if len(audio) > 0:
            self._buffer = np.concatenate([self._buffer, audio])

    def process(self) -> list[ASRSegment]:
        """Process buffered audio and return newly committed segments.

        Should be called periodically (e.g., every 0.5-1.0 seconds).

        Strategy:
        1. When buffer reaches min_chunk_size seconds, transcribe the full buffer
        2. Compare new transcription with previous to find stable (committed) text
        3. Emit committed text as segments
        4. Force-flush when buffer exceeds max_segment_length

        Returns:
            List of newly finalized ASRSegment objects.
        """
        min_samples = int(self.min_chunk_size * self._sample_rate)
        if not self._running or self._model is None or len(self._buffer) < min_samples:
            return []

        # Check if we should force-flush (buffer too large)
        max_samples = int(self.max_segment_length * self._sample_rate)
        force_flush = len(self._buffer) >= max_samples

        # Take a snapshot of the current buffer
        chunk = self._buffer.copy()

        # VAD filtering (but keep original buffer intact for context)
        vad_filtered = self._apply_vad(chunk)
        if vad_filtered is not None and len(vad_filtered) < 512:
            # Almost entirely silence — keep accumulating
            return []

        # Use VAD-filtered audio for transcription if available
        transcribe_audio = vad_filtered if vad_filtered is not None else chunk

        segments = []
        try:
            # Transcribe the current buffer
            full_text = self._transcribe(transcribe_audio)

            if not full_text:
                return []

            # Emit partial text for display
            if self._on_partial:
                self._on_partial(full_text)

            # Find newly committed text via stability check
            # Text is committed if it appeared in the previous pass AND this pass
            committed_text = self._find_committed(full_text)

            if committed_text:
                self._segment_counter += 1

                # Estimate timestamps
                chunk_duration = len(chunk) / self._sample_rate
                seg_start = self._processed_time
                seg_end = self._processed_time + chunk_duration

                seg = ASRSegment(
                    text=committed_text.strip(),
                    start_time=seg_start,
                    end_time=seg_end,
                    is_final=True,
                    confidence=0.85,
                )

                if self._on_segment:
                    self._on_segment(seg)
                segments.append(seg)

                # Update committed tracking
                self._last_committed = full_text

                # Trim buffer: remove audio up to the committed point
                # (approximate: remove proportionally)
                if not force_flush:
                    trim_samples = int(len(self._buffer) * 0.5)  # Trim ~half
                    self._buffer = self._buffer[trim_samples:]
                    self._processed_time += trim_samples / self._sample_rate

            # Force flush: clear buffer entirely
            if force_flush:
                self._processed_time += len(self._buffer) / self._sample_rate
                self._buffer = np.array([], dtype=np.float32)
                self._last_text = ""
                self._last_committed = ""

        except Exception as e:
            logger.error("Streaming ASR processing error: %s", e)

        return segments

    def _transcribe(self, audio: np.ndarray) -> str:
        """Transcribe audio using faster-whisper.

        Args:
            audio: Float32 numpy array at 16kHz.

        Returns:
            Transcribed text.
        """
        if len(audio) < 512:
            return ""

        try:
            segments, info = self._model.transcribe(
                audio,
                language=self.language,
                beam_size=5,
                vad_filter=True,
                without_timestamps=True,
                condition_on_previous_text=False,
            )

            # Concatenate all segments
            texts = [seg.text.strip() for seg in segments if seg.text.strip()]
            return " ".join(texts)

        except Exception as e:
            logger.error("Transcription error: %s", e)
            return ""

    def _find_committed(self, current_text: str) -> str:
        """Find the stable (committed) prefix of the current text.

        Uses a simple prefix-matching heuristic:
        - Text that's identical to the previous pass is committed
        - Text that starts with the same prefix as last time has that prefix committed

        Returns:
            The newly committed text (not including previously committed text).
        """
        # Store current text for next comparison
        prev_text = self._last_text
        self._last_text = current_text

        if not current_text:
            return ""

        # If identical to previous, the new portion beyond last_committed is committed
        if current_text == prev_text:
            if current_text.startswith(self._last_committed):
                new_text = current_text[len(self._last_committed):].strip()
                return new_text
            return ""

        # Find common prefix with previous text
        common_len = 0
        for i, (c1, c2) in enumerate(zip(current_text, prev_text)):
            if c1 == c2:
                common_len = i + 1
            else:
                break

        common_prefix = current_text[:common_len].strip() if common_len > 0 else ""

        # The committed part is the common prefix beyond what was already committed
        if common_prefix and common_prefix.startswith(self._last_committed):
            new_text = common_prefix[len(self._last_committed):].strip()
            if new_text:
                return new_text

        # If no common prefix found (or all already committed), check if
        # the entire current text appears to be stable (same length as previous)
        if len(current_text) >= len(prev_text) and prev_text:
            # Previous text might have been stable
            return ""

        return ""

    def _force_flush(self):
        """Force-emit all remaining buffered text as a segment."""
        if len(self._buffer) < 512:
            self._buffer = np.array([], dtype=np.float32)
            return

        text = self._transcribe(self._buffer)
        if text:
            self._segment_counter += 1

            seg = ASRSegment(
                text=text.strip(),
                start_time=self._processed_time,
                end_time=self._processed_time + len(self._buffer) / self._sample_rate,
                is_final=True,
                confidence=0.8,
            )
            if self._on_segment:
                self._on_segment(seg)

        self._buffer = np.array([], dtype=np.float32)
        self._last_text = ""
        self._last_committed = ""

    def _apply_vad(self, audio: np.ndarray) -> Optional[np.ndarray]:
        """Apply Voice Activity Detection to filter silence.

        Args:
            audio: Float32 audio samples at 16kHz.

        Returns:
            Audio with only voice frames, or None if VAD is disabled.
        """
        if self._vad is None or len(audio) == 0:
            return None  # None means "not filtered"

        try:
            # VAD operates on 16-bit PCM, 30ms frames
            frame_duration_ms = 30
            frame_size = int(self._sample_rate * frame_duration_ms / 1000)

            # Convert float32 to int16
            int16_audio = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)

            voice_frames = []
            for i in range(0, len(int16_audio) - frame_size + 1, frame_size):
                frame = int16_audio[i : i + frame_size]
                if self._vad.is_speech(frame.tobytes(), self._sample_rate):
                    voice_frames.append(audio[i : i + frame_size])

            if voice_frames:
                result = np.concatenate(voice_frames)
                # If more than 90% was silent, return empty
                if len(result) < len(audio) * 0.1:
                    return np.array([], dtype=np.float32)
                return result
            return np.array([], dtype=np.float32)

        except Exception as e:
            logger.debug("VAD error: %s", e)
            return None  # Fall back to unfiltered

    @staticmethod
    def _apply_ssl_workaround():
        """Patch HTTP libraries to skip SSL verification.

        Modifies httpx, ssl, urllib3, and requests modules in-place
        so that huggingface_hub can download models on systems with
        broken CA bundles.
        """
        import os, ssl
        ssl._create_default_https_context = ssl._create_unverified_context
        os.environ.setdefault("HF_HUB_DISABLE_SSL_VERIFY", "1")

        # Patch httpx Client.__init__ in-place (huggingface_hub uses httpx)
        try:
            import httpx
            _orig_client_init = httpx.Client.__init__
            def _patched_client_init(self, *args, **kwargs):
                kwargs.setdefault("verify", False)
                _orig_client_init(self, *args, **kwargs)
            httpx.Client.__init__ = _patched_client_init

            _orig_async_init = httpx.AsyncClient.__init__
            def _patched_async_init(self, *args, **kwargs):
                kwargs.setdefault("verify", False)
                _orig_async_init(self, *args, **kwargs)
            httpx.AsyncClient.__init__ = _patched_async_init
        except ImportError:
            pass

        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
        try:
            import requests
            requests.packages.urllib3.disable_warnings(
                requests.packages.urllib3.exceptions.InsecureRequestWarning
            )
        except Exception:
            pass

    @property
    def buffer_duration(self) -> float:
        """Current buffer duration in seconds."""
        return len(self._buffer) / self._sample_rate

    @property
    def is_running(self) -> bool:
        return self._running

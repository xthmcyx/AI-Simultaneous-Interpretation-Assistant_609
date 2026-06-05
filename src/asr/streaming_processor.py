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

    All transcription runs in a dedicated background thread so the GUI
    thread is never blocked by the Whisper model inference.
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
        self._last_text = ""
        self._last_committed = ""
        self._pending_text = ""

        # Transcription runs on its own thread so it never blocks the GUI
        self._transcribe_lock = threading.Lock()
        self._transcribe_thread: Optional[threading.Thread] = None
        self._latest_result: list[ASRSegment] = []
        self._result_ready = threading.Event()

        # Callbacks
        self._on_segment: Optional[Callable[[ASRSegment], None]] = None
        self._on_partial: Optional[Callable[[str], None]] = None

    def set_segment_callback(self, callback: Callable[[ASRSegment], None]):
        self._on_segment = callback

    def set_partial_callback(self, callback: Callable[[str], None]):
        self._on_partial = callback

    # ── Lifecycle ──────────────────────────────────────────────────

    def start(self):
        if self._running:
            return

        logger.info("Starting streaming ASR processor...")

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
                logger.warning("SSL error, retrying with verification disabled...")
                self._apply_ssl_workaround()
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

        # VAD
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

        # Start background transcription thread
        self._transcribe_thread = threading.Thread(
            target=self._transcribe_loop, daemon=True, name="ASR-transcribe"
        )
        self._transcribe_thread.start()

        logger.info("Streaming ASR processor started")

    def stop(self):
        if not self._running:
            return
        self._running = False
        self._result_ready.set()  # unblock the transcribe thread
        if len(self._buffer) > 512:
            self._force_flush()
        self._model = None
        self._vad = None
        logger.info("Streaming ASR processor stopped")

    # ── Audio input (called from the ASR feeder thread) ────────────

    def add_audio(self, audio: np.ndarray):
        if len(audio) > 0:
            with self._transcribe_lock:
                self._buffer = np.concatenate([self._buffer, audio])

    # ── Result collector (called from the ASR feeder thread) ───────

    def collect_results(self) -> list[ASRSegment]:
        """Return any segments produced by the background transcribe thread.

        This is non-blocking: it checks whether a new result is ready
        and returns [] immediately if not.
        """
        if self._result_ready.is_set():
            with self._transcribe_lock:
                results = list(self._latest_result)
                self._latest_result.clear()
            self._result_ready.clear()
            return results
        return []

    # ── Background transcribe loop (NEVER blocks the caller) ───────

    def _transcribe_loop(self):
        """Runs in a dedicated thread, transcribes buffered audio."""
        logger.info("Transcribe thread started")
        while self._running:
            try:
                # Take a snapshot of the buffer (needs enough audio)
                with self._transcribe_lock:
                    min_samples = int(self.min_chunk_size * self._sample_rate)
                    if len(self._buffer) < min_samples:
                        time.sleep(0.15)
                        continue
                    chunk = self._buffer.copy()
                    max_samples = int(self.max_segment_length * self._sample_rate)
                    force_flush = len(chunk) >= max_samples

                # VAD
                vad_filtered = self._apply_vad(chunk)
                if vad_filtered is not None and len(vad_filtered) < 512:
                    time.sleep(0.15)
                    continue

                transcribe_audio = vad_filtered if vad_filtered is not None else chunk

                # ── THIS IS THE HEAVY CALL (blocking, but on its own thread) ──
                full_text = self._transcribe(transcribe_audio)
                # ─────────────────────────────────────────────────────────────

                if not full_text:
                    time.sleep(0.15)
                    continue

                # Emit partial for GUI
                if self._on_partial:
                    self._on_partial(full_text)

                # Stability check
                committed_text = self._find_committed(full_text)

                segments = []
                if committed_text:
                    self._segment_counter += 1
                    chunk_duration = len(chunk) / self._sample_rate
                    seg = ASRSegment(
                        text=committed_text.strip(),
                        start_time=self._processed_time,
                        end_time=self._processed_time + chunk_duration,
                        is_final=True,
                        confidence=0.85,
                    )
                    segments.append(seg)
                    self._last_committed = full_text

                    # Trim consumed audio
                    if not force_flush:
                        with self._transcribe_lock:
                            trim_samples = int(len(self._buffer) * 0.5)
                            self._buffer = self._buffer[trim_samples:]
                            self._processed_time += trim_samples / self._sample_rate

                if force_flush:
                    self._processed_time += len(self._buffer) / self._sample_rate
                    with self._transcribe_lock:
                        self._buffer = np.array([], dtype=np.float32)
                    self._last_text = ""
                    self._last_committed = ""

                # Fire callbacks and store results
                for seg in segments:
                    if self._on_segment:
                        self._on_segment(seg)

                with self._transcribe_lock:
                    self._latest_result.extend(segments)
                self._result_ready.set()

            except Exception as e:
                logger.error("Transcribe thread error: %s", e)
                time.sleep(0.5)

    # ── Transcription ──────────────────────────────────────────────

    def _transcribe(self, audio: np.ndarray) -> str:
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
            texts = [seg.text.strip() for seg in segments if seg.text.strip()]
            return " ".join(texts)
        except Exception as e:
            logger.error("Transcription error: %s", e)
            return ""

    # ── Stability ──────────────────────────────────────────────────

    def _find_committed(self, current_text: str) -> str:
        prev_text = self._last_text
        self._last_text = current_text
        if not current_text:
            return ""
        if current_text == prev_text:
            if current_text.startswith(self._last_committed):
                return current_text[len(self._last_committed):].strip()
            return ""
        common_len = 0
        for i, (c1, c2) in enumerate(zip(current_text, prev_text)):
            if c1 == c2:
                common_len = i + 1
            else:
                break
        common_prefix = current_text[:common_len].strip() if common_len > 0 else ""
        if common_prefix and common_prefix.startswith(self._last_committed):
            return common_prefix[len(self._last_committed):].strip()
        return ""

    def _force_flush(self):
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

    # ── VAD ────────────────────────────────────────────────────────

    def _apply_vad(self, audio: np.ndarray) -> Optional[np.ndarray]:
        if self._vad is None or len(audio) == 0:
            return None
        try:
            frame_duration_ms = 30
            frame_size = int(self._sample_rate * frame_duration_ms / 1000)
            int16_audio = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
            voice_frames = []
            for i in range(0, len(int16_audio) - frame_size + 1, frame_size):
                frame = int16_audio[i : i + frame_size]
                if self._vad.is_speech(frame.tobytes(), self._sample_rate):
                    voice_frames.append(audio[i : i + frame_size])
            if voice_frames:
                result = np.concatenate(voice_frames)
                if len(result) < len(audio) * 0.1:
                    return np.array([], dtype=np.float32)
                return result
            return np.array([], dtype=np.float32)
        except Exception as e:
            logger.debug("VAD error: %s", e)
            return None

    # ── SSL workaround ─────────────────────────────────────────────

    @staticmethod
    def _apply_ssl_workaround():
        import os, ssl
        ssl._create_default_https_context = ssl._create_unverified_context
        os.environ.setdefault("HF_HUB_DISABLE_SSL_VERIFY", "1")
        try:
            import httpx
            _orig = httpx.Client.__init__
            def _patched(self, *a, **kw):
                kw.setdefault("verify", False)
                _orig(self, *a, **kw)
            httpx.Client.__init__ = _patched
        except ImportError:
            pass
        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass

    # ── Properties ─────────────────────────────────────────────────

    @property
    def buffer_duration(self) -> float:
        return len(self._buffer) / self._sample_rate

    @property
    def is_running(self) -> bool:
        return self._running

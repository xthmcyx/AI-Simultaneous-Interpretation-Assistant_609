"""Local Whisper ASR engine (faster-whisper).

Fully offline speech recognition — no cloud account, no API key. The model
is downloaded once on first use, then runs locally on the CPU.

Whisper itself is not a streaming model, so this engine adds a lightweight
energy-based endpointer: incoming 16kHz audio is accumulated into an
"utterance" buffer, and an utterance is transcribed when a trailing silence
is detected (or a max length is reached). Intermediate ("partial") text is
emitted periodically while the user is still speaking.

Implements the same interface as the iFlytek engine so the orchestrator
wiring is a drop-in replacement:
    start() / stop() / feed_audio() / collect_results()
    set_segment_callback() / set_partial_callback() / set_error_callback()
"""

import logging
import queue
import threading
import time
from collections import deque
from typing import Callable, Optional

import numpy as np

from .engine import ASREngine, ASRSegment

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000

# Endpointing parameters (tuned for lecture/talk speech)
SILENCE_RMS_THRESHOLD = 0.012   # below this a chunk is treated as silence
EOS_SILENCE_SEC = 0.8           # trailing silence that ends an utterance
MIN_UTTERANCE_SEC = 0.5         # ignore utterances shorter than this
MAX_UTTERANCE_SEC = 10.0        # force a flush so long speech still emits
PARTIAL_INTERVAL_SEC = 1.8      # how often to emit an in-progress partial

# Map app language codes (en_us, zh_cn) to Whisper ISO codes (en, zh).
_LANG_MAP = {"en_us": "en", "en": "en", "zh_cn": "zh", "zh": "zh"}


class WhisperASREngine(ASREngine):
    """Offline streaming-ish ASR using a local faster-whisper model."""

    def __init__(
        self,
        model_size: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "en_us",
    ):
        super().__init__()
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self._language = _LANG_MAP.get(
            (language or "").lower(),
            (language.split("_")[0] if language else None),
        )

        self._model = None
        self._audio_queue: "queue.Queue[np.ndarray]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._results: deque[ASRSegment] = deque()
        self._results_lock = threading.Lock()
        self._stream_start = 0.0
        self._on_error: Optional[Callable[[str], None]] = None

    # ── Callbacks ───────────────────────────────────────────────────

    def set_error_callback(self, callback: Callable[[str], None]):
        self._on_error = callback

    # ── Lifecycle ───────────────────────────────────────────────────

    def start(self):
        if self._running:
            return

        logger.info(
            "Loading Whisper model '%s' (device=%s, compute=%s) — first run downloads it...",
            self._model_size, self._device, self._compute_type,
        )
        try:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(
                self._model_size,
                device=self._device,
                compute_type=self._compute_type,
            )
        except Exception as e:
            msg = (
                f"Failed to load Whisper model: {e}\n"
                "First run needs internet to download the model. "
                "Check the connection, or set a smaller model in Settings (e.g. 'base')."
            )
            logger.error(msg)
            if self._on_error:
                self._on_error(msg)
            return

        logger.info("Whisper model loaded — ready")
        self._running = True
        self._stream_start = time.perf_counter()
        with self._results_lock:
            self._results.clear()
        # Drain any stale audio
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

        self._worker = threading.Thread(
            target=self._process_loop, daemon=True, name="whisper-asr"
        )
        self._worker.start()

    def stop(self):
        if not self._running:
            return
        logger.info("Stopping Whisper engine...")
        self._running = False
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=3.0)
        self._worker = None
        logger.info("Whisper engine stopped")

    # ── Audio input (called from the ASR feeder thread) ─────────────

    def feed_audio(self, audio: np.ndarray):
        """Queue float32 16kHz audio for transcription (non-blocking)."""
        if audio is None or len(audio) == 0 or not self._running:
            return
        # Copy so the caller's buffer can be reused safely.
        self._audio_queue.put(np.asarray(audio, dtype=np.float32).copy())

    def process_audio(self, audio: np.ndarray) -> list[ASRSegment]:
        """ABC compatibility: feed + return any ready results."""
        self.feed_audio(audio)
        return self.collect_results()

    def collect_results(self) -> list[ASRSegment]:
        with self._results_lock:
            if not self._results:
                return []
            out = list(self._results)
            self._results.clear()
            return out

    # ── Worker: endpointing + transcription ─────────────────────────

    def _process_loop(self):
        logger.info("Whisper worker started")
        utterance: list[np.ndarray] = []
        utt_samples = 0
        has_speech = False
        trailing_silence = 0.0
        last_partial = 0.0

        def reset():
            nonlocal utterance, utt_samples, has_speech, trailing_silence
            utterance, utt_samples, has_speech, trailing_silence = [], 0, False, 0.0

        while self._running:
            # 1) Ingest ALL queued audio cheaply (RMS only — no transcription).
            #    Keeping ingestion separate from the slow Whisper calls is what
            #    lets us detect end-of-speech promptly instead of falling behind.
            got_any = False
            while True:
                try:
                    chunk = self._audio_queue.get_nowait()
                except queue.Empty:
                    break
                got_any = True
                rms = float(np.sqrt(np.mean(np.square(chunk)))) if len(chunk) else 0.0
                if rms >= SILENCE_RMS_THRESHOLD:
                    has_speech = True
                    trailing_silence = 0.0
                    utterance.append(chunk)
                    utt_samples += len(chunk)
                elif has_speech:
                    # Keep trailing silence as part of the utterance for context.
                    utterance.append(chunk)
                    utt_samples += len(chunk)
                    trailing_silence += len(chunk) / SAMPLE_RATE

            if not got_any:
                # No new audio. If we're mid-utterance, count idle time as
                # silence so a trailing pause still ends the utterance.
                if has_speech:
                    trailing_silence += 0.1
                time.sleep(0.1)

            utt_sec = utt_samples / SAMPLE_RATE

            # 2) Finalize on end-of-speech silence or max length (slow, but
            #    only runs once per utterance).
            if has_speech and utt_sec >= MIN_UTTERANCE_SEC and (
                trailing_silence >= EOS_SILENCE_SEC or utt_sec >= MAX_UTTERANCE_SEC
            ):
                self._finalize(np.concatenate(utterance))
                reset()
                last_partial = time.perf_counter()
                continue

            # 3) Emit an in-progress partial only when we've caught up with the
            #    incoming audio (queue empty), so partials never starve finals.
            now = time.perf_counter()
            if (
                has_speech
                and utt_sec >= MIN_UTTERANCE_SEC
                and (now - last_partial) >= PARTIAL_INTERVAL_SEC
                and self._audio_queue.empty()
            ):
                text = self._transcribe(np.concatenate(utterance))
                if text:
                    self._emit_partial(text)
                last_partial = now

        logger.info("Whisper worker exited")

    def _finalize(self, audio: np.ndarray):
        text = self._transcribe(audio)
        if not text:
            return
        elapsed = time.perf_counter() - self._stream_start
        seg = ASRSegment(
            text=text,
            start_time=max(0.0, elapsed - len(audio) / SAMPLE_RATE),
            end_time=elapsed,
            is_final=True,
            confidence=0.9,
        )
        with self._results_lock:
            self._results.append(seg)
        self._emit_segment(seg)
        logger.debug("Whisper final: %s", text[:80])

    def _transcribe(self, audio: np.ndarray) -> str:
        """Run the model on a float32 16kHz mono chunk; return joined text."""
        if self._model is None or len(audio) == 0:
            return ""
        try:
            segments, _info = self._model.transcribe(
                audio,
                language=self._language,
                beam_size=1,                       # greedy — fastest
                condition_on_previous_text=False,  # avoid runaway hallucination
                no_speech_threshold=0.6,
                vad_filter=False,                  # our energy VAD already gates
            )
            parts = []
            for s in segments:
                if getattr(s, "no_speech_prob", 0.0) > 0.85:
                    continue
                parts.append(s.text)
            return "".join(parts).strip()
        except Exception as e:
            logger.error("Whisper transcription failed: %s", e)
            if self._on_error:
                self._on_error(f"Whisper transcription error: {e}")
            return ""

    # ── Properties ──────────────────────────────────────────────────

    @property
    def current_partial(self) -> str:
        return ""

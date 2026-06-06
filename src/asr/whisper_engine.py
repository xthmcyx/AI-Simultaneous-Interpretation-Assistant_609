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

# Known model names → local subdirectory under models/
_MODEL_DIRS = {
    "tiny":           "faster-whisper-tiny",
    "tiny.en":        "faster-whisper-tiny.en",
    "base":           "faster-whisper-base",
    "base.en":        "faster-whisper-base.en",
    "small":          "faster-whisper-small",
    "small.en":       "faster-whisper-small.en",
    "medium":         "faster-whisper-medium",
    "medium.en":      "faster-whisper-medium.en",
    "large-v3":       "faster-whisper-large-v3",
    "large-v3-turbo": "faster-whisper-large-v3-turbo",
    "turbo":          "faster-whisper-large-v3-turbo",
}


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

        try:
            import os
            from pathlib import Path
            from faster_whisper import WhisperModel
            from ..utils.resources import resolve_resource_dir, get_app_dir

            # ── Resolve a *local directory* containing the model files ──
            # If we find a directory that looks like a Whisper model (contains
            # model.bin + config.json + tokenizer.json), we pass its absolute
            # path directly to WhisperModel. faster-whisper's init detects
            # os.path.isdir(model_size_or_path) and skips ALL network access
            # (no huggingface_hub snapshots, no HF_HOME, no download_root).
            model_path = None   # str → passed as model_size_or_path

            # 1) <exe_dir>/models/<subdir>/  — the recommended deployment layout
            models_parent = resolve_resource_dir("models")
            if models_parent:
                subdir_name = _MODEL_DIRS.get(self._model_size, f"faster-whisper-{self._model_size}")
                candidate = models_parent / subdir_name
                if candidate.is_dir() and (candidate / "model.bin").is_file():
                    model_path = str(candidate)

            # 2) <exe_dir>/models/  — flat layout (user dropped all files directly)
            if not model_path and models_parent:
                if (models_parent / "model.bin").is_file() and (models_parent / "config.json").is_file():
                    model_path = str(models_parent)

            # ── Load ─────────────────────────────────────────────────
            if model_path:
                logger.info(
                    "Whisper model '%s' → local dir %s (offline, zero network)",
                    self._model_size, model_path,
                )
                self._model = WhisperModel(
                    model_path,                       # absolute dir → no download
                    device=self._device,
                    compute_type=self._compute_type,
                )
            else:
                # Fallback: let faster-whisper's download_model handle it
                # (requires network on first run).
                download_root = (
                    os.environ.get("HF_HOME")
                    or str(Path(os.path.expanduser("~")) / ".cache" / "huggingface")
                )
                logger.info(
                    "Whisper model '%s' not found locally, using HF cache: %s",
                    self._model_size, download_root,
                )
                self._model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type=self._compute_type,
                    download_root=download_root,
                )

        except Exception as e:
            msg = (
                f"Failed to load Whisper model: {e}\n"
                "To run fully offline: place the model files in\n"
                f"  <app>/models/faster-whisper-{self._model_size}/\n"
                "Required files: model.bin, config.json, tokenizer.json, vocabulary.*\n"
                "Or allow internet on first run for automatic download."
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

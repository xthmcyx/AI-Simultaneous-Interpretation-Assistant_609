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

# Endpointing parameters (tuned for low-latency, sentence-by-sentence output).
# These are defaults; each can be overridden via config (asr.whisper.*).
SILENCE_RMS_THRESHOLD = 0.012   # below this a chunk is treated as silence
EOS_SILENCE_SEC = 0.5           # trailing silence that ends an utterance (shorter = snappier per-sentence)
MIN_UTTERANCE_SEC = 0.4         # ignore utterances shorter than this
MAX_UTTERANCE_SEC = 5.0         # force a flush so long continuous speech still emits sentence-sized chunks
PARTIAL_INTERVAL_SEC = 1.2      # how often to emit an in-progress partial
PARTIAL_WINDOW_SEC = 4.0        # only transcribe the most recent N seconds for partials (bounds CPU cost)

# Presets selected by the "低延迟模式 / low-latency mode" toggle.
# (eos_silence_sec, max_utterance_sec, partial_interval_sec, partial_window_sec, beam_size)
# Low-latency = greedy decode (beam 1) + short segments → fast.
# Balanced     = beam search (beam 5) + longer segments → more accurate.
_LOW_LATENCY_PRESET = (0.5, 5.0, 1.2, 4.0, 1)
_BALANCED_PRESET = (0.8, 8.0, 1.8, 6.0, 5)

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

        # Endpointing tunables. The "低延迟模式 / low-latency mode" toggle
        # (asr.low_latency_mode) selects a preset; an explicit asr.whisper.*
        # key still overrides the preset for power users.
        try:
            from ..config import config as _cfg
            low_latency = str(_cfg.get("asr.low_latency_mode", True)).lower() == "true"
            eos_d, max_d, pint_d, pwin_d, beam_d = (
                _LOW_LATENCY_PRESET if low_latency else _BALANCED_PRESET
            )
            self._eos_silence = float(_cfg.get("asr.whisper.eos_silence_sec", eos_d))
            self._max_utterance = float(_cfg.get("asr.whisper.max_utterance_sec", max_d))
            self._partial_interval = float(_cfg.get("asr.whisper.partial_interval_sec", pint_d))
            self._partial_window = float(_cfg.get("asr.whisper.partial_window_sec", pwin_d))
            self._partial_enabled = str(_cfg.get("asr.whisper.partial_enabled", True)).lower() == "true"
            self._beam_size = int(_cfg.get("asr.whisper.beam_size", beam_d))
        except Exception:
            self._eos_silence = EOS_SILENCE_SEC
            self._max_utterance = MAX_UTTERANCE_SEC
            self._partial_interval = PARTIAL_INTERVAL_SEC
            self._partial_window = PARTIAL_WINDOW_SEC
            self._partial_enabled = True
            self._beam_size = 5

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

    def apply_low_latency(self, enabled: bool):
        """Switch endpointing between low-latency and balanced presets live.

        The worker loop reads these attributes every iteration, so the change
        takes effect immediately without restarting the engine.
        """
        (self._eos_silence, self._max_utterance,
         self._partial_interval, self._partial_window, self._beam_size) = (
            _LOW_LATENCY_PRESET if enabled else _BALANCED_PRESET
        )
        logger.info("Whisper low-latency mode %s (beam_size=%d)",
                    "ON" if enabled else "OFF", self._beam_size)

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
                download_root = (
                    os.environ.get("HF_HOME")
                    or str(Path(os.path.expanduser("~")) / ".cache" / "huggingface")
                )
                # Try an OFFLINE load from the HF cache FIRST. Otherwise
                # huggingface_hub pings the Hub to check for a newer revision,
                # which can hang for a long time on a slow / blocked network
                # (e.g. behind the GFW) even when the model is fully cached —
                # the model then never finishes loading and ASR stays silent.
                self._model = None
                try:
                    logger.info(
                        "Loading Whisper '%s' from local cache (offline, no network)…",
                        self._model_size,
                    )
                    self._model = WhisperModel(
                        self._model_size,
                        device=self._device,
                        compute_type=self._compute_type,
                        download_root=download_root,
                        local_files_only=True,   # cache only — never touch the network
                    )
                    logger.info("Whisper '%s' loaded from cache (no download)", self._model_size)
                except Exception as cache_miss:
                    # Not cached yet — fall back to a real (networked) download.
                    logger.info(
                        "Whisper '%s' not in cache (%s) — downloading from Hub…",
                        self._model_size, cache_miss,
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
            max_utt_samples = int(self._max_utterance * SAMPLE_RATE)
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
                # Stop draining once we've gathered a full max-length utterance —
                # finalize it now and leave the rest in the queue. Without this,
                # a model that can't keep up with realtime swallows the whole
                # backlog into one ever-growing chunk, which makes it slower
                # still (runaway latency). This bounds each chunk to max_utterance.
                if has_speech and utt_samples >= max_utt_samples:
                    break

            if not got_any:
                # No new audio. If we're mid-utterance, count idle time as
                # silence so a trailing pause still ends the utterance.
                if has_speech:
                    trailing_silence += 0.1
                time.sleep(0.1)

            utt_sec = utt_samples / SAMPLE_RATE

            # 2) Finalize on end-of-speech silence or max length (slow, but
            #    only runs once per utterance). A short EOS silence + capped max
            #    length keeps each finalized segment roughly one spoken sentence,
            #    so translation fires sentence-by-sentence instead of per paragraph.
            if has_speech and utt_sec >= MIN_UTTERANCE_SEC and (
                trailing_silence >= self._eos_silence or utt_sec >= self._max_utterance
            ):
                self._finalize(np.concatenate(utterance))
                reset()
                last_partial = time.perf_counter()
                continue

            # 3) Emit an in-progress partial only when we've caught up with the
            #    incoming audio (queue empty), so partials never starve finals.
            #    Only transcribe the most recent PARTIAL_WINDOW seconds — partials
            #    are just a live preview, and re-transcribing the whole growing
            #    utterance every interval is what caused the CPU to fall behind.
            now = time.perf_counter()
            if (
                self._partial_enabled
                and has_speech
                and utt_sec >= MIN_UTTERANCE_SEC
                and (now - last_partial) >= self._partial_interval
                and self._audio_queue.empty()
            ):
                audio_full = np.concatenate(utterance)
                window = int(self._partial_window * SAMPLE_RATE)
                audio_part = audio_full[-window:] if len(audio_full) > window else audio_full
                text = self._transcribe(audio_part, beam_size=1)  # fast preview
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

    def _transcribe(self, audio: np.ndarray, beam_size: Optional[int] = None) -> str:
        """Run the model on a float32 16kHz mono chunk; return joined text.

        beam_size: decoding beam width. Finals use self._beam_size (higher =
        more accurate); throwaway partials pass 1 to stay fast.
        """
        if self._model is None or len(audio) == 0:
            return ""
        try:
            segments, _info = self._model.transcribe(
                audio,
                language=self._language,
                beam_size=beam_size or self._beam_size,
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

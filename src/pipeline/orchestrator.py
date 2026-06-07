"""Top-level pipeline orchestrator.

Wires together audio capture, ASR, translation, TTS, and correction
modules with proper threading, backpressure, and error recovery.
"""

import asyncio
import logging
import threading
import time
from typing import Optional, Callable
from enum import Enum

from ..audio.capture import AudioCapture, AudioSource
from ..asr.iflytek_engine import IFlytekRTASREngine
from ..asr.sapi_engine import WindowsSAPIEngine
# voice_typing_engine imported lazily in _create_asr_engine() to avoid
# PyQt6 DLLs being loaded before ctranslate2 (would segfault on Windows).
from ..asr.engine import ASRSegment
from ..translation.llm_engine import LLMTranslationEngine
from ..translation.engine import TranslationResult
from ..translation.sentence_accumulator import SentenceAccumulator
from ..tts.edge_tts_engine import EdgeTTSEngine
from ..tts.sapi_tts_engine import SAPITTSEngine
from ..tts.output_queue import TTSOutputQueue
from ..correction.segment_store import SegmentStore, Segment
from ..correction.corrector import ContextCorrector
from ..correction.merger import CorrectionMerger, CorrectionEvent
from ..config import config
from ..utils.timer import latency_tracker

logger = logging.getLogger(__name__)


class PipelineState(Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    ERROR = "error"


class PipelineOrchestrator:
    """Top-level coordinator for the interpretation pipeline.

    Manages:
    - Thread lifecycle for all subsystems
    - Backpressure (pause TTS if translation falls behind)
    - Error recovery (restart failed subsystems)
    - Latency tracking
    """

    def __init__(self):
        # State
        self.state = PipelineState.STOPPED
        self._lock = threading.Lock()

        # Latency tracking
        self._last_segment_time = 0.0

        # Audio
        self.audio_capture: Optional[AudioCapture] = None

        # ASR
        self.streaming_asr: Optional[StreamingASRProcessor] = None
        self._asr_thread: Optional[threading.Thread] = None

        # Translation
        self.translation_engine: Optional[LLMTranslationEngine] = None
        self.sentence_accumulator = SentenceAccumulator(sentence_timeout=2.0)

        # TTS
        self.tts_engine: Optional[EdgeTTSEngine] = None
        self.tts_queue: Optional[TTSOutputQueue] = None
        self._tts_enabled = config.tts_enabled
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None
        # Serializes per-segment translation so sentences stream out in order
        # instead of multiple coroutines interleaving their partial output.
        self._translation_lock: Optional[asyncio.Lock] = None

        # Correction
        self.segment_store = SegmentStore(max_segments=config.get("correction.context_window", 8))
        self.correction_merger = CorrectionMerger()
        self.corrector: Optional[ContextCorrector] = None
        self._correction_thread: Optional[threading.Thread] = None
        self._correction_enabled = str(config.get("correction.enabled", "true")).lower() == "true"

        # Callbacks for GUI
        self._on_state_change: Optional[Callable[[PipelineState], None]] = None
        self._on_segment: Optional[Callable[[Segment], None]] = None
        self._on_partial_en: Optional[Callable[[str], None]] = None
        self._on_partial_zh: Optional[Callable[[str], None]] = None
        self._on_correction: Optional[Callable[[CorrectionEvent], None]] = None
        self._on_error: Optional[Callable[[str], None]] = None
        self._on_status: Optional[Callable[[dict], None]] = None

    # ── Public API ──────────────────────────────────────────────

    def _create_asr_engine(self):
        """Create an ASR engine based on config.asr_engine."""
        engine_type = config.asr_engine

        if engine_type == "iflytek":
            if not config.iflytek_app_id or not config.iflytek_api_key or not config.iflytek_api_secret:
                raise RuntimeError(
                    "iFlytek credentials not configured.\n"
                    "Please set App ID, API Key, and API Secret in Settings → 讯飞 iFlytek ASR."
                )
            return IFlytekRTASREngine(
                app_id=config.iflytek_app_id,
                api_key=config.iflytek_api_key,
                api_secret=config.iflytek_api_secret,
                language=config.asr_language,
                ws_url=config.iflytek_ws_url,
            )

        elif engine_type == "sapi":
            return WindowsSAPIEngine(language=config.asr_language)

        elif engine_type == "voice_typing":
            from ..asr.voice_typing_engine import VoiceTypingEngine
            return VoiceTypingEngine(language=config.asr_language)

        elif engine_type == "whisper":
            # Local, offline ASR — no credentials needed. Imported lazily so
            # faster-whisper is only required when this engine is selected.
            from ..asr.whisper_engine import WhisperASREngine
            return WhisperASREngine(
                model_size=config.get("asr.whisper.model_size", "small"),
                device=config.get("asr.whisper.device", "cpu"),
                compute_type=config.get("asr.whisper.compute_type", "int8"),
                language=config.asr_language,
            )

        else:
            raise ValueError(
                f"Unknown ASR engine: '{engine_type}'. "
                f"Supported engines: iflytek, sapi, voice_typing, whisper"
            )

    def set_callbacks(
        self,
        on_state_change: Callable = None,
        on_segment: Callable = None,
        on_partial_en: Callable = None,
        on_partial_zh: Callable = None,
        on_correction: Callable = None,
        on_error: Callable = None,
        on_status: Callable = None,
    ):
        self._on_state_change = on_state_change
        self._on_segment = on_segment
        self._on_partial_en = on_partial_en
        self._on_partial_zh = on_partial_zh
        self._on_correction = on_correction
        self._on_error = on_error
        self._on_status = on_status

    def start(self, source: AudioSource = AudioSource.MICROPHONE):
        """Start the interpretation pipeline."""
        if self.state != PipelineState.STOPPED:
            logger.warning("Cannot start: pipeline is %s", self.state.value)
            return

        self._set_state(PipelineState.STARTING)

        try:
            # 1. Initialize audio capture (skip for SAPI — manages own mic)
            self.audio_capture = None
            if config.asr_engine not in ("sapi", "voice_typing"):
                self.audio_capture = AudioCapture(
                    source=source,
                    sample_rate=16000,
                    buffer_capacity_seconds=15.0,
                )
                self.audio_capture.set_error_callback(self._handle_error)

            # 2. Initialize streaming ASR (engine selected by config)
            self.streaming_asr = self._create_asr_engine()
            self.streaming_asr.set_segment_callback(self._on_asr_segment)
            self.streaming_asr.set_partial_callback(self._on_asr_partial)
            self.streaming_asr.set_error_callback(self._handle_error)

            # 3. Initialize translation engine
            self.translation_engine = LLMTranslationEngine(
                openai_api_key=config.openai_api_key,
                openai_base_url=config.openai_base_url,
                anthropic_api_key=config.anthropic_api_key,
                deepseek_api_key=config.deepseek_api_key,
                deepseek_base_url=config.deepseek_base_url,
                zhipu_api_key=config.zhipu_api_key,
                zhipu_base_url=config.zhipu_base_url,
                model=config.translation_model,
                provider=config.translation_provider,
                temperature=config.translation_temperature,
                max_tokens=config.translation_max_tokens,
                prefer_provider=config.translation_provider,
            )
            self.sentence_accumulator.reset()

            # 4. Initialize TTS if enabled
            if self._tts_enabled:
                tts_type = config.tts_engine_type
                if tts_type == "sapi":
                    self.tts_engine = SAPITTSEngine(
                        voice=config.tts_voice or "",
                        rate=0,
                        volume=100,
                    )
                    logger.info("TTS engine: SAPI (local, offline)")
                else:
                    self.tts_engine = EdgeTTSEngine(
                        voice=config.tts_voice or "zh-CN-XiaoxiaoNeural",
                    )
                    logger.info("TTS engine: Edge TTS (online)")
                self.tts_queue = TTSOutputQueue(self.tts_engine, max_queue_size=5)
                self.tts_queue.set_speaking_callback(self._on_tts_speaking)

            # 5. Initialize correction
            if self._correction_enabled:
                # Determine which LLM client to use for corrections
                correction_client = None
                if self.translation_engine:
                    # Prefer the primary provider's client
                    provider = self.translation_engine.provider
                    correction_client = self.translation_engine._openai_clients.get(provider)
                    if not correction_client:
                        # Fallback: first available OpenAI-compatible client
                        for _name, _client in self.translation_engine._openai_clients.items():
                            correction_client = _client
                            break

                self.corrector = ContextCorrector(
                    segment_store=self.segment_store,
                    llm_client=correction_client,
                    check_interval=config.get("correction.check_interval", 3),
                    context_window=config.get("correction.context_window", 8),
                    model=config.translation_model,
                )
                self.corrector.set_correction_callback(self._on_correction_applied)
                self.corrector.start()

            # 6. Start subsystems in CORRECT order:
            #    a) ASR model first (heavy, blocking)
            #    b) Audio capture BEFORE ASR processing thread
            #       (skip audio capture for SAPI / voice_typing — manage own input)
            #    c) ASR processing thread LAST (reads from audio buffer)
            self.streaming_asr.start()
            if self.audio_capture:
                self.audio_capture.start()
            self._start_asr_thread()

            # 7. Start async event loop (ALWAYS needed for translation + correction)
            self._start_event_loop()

            # 8. Start TTS inside the event loop if enabled
            if self._tts_enabled and self.tts_queue:
                self._start_tts_queue()

            # 9. Start correction thread
            if self._correction_enabled:
                self._start_correction_thread()

            self._set_state(PipelineState.RUNNING)
            logger.info("Pipeline is running (source=%s)", source.value)

        except Exception as e:
            self._handle_error(f"Failed to start pipeline: {e}")
            self._set_state(PipelineState.ERROR)

    def stop(self):
        """Stop the interpretation pipeline gracefully."""
        if self.state == PipelineState.STOPPED:
            return

        self._set_state(PipelineState.STOPPING)

        # Stop audio first (guard — SAPI has no AudioCapture)
        if self.audio_capture:
            self.audio_capture.stop()

        # Stop ASR
        if self.streaming_asr:
            self.streaming_asr.stop()

        # Flush translation context
        if self.translation_engine:
            self.translation_engine.clear_context()

        # Stop correction
        if self.corrector:
            self.corrector.stop()

        # Stop TTS
        if self.tts_queue:
            asyncio.run_coroutine_threadsafe(
                self.tts_queue.stop(), self._event_loop
            )

        self._set_state(PipelineState.STOPPED)
        logger.info("Pipeline stopped")

    def pause(self):
        """Pause the pipeline (keeps session alive)."""
        if self.state != PipelineState.RUNNING:
            return
        self._set_state(PipelineState.PAUSED)
        if self.audio_capture:
            self.audio_capture.stop()
        logger.info("Pipeline paused")

    def resume(self):
        """Resume a paused pipeline."""
        if self.state != PipelineState.PAUSED:
            return
        self._set_state(PipelineState.RUNNING)
        if self.audio_capture:
            self.audio_capture.start()
        logger.info("Pipeline resumed")

    # ── ASR Callbacks ───────────────────────────────────────────

    def _on_asr_segment(self, asr_seg: ASRSegment):
        """Handle a finalized ASR segment."""
        latency_tracker.end("asr")

        # Create segment
        segment = Segment(
            id=0,  # Will be assigned by store
            beg_ts=asr_seg.start_time,
            end_ts=asr_seg.end_time,
            en_text=asr_seg.text,
            zh_text="",  # Will be filled by translation
            en_is_final=True,
        )

        self.segment_store.add(segment)

        # Start translation (asynchronous, runs in event loop)
        if self.translation_engine and self._event_loop:
            if not self._event_loop.is_running():
                logger.warning("Event loop stopped — restarting")
                self._start_event_loop()
            latency_tracker.start("translation")
            asyncio.run_coroutine_threadsafe(
                self._translate_segment(segment), self._event_loop
            )

        self._last_segment_time = time.time()

    def _on_asr_partial(self, text: str):
        """Handle partial (uncommitted) ASR text."""
        if self._on_partial_en:
            self._on_partial_en(text)

    # ── Translation ─────────────────────────────────────────────

    async def _translate_segment(self, segment: Segment):
        """Asynchronously translate a segment.

        Translations are serialized by a lock so that, when several segments
        finalize close together, their streamed output appears in the right
        order one sentence at a time instead of interleaving on screen.
        """
        try:
            # Use context from recent segments
            context = self._build_context()

            lock = self._translation_lock
            if lock is not None:
                await lock.acquire()
            try:
                # Streaming translation — emit partial_zh live so the subtitle
                # overlay shows text token-by-token instead of waiting for the
                # full translation to complete.
                zh_tokens = []
                async for token in self.translation_engine.translate_streaming(
                    segment.en_text, context=context
                ):
                    zh_tokens.append(token)
                    self.sentence_accumulator.add_token(token)
                    # Push partial translation to the GUI in real time
                    if self._on_partial_zh:
                        full_far = "".join(zh_tokens)
                        self._on_partial_zh(full_far)

                segment.zh_text = "".join(zh_tokens).strip()
                latency_tracker.end("translation")
            finally:
                if lock is not None:
                    lock.release()

        except Exception as e:
            logger.error("Translation failed for segment %d: %s", segment.id, e)
            segment.zh_text = "[翻译失败]"

        # Notify GUI
        if self._on_segment:
            self._on_segment(segment)

        # Also enqueue final sentence for TTS
        if self._tts_enabled and self.tts_queue and segment.zh_is_final:
            self.tts_queue.enqueue(segment.zh_text, is_final=True)

    def _build_context(self) -> str:
        """Build context string from recent segments."""
        recent = self.segment_store.get_recent(3)
        return " ".join(s.en_text for s in recent if s.en_text)

    # ── TTS Callbacks ───────────────────────────────────────────

    def _on_tts_speaking(self, text: str):
        """Called when TTS starts speaking."""
        logger.debug("TTS speaking: %s", text[:50])

    def _on_sentence_complete(self, text: str, is_final: bool):
        """Handle a completed sentence from the accumulator."""
        if is_final and self._tts_enabled and self.tts_queue:
            self.tts_queue.enqueue(text, is_final=True)

    # ── Correction Callbacks ────────────────────────────────────

    def _on_correction_applied(self, segment_id: int, field: str, old_text: str, new_text: str):
        """Handle a correction applied to a segment."""
        self.correction_merger.apply_correction(segment_id, field, old_text, new_text)

        # Update the segment in store
        self.segment_store.apply_correction(segment_id, field, new_text)

        if self._on_correction:
            event = CorrectionEvent(
                segment_id=segment_id,
                field=field,
                old_text=old_text,
                new_text=new_text,
            )
            self._on_correction(event)

    # ── Thread Management ───────────────────────────────────────

    def _start_asr_thread(self):
        """Start the ASR audio-feeder thread.

        For iflytek: feeds audio from capture buffer to ASR in 0.5s chunks.
        For SAPI / voice_typing: periodically collects results.
        """
        def asr_loop():
            logger.info("ASR audio-feeder thread started")
            while self.state in (PipelineState.RUNNING, PipelineState.STARTING):
                try:
                    if self.audio_capture and self.streaming_asr:
                        audio = self.audio_capture.buffer.read(
                            int(0.5 * 16000),  # 0.5s chunks — small, smooth
                            timeout=0.3,
                        )
                        if len(audio) > 0:
                            latency_tracker.start("asr")
                            self.streaming_asr.feed_audio(audio)
                            # Collect any completed segments (non-blocking)
                            self.streaming_asr.collect_results()
                        else:
                            time.sleep(0.05)
                    else:
                        # SAPI / voice_typing — no audio feeding needed, collect periodically
                        if self.streaming_asr:
                            self.streaming_asr.collect_results()
                        time.sleep(0.5)
                except Exception as e:
                    logger.error("ASR feeder thread error: %s", e)
                    time.sleep(0.5)

        self._asr_thread = threading.Thread(
            target=asr_loop, daemon=True, name="ASR-feeder"
        )
        self._asr_thread.start()

    def _start_event_loop(self):
        """Start the shared async event loop in a background thread.

        This event loop is ALWAYS started — it is required by translation
        and correction, not just TTS. Without it, translation tasks never
        execute and the GUI freezes.
        """
        def loop_body():
            self._event_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._event_loop)
            # Created inside the loop thread so it binds to this event loop.
            self._translation_lock = asyncio.Lock()
            # Register the sentence accumulator for TTS
            self.sentence_accumulator.set_sentence_callback(
                self._on_sentence_complete
            )
            try:
                self._event_loop.run_forever()
            except Exception:
                pass
            logger.info("Event loop exited")

        thread = threading.Thread(
            target=loop_body, daemon=True, name="pipeline-event-loop"
        )
        thread.start()
        # Wait briefly for the event loop to be ready
        deadline = time.time() + 3.0
        while self._event_loop is None and time.time() < deadline:
            time.sleep(0.05)
        if self._event_loop is None:
            raise RuntimeError("Timed out waiting for event loop to start")

    def _start_tts_queue(self):
        """Schedule the TTS queue inside the event loop."""
        asyncio.run_coroutine_threadsafe(
            self.tts_queue.start(), self._event_loop
        )

    # ── deprecated alias (kept for backward compat) ──────────────────

    def _start_tts_loop(self):
        """Legacy alias — now _start_event_loop + _start_tts_queue."""
        self._start_event_loop()
        if self.tts_queue:
            self._start_tts_queue()

    def _start_correction_thread(self):
        """Start the periodic correction check thread."""
        poll_interval = float(config.get("correction.poll_interval", 3.0))

        def correction_loop():
            while self.state in (PipelineState.RUNNING, PipelineState.STARTING):
                try:
                    if self.corrector and self._event_loop:
                        asyncio.run_coroutine_threadsafe(
                            self.corrector.run_correction_pass(),
                            self._event_loop,
                        )
                except Exception as e:
                    logger.error("Correction thread error: %s", e)
                time.sleep(poll_interval)  # how often to poll for a correction pass

        self._correction_thread = threading.Thread(
            target=correction_loop, daemon=True
        )
        self._correction_thread.start()

    # ── Status ──────────────────────────────────────────────────

    def get_status(self) -> dict:
        """Get pipeline status for GUI display."""
        audio_level = 0
        audio_chunks = 0
        audio_diag = ""
        zero_chunks = 0
        non_zero_chunks = 0
        max_rms = 0.0
        if self.audio_capture:
            audio_level = self.audio_capture.current_level_percent
            audio_chunks = self.audio_capture.total_chunks
            audio_diag = getattr(self.audio_capture, 'diagnostic', '')
            zero_chunks = getattr(self.audio_capture, '_zero_chunk_count', 0)
            non_zero_chunks = getattr(self.audio_capture, '_non_zero_chunk_count', 0)
            max_rms = getattr(self.audio_capture, '_max_observed_rms', 0.0)

        return {
            "state": self.state.value,
            "buffer_duration": (
                self.audio_capture.buffer.available_seconds
                if self.audio_capture
                else 0
            ),
            "audio_level": audio_level,
            "audio_chunks": audio_chunks,
            "audio_diagnostic": audio_diag,
            "audio_zero_chunks": zero_chunks,
            "audio_nonzero_chunks": non_zero_chunks,
            "audio_max_rms": max_rms,
            "segments_processed": len(self.segment_store),
            "corrections_applied": self.correction_merger.total_corrections,
            "corrections_pending": self.correction_merger.unacknowledged_count,
            "tts_queue_size": self.tts_queue.pending_count if self.tts_queue else 0,
            "tts_enabled": self._tts_enabled,
            "correction_enabled": self._correction_enabled,
            "audio_source": (
                self.audio_capture.source.value if self.audio_capture else "none"
            ),
            "latencies": latency_tracker.all_stats(),
        }

    def toggle_tts(self) -> bool:
        """Toggle TTS on/off. Returns new state."""
        self._tts_enabled = not self._tts_enabled
        if not self._tts_enabled and self.tts_engine:
            self.tts_engine.stop()
        return self._tts_enabled

    def set_low_latency(self, enabled: bool) -> bool:
        """Apply low-latency endpointing to the running ASR engine, if any.

        Takes effect immediately for the local Whisper engine; cloud engines
        (iFlytek) apply it on their next session. Returns the new state.
        """
        if self.streaming_asr and hasattr(self.streaming_asr, "apply_low_latency"):
            try:
                self.streaming_asr.apply_low_latency(enabled)
            except Exception as e:
                logger.warning("Failed to apply low-latency mode: %s", e)
        return enabled

    def toggle_correction(self) -> bool:
        """Toggle correction on/off. Returns new state."""
        self._correction_enabled = not self._correction_enabled
        if self._correction_enabled and not self.corrector:
            # Find an available LLM client for corrections
            correction_client = None
            if self.translation_engine:
                provider = self.translation_engine.provider
                correction_client = self.translation_engine._openai_clients.get(provider)
                if not correction_client:
                    for _name, _client in self.translation_engine._openai_clients.items():
                        correction_client = _client
                        break
            self.corrector = ContextCorrector(
                segment_store=self.segment_store,
                llm_client=correction_client,
            )
            self.corrector.set_correction_callback(self._on_correction_applied)
            self.corrector.start()
        elif not self._correction_enabled and self.corrector:
            self.corrector.stop()
        return self._correction_enabled

    # ── Internal ────────────────────────────────────────────────

    def _set_state(self, state: PipelineState):
        with self._lock:
            self.state = state
        if self._on_state_change:
            self._on_state_change(state)

    def _handle_error(self, error_msg: str):
        logger.error(error_msg)
        if self._on_error:
            self._on_error(error_msg)

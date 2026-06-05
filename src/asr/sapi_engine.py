"""Windows SAPI (Speech API) ASR engine.

Provides free offline speech recognition using the built-in Windows
dictation engine via COM automation. Manages its own microphone input
— feed_audio() / process_audio() are no-ops.

Requirements:
  - Windows 10/11 with English (United States) speech recognition installed
  - pywin32 (win32com.client)
"""

import logging
import threading
import time
from typing import Optional

import numpy as np

from .engine import ASREngine, ASRSegment

logger = logging.getLogger(__name__)


class WindowsSAPIEngine(ASREngine):
    """ASR engine backed by Windows SAPI dictation (COM).

    Starts an in-process SAPI recognizer that listens to the system
    default microphone and emits recognized text as ASRSegments
    through the standard callback interface.

    Usage::

        engine = WindowsSAPIEngine(language="en_us")
        engine.set_segment_callback(my_handler)
        engine.start()
        # ... speak into your mic ...
        engine.stop()
    """

    def __init__(self, language: str = "en_us"):
        super().__init__()
        self._language = language

        # COM objects (initialized in start())
        self._recognizer = None
        self._reco_context = None
        self._grammar = None
        self._sink = None

        # Threading
        self._com_thread: Optional[threading.Thread] = None
        self._stop_event: Optional[threading.Event] = None
        self._com_thread_id: int = 0

        # Segment timestamp tracking
        self._segment_start: float = 0.0

        # Error propagation
        self._on_error = None

    # ── Lifecycle ──────────────────────────────────────────────────

    def start(self):
        """Initialize SAPI COM dictation recognizer and start listening."""
        if self._running:
            return

        self._check_platform()

        logger.info("Starting Windows SAPI dictation engine (language=%s)", self._language)
        self._running = True
        self._stop_event = threading.Event()

        self._com_thread = threading.Thread(
            target=self._com_loop,
            daemon=True,
            name="sapi-com-pump",
        )
        self._com_thread.start()

        # Brief wait for COM init
        deadline = time.time() + 5.0
        while self._recognizer is None and time.time() < deadline:
            time.sleep(0.1)

        if self._recognizer is None:
            self._running = False
            raise RuntimeError("SAPI recognizer did not initialize within 5s")

        logger.info("Windows SAPI engine started (ready for dictation)")

    def stop(self):
        """Stop SAPI dictation and release COM resources."""
        if not self._running:
            return

        logger.info("Stopping Windows SAPI engine...")
        self._running = False

        if self._stop_event:
            self._stop_event.set()

        # Signal the COM pump to exit by posting a quit message
        try:
            import pythoncom

            if self._com_thread_id:
                pythoncom.PostThreadMessage(
                    self._com_thread_id, pythoncom.WM_QUIT, 0, 0
                )
        except Exception:
            pass

        if self._com_thread and self._com_thread.is_alive():
            self._com_thread.join(timeout=3.0)

        # COM cleanup
        self._grammar = None
        self._reco_context = None
        self._recognizer = None
        self._sink = None

        logger.info("Windows SAPI engine stopped")

    def set_error_callback(self, callback):
        """Set a callback for non-fatal errors."""
        self._on_error = callback

    # ── Audio input (no-ops — SAPI manages its own mic) ────────────

    def process_audio(self, audio: np.ndarray) -> list[ASRSegment]:
        """No-op: SAPI manages microphone input internally.

        Always returns an empty list. Recognition results are emitted
        asynchronously via callbacks set with set_segment_callback().
        """
        return []

    def feed_audio(self, audio: np.ndarray):
        """No-op: SAPI manages microphone input internally.

        Audio fed here is silently discarded. Recognition results arrive
        through the standard segment/partial callbacks.
        """
        pass

    def collect_results(self) -> list[ASRSegment]:
        """Return completed segments (always empty for SAPI).

        SAPI emits segments directly through callbacks rather than
        queuing them internally.
        """
        return []

    # ── COM internals ─────────────────────────────────────────────

    def _check_platform(self):
        """Raise if not on Windows or pywin32 is missing."""
        import platform

        if platform.system() != "Windows":
            raise RuntimeError(
                "SAPI engine is only available on Windows. "
                "Use iflytek engine or switch platform."
            )
        try:
            import win32com.client  # noqa: F401
            import pythoncom  # noqa: F401
        except ImportError:
            raise ImportError(
                "pywin32 is required for SAPI engine. "
                "Install it with: pip install pywin32"
            )

    def _com_loop(self):
        """COM message pump running on a dedicated thread."""
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            # Record the COM thread ID so we can post quit messages
            self._com_thread_id = pythoncom.GetCurrentThreadId()

            # Create in-process recognizer
            self._recognizer = win32com.client.Dispatch("SAPI.SpInprocRecognizer")

            # Set default audio input
            audio_inputs = self._recognizer.GetAudioInputs()
            if audio_inputs.Count > 0:
                self._recognizer.AudioInput = audio_inputs.Item(0)
                logger.debug(
                    "SAPI audio input: %s", audio_inputs.Item(0).GetDescription()
                )

            # Create recognition context
            self._reco_context = self._recognizer.CreateRecoContext()

            # Wire event sink for recognition results
            self._sink = _RecognitionSink(self)
            self._sink.advise(self._reco_context)

            # Load dictation grammar
            self._grammar = self._reco_context.CreateGrammar()
            self._grammar.DictationLoad()
            self._grammar.DictationSetState(1)  # 1 = enabled

            # Start message pump (blocks until WM_QUIT)
            logger.debug("SAPI COM message pump starting...")
            self._segment_start = time.perf_counter()

            while not self._stop_event.is_set():
                pythoncom.PumpWaitingMessages()

        except Exception as e:
            if self._running:
                msg = f"SAPI engine error: {e}"
                logger.error(msg)
                if self._on_error:
                    try:
                        self._on_error(msg)
                    except Exception:
                        pass
        finally:
            # Clean up COM
            try:
                if self._sink:
                    self._sink.unadvise()
                    self._sink = None
            except Exception:
                pass
            self._reco_context = None
            self._recognizer = None
            self._grammar = None
            pythoncom.CoUninitialize()
            logger.debug("SAPI COM loop exited")

    # ── Internal: handle recognized text from COM sink ─────────────

    def _handle_recognition(self, phrase_text: str):
        """Called from the COM event sink thread when SAPI recognizes speech.

        Args:
            phrase_text: The recognized text string from SAPI.
        """
        if not phrase_text or not phrase_text.strip():
            return

        text = phrase_text.strip()
        elapsed = time.perf_counter() - self._segment_start

        # Emit as partial first, then as finalized segment
        self._emit_partial(text)

        segment = ASRSegment(
            text=text,
            start_time=max(0, elapsed - 3.0),  # rough estimate
            end_time=elapsed,
            is_final=True,
            confidence=0.7,  # SAPI doesn't give fine-grained confidence
        )
        self._emit_segment(segment)
        logger.debug("SAPI recognized: %s", text[:80])


# ── COM Event Sink ───────────────────────────────────────────────

class _RecognitionSink:
    """COM event sink that receives recognition results from SAPI.

    Listens for the OnRecognition event on ISpRecoContext and forwards
    recognized phrases to the engine.
    """

    def __init__(self, engine: WindowsSAPIEngine):
        self._engine = engine
        self._connection_point = None

    @property
    def engine(self):
        """Expose engine for win32com.WithEvents to find callbacks."""
        return self._engine

    def advise(self, reco_context):
        """Connect the event sink to the recognition context."""
        import win32com.client

        self._connection_point = win32com.client.WithEvents(
            reco_context, _RecoEventHandlers
        )

    def unadvise(self):
        """Disconnect from COM events."""
        if self._connection_point:
            try:
                self._connection_point.close()
            except Exception:
                pass
            self._connection_point = None


class _RecoEventHandlers:
    """Event handler class for ISpRecoContext events.

    SAPI fires OnRecognition when a phrase is recognized.
    """

    def __init__(self, engine: WindowsSAPIEngine):
        self._engine = engine

    def OnRecognition(
        self, stream_number, stream_position, recognition_type, result
    ):
        """Called by SAPI when speech is recognized.

        Args:
            stream_number: SAPI stream number
            stream_position: Position in the stream
            recognition_type: Type of recognition result
            result: ISpRecoResult COM object with phrase data
        """
        try:
            phrase = result.GetPhrase()
            text = phrase.GetText()
            if text:
                self._engine._handle_recognition(text)
        except Exception:
            pass

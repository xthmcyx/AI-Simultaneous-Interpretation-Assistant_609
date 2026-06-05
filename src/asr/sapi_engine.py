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
        self._events_proxy = None  # DispatchWithEvents wrapper
        self._grammar = None

        # Threading
        self._com_thread: Optional[threading.Thread] = None
        self._stop_event: Optional[threading.Event] = None
        self._com_thread_id: int = 0
        self._com_thread_lock = threading.Lock()  # protects _com_thread_id

        # Segment timestamp tracking
        self._segment_start: float = 0.0
        self._last_text: str = ""      # cache for current_partial property

        # Error propagation
        self._on_error = None

    # ── Lifecycle ──────────────────────────────────────────────────

    def start(self):
        """Initialize SAPI COM dictation recognizer and start listening."""
        if self._running:
            return

        self._check_platform()

        logger.info(
            "Starting Windows SAPI dictation engine (language=%s)", self._language
        )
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
            import win32gui
            import win32con

            with self._com_thread_lock:
                tid = self._com_thread_id
            if tid:
                win32gui.PostThreadMessage(
                    tid, win32con.WM_QUIT, 0, 0
                )
        except Exception:
            pass

        if self._com_thread and self._com_thread.is_alive():
            self._com_thread.join(timeout=3.0)

        # COM cleanup
        self._grammar = None
        self._events_proxy = None
        self._recognizer = None

        logger.info("Windows SAPI engine stopped")

    def set_error_callback(self, callback):
        """Set a callback for non-fatal errors."""
        self._on_error = callback

    # ── ASREngine common properties ───────────────────────────────

    @property
    def current_partial(self) -> str:
        """Current intermediate recognition text (SAPI only has finals).

        SAPI emits finalized dictation results — there are no partials.
        Returns the last-recognized text, or empty string if none yet.
        """
        return self._last_text

    @property
    def is_connected(self) -> bool:
        """Whether the SAPI COM recognizer is active.

        SAPI is a local COM object with no network connection, so
        ``_running`` is the correct proxy.
        """
        return self._running

    @property
    def buffer_duration(self) -> float:
        """SAPI manages its own microphone — no buffered audio."""
        return 0.0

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
        import win32com.client.dynamic
        import win32api

        pythoncom.CoInitialize()
        try:
            # Record the COM thread ID so we can post quit messages
            tid = win32api.GetCurrentThreadId()
            with self._com_thread_lock:
                self._com_thread_id = tid

            # Create in-process recognizer (dynamic dispatch avoids
            # MakePy metaclass conflict on Python 3.13+)
            self._recognizer = win32com.client.dynamic.Dispatch(
                "SAPI.SpInprocRecognizer"
            )

            # Set default audio input
            audio_inputs = self._recognizer.GetAudioInputs()
            if audio_inputs.Count > 0:
                self._recognizer.AudioInput = audio_inputs.Item(0)
                logger.debug(
                    "SAPI audio input: %s",
                    audio_inputs.Item(0).GetDescription(),
                )

            # Create recognition context
            raw_reco_ctx = self._recognizer.CreateRecoContext()

            # ── Build a minimal events-on-dispatch proxy ──────
            # On Python 3.13 pywin32, DispatchWithEvents / WithEvents
            # both fail (duplicate-base TypeError or COM-setattr issues).
            # We build a tiny proxy that merges COM dispatch + event sink.
            events_sink = _SapiEventSink(self)
            dispatch_class = raw_reco_ctx.__class__

            class _Proxy(dispatch_class):
                """Minimal COM+events proxy.

                COM method calls forward to the raw dispatch object.
                Event handler methods are looked up on *this* instance
                first (so OnRecognition on events_sink wins), then
                fall through to the COM object.
                """

                def __init__(self, dispatch_obj):
                    self.__dict__["_dispatch_obj_"] = dispatch_obj

                def __getattr__(self, attr):
                    # Check for event handlers first
                    try:
                        sub = object.__getattribute__(self, attr)
                        return sub
                    except AttributeError:
                        pass
                    # Fall back to COM dispatch
                    return getattr(self._dispatch_obj_, attr)

                def __setattr__(self, attr, value):
                    # Store locally — never proxy to COM
                    self.__dict__[attr] = value

                def __del__(self):
                    # No-op: SAPI cleans itself up; EventsProxy.close()
                    # doesn't exist on ISpeechRecoContext
                    pass

            # Copy event-handler methods from the sink onto the proxy
            _Proxy.OnRecognition = events_sink.OnRecognition

            self._events_proxy = _Proxy(raw_reco_ctx)

            # Load dictation grammar via the wrapped proxy
            self._grammar = self._events_proxy.CreateGrammar()
            self._grammar.DictationLoad()
            self._grammar.DictationSetState(1)  # 1 = enabled

            # Start message pump (blocks until WM_QUIT or stop_event)
            logger.debug("SAPI COM message pump starting...")
            self._segment_start = time.perf_counter()

            while not self._stop_event.is_set():
                try:
                    pythoncom.PumpWaitingMessages()
                except Exception:
                    logger.debug("COM pump transient error", exc_info=True)
                    time.sleep(0.1)  # brief pause before retrying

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
                if self._events_proxy:
                    self._events_proxy = None
            except Exception as e:
                logger.error("COM event sink OnRecognition error: %s", e)
            self._grammar = None
            self._recognizer = None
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
        self._last_text = text
        elapsed = time.perf_counter() - self._segment_start

        try:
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
        except Exception:
            logger.debug("Callback exception in _handle_recognition", exc_info=True)

        logger.debug("SAPI recognized: %s", text[:80])


# ── COM Event Sink ───────────────────────────────────────────────

class _SapiEventSink:
    """COM event sink for ISpeechRecoContext events.

    win32com.client.DispatchWithEvents dispatches COM events to methods
    on this instance by name (e.g., ISpeechRecoContext::OnRecognition
    maps to self.OnRecognition).
    """

    def __init__(self, engine: WindowsSAPIEngine):
        self._engine = engine

    def OnRecognition(
        self, StreamNumber, StreamPosition, RecognitionType, Result
    ):
        """Called by SAPI when a phrase is recognized."""
        try:
            phrase = Result.GetPhrase()
            text = phrase.GetText()
            if text:
                self._engine._handle_recognition(text)
        except Exception:
            pass

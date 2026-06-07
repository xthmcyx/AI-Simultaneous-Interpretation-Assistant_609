"""Windows SAPI TTS engine — fully offline speech synthesis.

Uses the Windows built-in Speech API (SAPI) via COM to synthesize Chinese
speech without any network access. Zero model files, zero downloads.

Architecture:
  SAPI COM objects are STA-thread-affine — once created on a thread they
  must only be called from that thread. We run a dedicated STA worker
  thread that owns the SpVoice and processes speak/stop/list commands
  via a thread-safe queue + completion events.
"""
import asyncio
import logging
import threading
import queue
import time
from typing import Optional

from .engine import TTSEngine

logger = logging.getLogger(__name__)

_COINIT_APARTMENTTHREADED = 0x2

# Sentinel for internal commands
_CMD_SPEAK = 1
_CMD_STOP = 2
_CMD_LIST = 3
_CMD_QUIT = 4


def _com_init_sta():
    """Initialise COM for the calling thread in STA mode."""
    try:
        import pythoncom
        pythoncom.CoInitializeEx(_COINIT_APARTMENTTHREADED)
    except ImportError:
        pass


class SAPITTSEngine(TTSEngine):
    """Offline TTS using Windows SAPI (Speech API) COM interface.

    All COM calls are serialised onto a single dedicated STA thread so
    the SpVoice object is never accessed cross-apartment.  The public
    async methods post work items and wait for completion via events.

    Pros:
    - Fully offline — zero network, zero model downloads
    - Zero added disk footprint — relies on system voices
    - Supports Chinese via built-in voices (e.g. Microsoft Huihui)

    Cons:
    - Voice quality is mechanical compared to neural TTS
    - Windows-only
    - Requires pywin32 (Python COM bridge)
    """

    def __init__(self, voice: str = "", rate: int = 0, volume: int = 100):
        super().__init__()
        self._voice_name = voice   # empty = system default
        self._rate = rate           # -10 to 10
        self._volume = volume       # 0 to 100

        # Dedicated STA worker
        self._cmd_queue: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._worker_ready = threading.Event()

        # Per-request synchronisation
        self._done_events: list[threading.Event] = []
        self._results: dict = {}   # request id → return value
        self._next_id = 0
        self._id_lock = threading.Lock()

        self._start_worker()

    # ── Public async API ────────────────────────────────────────────

    async def speak(self, text: str):
        if not text.strip():
            return
        if not self._worker or not self._worker.is_alive():
            logger.warning("SAPI worker not running; cannot speak")
            return

        req_id = self._push_command(_CMD_SPEAK, text)
        await asyncio.to_thread(self._wait_done, req_id)

    def stop(self):
        self._running = False
        if self._worker and self._worker.is_alive():
            self._push_command(_CMD_STOP, None)

    async def list_voices(self) -> list[dict]:
        if not self._worker or not self._worker.is_alive():
            return []
        req_id = self._push_command(_CMD_LIST, None)
        await asyncio.to_thread(self._wait_done, req_id)
        return self._results.pop(req_id, [])

    # ── Internal command dispatch ───────────────────────────────────

    def _push_command(self, cmd: int, payload) -> int:
        """Enqueue a command; return a request id for result retrieval."""
        with self._id_lock:
            req_id = self._next_id
            self._next_id += 1

        done = threading.Event()
        with self._id_lock:
            self._done_events.append((req_id, done))

        self._cmd_queue.put((cmd, payload, req_id))
        return req_id

    def _wait_done(self, req_id: int):
        """Block until the given request id completes."""
        # Find the matching event
        evt = None
        deadline = time.time() + 30.0
        while time.time() < deadline:
            with self._id_lock:
                for _req_id, _evt in self._done_events:
                    if _req_id == req_id:
                        evt = _evt
                        break
            if evt:
                break
            time.sleep(0.01)

        if evt is None:
            logger.warning("SAPI request %d timed out waiting for event", req_id)
            return

        evt.wait(timeout=30.0)

    def _signal_done(self, req_id: int, result=None):
        """Signal that a request has completed, storing its result."""
        self._results[req_id] = result
        with self._id_lock:
            for _req_id, evt in self._done_events:
                if _req_id == req_id:
                    evt.set()
                    break

    # ── STA worker thread ───────────────────────────────────────────

    def _start_worker(self):
        self._worker = threading.Thread(
            target=self._worker_loop, daemon=True, name="sapi-tts-worker"
        )
        self._worker.start()

    def _worker_loop(self):
        _com_init_sta()

        # Create the SpVoice ONCE on this thread
        try:
            import win32com.client
            voice = win32com.client.Dispatch("SAPI.SpVoice")
        except ImportError:
            logger.warning("pywin32 not installed; SAPI TTS unavailable")
            self._worker_ready.set()
            return
        except Exception as e:
            logger.warning("SAPI unavailable: %s", e)
            self._worker_ready.set()
            return

        # Select requested voice
        if self._voice_name:
            try:
                voices = voice.GetVoices()
                for i in range(voices.Count):
                    v = voices.Item(i)
                    desc = v.GetDescription()
                    if self._voice_name.lower() in desc.lower():
                        voice.Voice = v
                        logger.info("SAPI voice selected: %s", desc)
                        break
                else:
                    logger.info(
                        "SAPI voice '%s' not found; using default: %s",
                        self._voice_name,
                        voice.Voice.GetDescription(),
                    )
            except Exception as e:
                logger.warning("SAPI voice selection failed: %s", e)

        # Apply rate/volume
        try:
            voice.Rate = self._rate
            voice.Volume = self._volume
        except Exception:
            pass

        logger.info("SAPI TTS worker ready — voice: %s",
                     voice.Voice.GetDescription() if voice.Voice else "unknown")
        self._worker_ready.set()

        # ── Command loop ────────────────────────────────────────────
        while True:
            try:
                cmd, payload, req_id = self._cmd_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            if cmd == _CMD_QUIT:
                break

            elif cmd == _CMD_SPEAK:
                text = payload
                self._running = True

                if self._on_start:
                    try:
                        self._on_start(text)
                    except Exception:
                        pass

                try:
                    # Speak in async mode so stop() can interrupt
                    voice.Speak(text, 1)  # 1 = SVSFlagsAsync

                    # Block until done or stopped, pumping COM messages
                    import pythoncom
                    while voice.Status.RunningState != 1:  # SRSEDone
                        # Pump COM messages so callbacks fire
                        pythoncom.PumpWaitingMessages()
                        if not self._running:
                            try:
                                voice.Pause()
                                voice.Speak(" ", 3)  # purge
                            except Exception:
                                pass
                            break
                        time.sleep(0.02)

                except Exception as e:
                    logger.error("SAPI speak error: %s", e)

                self._running = False

                if self._on_complete:
                    try:
                        self._on_complete()
                    except Exception:
                        pass

                self._signal_done(req_id, True)

            elif cmd == _CMD_STOP:
                self._running = False
                try:
                    voice.Pause()
                    voice.Speak(" ", 3)  # purge backlog
                except Exception:
                    pass
                # Don't signal — stop is fire-and-forget

            elif cmd == _CMD_LIST:
                try:
                    voices = voice.GetVoices()
                    result = []
                    for i in range(voices.Count):
                        v = voices.Item(i)
                        result.append({
                            "name": v.GetDescription(),
                            "short_name": v.GetDescription(),
                            "locale": "",
                        })
                    self._signal_done(req_id, result)
                except Exception:
                    self._signal_done(req_id, [])

        # Cleanup
        try:
            import pythoncom
            pythoncom.CoUninitialize()
        except Exception:
            pass

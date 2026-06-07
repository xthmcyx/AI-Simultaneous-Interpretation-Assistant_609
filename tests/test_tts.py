"""Tests for TTS engine components."""

import pytest
import sys
import os


# ── SAPITTSEngine unit tests (mock COM, no real SAPI required) ──────

class TestSAPITTSEngine:
    """Unit tests for SAPITTSEngine — mocks win32com so tests run
    on any platform without a real SAPI installation."""

    @pytest.fixture(autouse=True)
    def _mock_win32com(self, monkeypatch):
        """Mock win32com and pythoncom so SAPI tests are platform-agnostic."""
        import types

        mod_win32com = types.ModuleType("win32com")
        mod_win32com_client = types.ModuleType("win32com.client")
        mod_pythoncom = types.ModuleType("pythoncom")

        # Track dispatched objects
        _spvoice = _MockSpVoice()

        def _mock_dispatch(progid):
            if "SAPI.SpVoice" in str(progid):
                return _spvoice
            return _MockDispatch()
        mod_win32com_client.Dispatch = _mock_dispatch
        mod_win32com.client = mod_win32com_client

        mod_pythoncom.CoInitializeEx = lambda _: None
        mod_pythoncom.CoUninitialize = lambda: None
        mod_pythoncom.PumpWaitingMessages = lambda: None

        monkeypatch.setitem(sys.modules, "win32com", mod_win32com)
        monkeypatch.setitem(sys.modules, "win32com.client", mod_win32com_client)
        monkeypatch.setitem(sys.modules, "pythoncom", mod_pythoncom)

    def test_engine_implements_tts_interface(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        from src.tts.engine import TTSEngine
        engine = SAPITTSEngine()
        assert isinstance(engine, TTSEngine)

    def test_initial_state(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine()
        assert engine._voice_name == ""
        assert engine._rate == 0
        assert engine._volume == 100
        assert not engine._running

    def test_custom_params(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine(voice="Microsoft Huihui", rate=2, volume=80)
        assert engine._voice_name == "Microsoft Huihui"
        assert engine._rate == 2
        assert engine._volume == 80

    def test_speak_empty_text_does_nothing(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine()
        loop = _new_event_loop()
        loop.run_until_complete(engine.speak(""))
        loop.run_until_complete(engine.speak("   "))
        # Should not raise and should not transition to running
        assert not engine._running

    def test_speak_starts_and_completes(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine()
        started = []
        completed = []

        engine.set_start_callback(lambda t: started.append(t))
        engine.set_complete_callback(lambda: completed.append(1))

        loop = _new_event_loop()
        loop.run_until_complete(engine.speak("你好"))

        assert len(started) == 1
        assert started[0] == "你好"
        assert len(completed) == 1

    def test_stop_flags_running_false(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine()
        engine.stop()
        assert not engine._running

    def test_list_voices_returns_list(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine()
        loop = _new_event_loop()
        voices = loop.run_until_complete(engine.list_voices())
        assert isinstance(voices, list)

    def test_callbacks_registered_on_base_class(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine()
        called = []

        engine.set_start_callback(lambda t: called.append(("start", t)))
        engine.set_complete_callback(lambda: called.append("done"))

        assert engine._on_start is not None
        assert engine._on_complete is not None

    def test_worker_starts_automatically(self):
        from src.tts.sapi_tts_engine import SAPITTSEngine
        engine = SAPITTSEngine()
        # Worker thread should be alive shortly after construction
        import time
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if engine._worker and engine._worker.is_alive():
                break
            time.sleep(0.05)
        assert engine._worker is not None
        assert engine._worker.is_alive()


# ── Mock COM objects ────────────────────────────────────────────────

class _MockSpVoice:
    """A minimal mock that mimics SAPI.SpVoice."""

    def __init__(self):
        self._voice = _MockVoice()

    @property
    def Voice(self):
        return self._voice

    @Voice.setter
    def Voice(self, v):
        self._voice = v

    @property
    def Status(self):
        return _MockStatus()

    @property
    def Rate(self):
        return self._rate

    @Rate.setter
    def Rate(self, v):
        self._rate = v

    @property
    def Volume(self):
        return self._volume

    @Volume.setter
    def Volume(self, v):
        self._volume = v

    def GetVoices(self):
        return _MockVoices()

    def Speak(self, text, flags=0):
        pass

    def Pause(self):
        pass

    def Resume(self):
        pass


class _MockVoice:
    def GetDescription(self):
        return "Mock Chinese Voice"

    def GetAttribute(self, _):
        return ""


class _MockStatus:
    RunningState = 1  # SRSEDone — so speak() exits immediately in tests


class _MockVoices:
    Count = 2

    @staticmethod
    def Item(i):
        return _MockVoice()


class _MockDispatch:
    """Generic fallback for any other COM object."""
    pass


def _new_event_loop() -> "asyncio.AbstractEventLoop":
    import asyncio
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop


# ── Existing tests ──────────────────────────────────────────────────

class TestTTSOutputQueue:
    """Tests for TTSOutputQueue."""

    @pytest.mark.asyncio
    async def test_enqueue_basic(self):
        from src.tts.output_queue import TTSOutputQueue
        from src.tts.edge_tts_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        queue = TTSOutputQueue(engine, max_queue_size=5)

        queue.enqueue("你好世界")
        assert queue.pending_count == 1

    @pytest.mark.asyncio
    async def test_enqueue_final_purges_non_final(self):
        from src.tts.output_queue import TTSOutputQueue
        from src.tts.edge_tts_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        queue = TTSOutputQueue(engine, max_queue_size=10)

        # Add non-final items
        queue.enqueue("streaming partial 1", is_final=False)
        queue.enqueue("streaming partial 2", is_final=False)
        assert queue.pending_count == 2

        # Add final version - should purge non-finals
        queue.enqueue("final version", is_final=True)
        assert queue.pending_count == 1

    @pytest.mark.asyncio
    async def test_queue_overflow(self):
        from src.tts.output_queue import TTSOutputQueue
        from src.tts.edge_tts_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        queue = TTSOutputQueue(engine, max_queue_size=3)

        for i in range(5):
            queue.enqueue(f"text {i}")

        # Should have dropped oldest items
        assert queue.pending_count <= 3

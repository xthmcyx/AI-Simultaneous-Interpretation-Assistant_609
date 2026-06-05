"""Tests for Windows SAPI ASR engine."""

import platform
import pytest
import numpy as np

from src.asr.engine import ASRSegment


class TestWindowsSAPIEngineUnit:
    """Unit tests for WindowsSAPIEngine (no COM required)."""

    @pytest.fixture
    def engine(self):
        """Create a WindowsSAPIEngine for testing."""
        from src.asr.sapi_engine import WindowsSAPIEngine
        return WindowsSAPIEngine(language="en_us")

    def test_initialization(self, engine):
        """Engine starts in stopped state with correct language."""
        assert not engine.is_running
        assert engine._language == "en_us"

    def test_custom_language(self):
        """Engine accepts custom language code."""
        from src.asr.sapi_engine import WindowsSAPIEngine
        engine = WindowsSAPIEngine(language="zh_cn")
        assert engine._language == "zh_cn"

    def test_feed_audio_is_noop(self, engine):
        """feed_audio() should silently ignore audio data."""
        # Should not raise
        audio = np.ones(16000, dtype=np.float32)
        engine.feed_audio(audio)
        engine.feed_audio(np.array([], dtype=np.float32))

    def test_process_audio_returns_empty_list(self, engine):
        """process_audio() should return empty list."""
        audio = np.ones(16000, dtype=np.float32)
        result = engine.process_audio(audio)
        assert result == []
        # Also works with empty audio
        assert engine.process_audio(np.array([], dtype=np.float32)) == []

    def test_collect_results_empty(self, engine):
        """collect_results() should return empty list (SAPI emits via callbacks)."""
        results = engine.collect_results()
        assert results == []

    def test_segment_callback_registration(self, engine):
        """Segment callback should store and fire correctly."""
        received = []
        engine.set_segment_callback(lambda seg: received.append(seg))
        seg = ASRSegment(text="hello", start_time=0.0, end_time=1.0)
        engine._emit_segment(seg)
        assert len(received) == 1
        assert received[0].text == "hello"

    def test_partial_callback_registration(self, engine):
        """Partial callback should store and fire correctly."""
        received = []
        engine.set_partial_callback(lambda text: received.append(text))
        engine._emit_partial("testing 123")
        assert received == ["testing 123"]

    def test_handle_recognition_emits_both_callbacks(self, engine):
        """_handle_recognition() should emit partial + finalized segment."""
        segments = []
        partials = []
        engine.set_segment_callback(lambda seg: segments.append(seg))
        engine.set_partial_callback(lambda text: partials.append(text))

        engine._handle_recognition("hello world")

        assert len(partials) == 1
        assert partials[0] == "hello world"
        assert len(segments) == 1
        assert segments[0].text == "hello world"
        assert segments[0].is_final is True
        assert segments[0].confidence == 0.7

    def test_handle_recognition_ignores_empty(self, engine):
        """_handle_recognition() should ignore empty/whitespace strings."""
        segments = []
        engine.set_segment_callback(lambda seg: segments.append(seg))

        engine._handle_recognition("")
        engine._handle_recognition("   ")
        engine._handle_recognition(None)

        assert len(segments) == 0

    def test_handle_recognition_preserves_case(self, engine):
        """_handle_recognition() should preserve original casing from SAPI."""
        segments = []
        engine.set_segment_callback(lambda seg: segments.append(seg))

        engine._handle_recognition("Hello, World!")

        assert len(segments) == 1
        assert segments[0].text == "Hello, World!"

    def test_platform_check_passes_on_windows(self):
        """_check_platform should not raise on Windows with pywin32 installed."""
        from src.asr.sapi_engine import WindowsSAPIEngine
        engine = WindowsSAPIEngine()

        if platform.system() == "Windows":
            engine._check_platform()  # should pass silently

    def test_error_callback_registration(self, engine):
        """set_error_callback should store the callback."""
        errors = []
        engine.set_error_callback(lambda msg: errors.append(msg))
        assert engine._on_error is not None

        # Test firing
        engine._on_error("test error")
        assert errors == ["test error"]

    def test_current_partial_returns_last_text(self, engine):
        """current_partial should return cached last recognized text."""
        assert engine.current_partial == ""

        engine._handle_recognition("hello world")
        assert engine.current_partial == "hello world"

        engine._handle_recognition("new text")
        assert engine.current_partial == "new text"

    def test_is_connected_property(self, engine):
        """is_connected should return _running for SAPI (local COM)."""
        assert not engine.is_connected
        engine._running = True
        assert engine.is_connected
        engine._running = False
        assert not engine.is_connected

    def test_buffer_duration_is_zero(self, engine):
        """SAPI manages its own mic — buffer_duration is always 0.0."""
        assert engine.buffer_duration == 0.0

    def test_handle_recognition_caches_text_before_emit(self, engine):
        """_handle_recognition should cache text before emitting callbacks."""
        segments = []
        partials = []
        engine.set_segment_callback(lambda seg: segments.append(seg))
        engine.set_partial_callback(lambda text: partials.append(text))

        # Register a segment callback that reads current_partial
        partial_at_segment_time = []

        def capture_partial(seg):
            partial_at_segment_time.append(engine.current_partial)

        engine.set_segment_callback(capture_partial)

        engine._handle_recognition("test phrase")

        # The cached text should equal the recognized text at segment time
        assert partial_at_segment_time[0] == "test phrase"

    def test_empty_and_whitespace_does_not_change_cache(self, engine):
        """Empty/whitespace phrases should not overwrite _last_text cache."""
        engine._handle_recognition("first real text")
        assert engine.current_partial == "first real text"

        engine._handle_recognition("")
        assert engine.current_partial == "first real text"  # unchanged

        engine._handle_recognition("   ")
        assert engine.current_partial == "first real text"  # unchanged

    def test_sapi_event_sink_silent_on_com_error(self):
        """_SapiEventSink.OnRecognition should not crash on COM errors."""
        from src.asr.sapi_engine import WindowsSAPIEngine, _SapiEventSink

        engine = WindowsSAPIEngine()
        sink = _SapiEventSink(engine)

        # Simulate a COM object that raises on GetPhrase
        class BadResult:
            def GetPhrase(self):
                raise RuntimeError("COM error")

        # Should not raise
        sink.OnRecognition(0, 0, 0, BadResult())

    def test_sapi_event_sink_normal_path(self):
        """_SapiEventSink.OnRecognition should forward recognized text."""
        from src.asr.sapi_engine import WindowsSAPIEngine, _SapiEventSink

        engine = WindowsSAPIEngine()
        segments = []
        engine.set_segment_callback(lambda seg: segments.append(seg))

        sink = _SapiEventSink(engine)

        # Mock a valid COM recognition result
        class PhraseObj:
            def GetText(self):
                return "hello from COM"

        class GoodResult:
            def GetPhrase(self):
                return PhraseObj()

        sink.OnRecognition(0, 0, 0, GoodResult())
        assert len(segments) == 1
        assert segments[0].text == "hello from COM"

    def test_platform_check_raises_on_linux_mock(self):
        """_check_platform should raise RuntimeError on non-Windows."""
        from src.asr.sapi_engine import WindowsSAPIEngine
        import platform

        if platform.system() == "Windows":
            pytest.skip("This test is for non-Windows platforms")

        engine = WindowsSAPIEngine()
        with pytest.raises(RuntimeError):
            engine._check_platform()

    def test_handle_recognition_callback_exception_is_contained(self, engine):
        """If a segment callback raises, _handle_recognition should not crash."""
        def bad_callback(seg):
            raise RuntimeError("callback explosion")

        engine.set_segment_callback(bad_callback)
        # Should not raise — exception is caught internally
        engine._handle_recognition("this will explode in callback but survive")

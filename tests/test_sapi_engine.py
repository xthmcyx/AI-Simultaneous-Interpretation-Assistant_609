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

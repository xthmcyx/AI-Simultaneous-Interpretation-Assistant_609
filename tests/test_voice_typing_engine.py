"""Tests for VoiceTypingEngine (Win+H ASR engine)."""

import time
import pytest
from src.asr.voice_typing_engine import VoiceTypingEngine
from src.asr.engine import ASRSegment


class TestVoiceTypingEngineInit:
    """Test engine initialization and interface contract."""

    def test_engine_implements_asr_interface(self):
        engine = VoiceTypingEngine()
        assert hasattr(engine, "start")
        assert hasattr(engine, "stop")
        assert hasattr(engine, "feed_audio")
        assert hasattr(engine, "process_audio")
        assert hasattr(engine, "collect_results")

    def test_initial_state_not_running(self):
        engine = VoiceTypingEngine()
        assert engine.is_running is False
        assert engine.is_connected is False

    def test_initial_properties(self):
        engine = VoiceTypingEngine()
        assert engine.current_partial == ""
        assert engine.buffer_duration == 0.0
        assert engine._dialog is None


class TestVoiceTypingEngineFeedAudio:
    """feed_audio and process_audio are no-ops (same pattern as SAPI)."""

    def test_feed_audio_is_noop(self):
        import numpy as np
        engine = VoiceTypingEngine()
        audio = np.zeros(1600, dtype=np.float32)
        # Should not raise
        engine.feed_audio(audio)

    def test_process_audio_returns_empty(self):
        import numpy as np
        engine = VoiceTypingEngine()
        audio = np.zeros(1600, dtype=np.float32)
        result = engine.process_audio(audio)
        assert result == []

    def test_collect_results_returns_empty_list(self):
        engine = VoiceTypingEngine()
        assert engine.collect_results() == []


class TestSentenceSplitting:
    """Test the sentence boundary detection logic."""

    def test_empty_text_produces_no_segment(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        segments = engine._extract_new_segments("")
        assert segments == []

    def test_no_change_produces_no_segment(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        engine._last_text = "Hello world."
        segments = engine._extract_new_segments("Hello world.")
        assert segments == []

    def test_new_sentence_with_period(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        segments = engine._extract_new_segments("Hello world.")
        assert len(segments) == 1
        assert segments[0].text == "Hello world."
        assert segments[0].is_final is True
        assert segments[0].confidence == 1.0

    def test_new_sentence_with_question_mark(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        segments = engine._extract_new_segments("How are you?")
        assert len(segments) == 1
        assert segments[0].text == "How are you?"

    def test_new_sentence_with_exclamation(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        segments = engine._extract_new_segments("Great!")
        assert len(segments) == 1
        assert segments[0].text == "Great!"

    def test_multiple_sentences_in_one_chunk(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        text = "Hello world. How are you? I am fine."
        segments = engine._extract_new_segments(text)
        assert len(segments) == 3
        assert segments[0].text == "Hello world."
        assert segments[1].text == "How are you?"
        assert segments[2].text == "I am fine."

    def test_incremental_text_accumulation(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        # First chunk: partial sentence
        segs1 = engine._extract_new_segments("This is")
        assert segs1 == []  # No sentence boundary yet
        assert engine._pending_text == "This is"

        # Second chunk: completes the sentence
        segs2 = engine._extract_new_segments("This is a test.")
        assert len(segs2) == 1
        assert "test" in segs2[0].text
        assert engine._pending_text == ""

    def test_partial_does_not_duplicate(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        engine._extract_new_segments("Hello world.")
        # Feed same text again — should not re-emit
        segs = engine._extract_new_segments("Hello world.")
        assert segs == []

    def test_confidence_default(self):
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        segments = engine._extract_new_segments("Test.")
        assert segments[0].confidence == 1.0  # Win+H doesn't provide confidence


class TestVoiceTypingEngineCallbacks:
    """Test that ASRSegment callbacks fire correctly."""

    def test_segment_callback_fires_via_emit(self):
        engine = VoiceTypingEngine()
        received = []

        engine.set_segment_callback(lambda seg: received.append(seg))
        engine._reset_text_state()
        segments = engine._extract_new_segments("Hello world.")

        # _extract_new_segments emits via _emit_segment
        assert len(received) == 1
        assert received[0].text == "Hello world."
        assert len(segments) == 1

    def test_error_callback_registration(self):
        engine = VoiceTypingEngine()
        errors = []
        engine.set_error_callback(lambda msg: errors.append(msg))
        engine._handle_error("test error")
        assert len(errors) == 1
        assert errors[0] == "test error"


class TestVoiceTypingEngineStop:
    """Test stop behavior without GUI."""

    def test_stop_when_not_running(self):
        engine = VoiceTypingEngine()
        # Should not raise
        engine.stop()

    def test_stop_clears_running_flag(self):
        engine = VoiceTypingEngine()
        engine._running = True
        engine._dialog = None  # No dialog created
        engine.stop()
        assert engine._running is False
        assert engine.is_connected is False

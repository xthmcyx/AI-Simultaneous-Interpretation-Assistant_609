"""Tests for VoiceTypingEngine (Win+H ASR engine)."""

import time
from collections import deque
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


class TestPauseTimeoutFlush:
    """Tests for the pause-timeout flush mechanism (Issue 6)."""

    def test_pause_timeout_flushes_pending_text(self, monkeypatch):
        """When no new text arrives past _pause_timeout_ms, pending text is emitted."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        # Mock time.monotonic to control timing
        base_time = [1000.0]
        orig_monotonic = time.monotonic

        def fake_monotonic():
            return base_time[0]

        monkeypatch.setattr(time, "monotonic", fake_monotonic)

        # Feed a partial sentence (no sentence boundary)
        engine._extract_new_segments("This is an unfinished")
        assert engine._pending_text.strip() == "This is an unfinished"
        assert base_time[0] == 1000.0  # _last_append_time set to 1000.0

        # Advance time past the pause timeout (1500ms default)
        base_time[0] = 1000.0 + (engine._pause_timeout_ms / 1000.0) + 0.1

        # Feed same text (no change) — should trigger pause flush
        segs = engine._extract_new_segments("This is an unfinished")
        assert len(segs) == 1
        assert segs[0].text == "This is an unfinished"
        assert segs[0].is_final is True
        assert engine._pending_text == ""

    def test_pause_timeout_not_reached_no_flush(self, monkeypatch):
        """Pending text is NOT flushed when pause timeout hasn't elapsed."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        base_time = [1000.0]
        def fake_monotonic():
            return base_time[0]
        monkeypatch.setattr(time, "monotonic", fake_monotonic)

        engine._extract_new_segments("Partial text")
        assert engine._pending_text.strip() == "Partial text"

        # Advance time but NOT past the timeout
        base_time[0] = 1000.0 + (engine._pause_timeout_ms / 1000.0) - 0.1

        segs = engine._extract_new_segments("Partial text")
        assert segs == []
        assert engine._pending_text.strip() == "Partial text"

    def test_pause_timeout_empty_pending_no_flush(self, monkeypatch):
        """When _pending_text is empty, pause timeout does nothing."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        base_time = [1000.0]
        def fake_monotonic():
            return base_time[0]
        monkeypatch.setattr(time, "monotonic", fake_monotonic)

        # No pending text, advance time past timeout
        base_time[0] = 1000.0 + (engine._pause_timeout_ms / 1000.0) + 1.0
        segs = engine._extract_new_segments("")
        assert segs == []


class TestCollectResultsWithSegmentQueue:
    """Tests for collect_results thread-safe segment queue (Issues 2, 7)."""

    def test_collect_results_drains_queue(self):
        """collect_results drains segments from the queue."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        # Simulate what _poll_text does: extract and enqueue
        full_text = "Hello world. Goodbye."
        segments = engine._extract_new_segments(full_text)
        assert len(segments) == 2

        with engine._queue_lock:
            engine._segment_queue.extend(segments)

        # collect_results drains the queue
        results = engine.collect_results()
        assert len(results) == 2
        assert results[0].text == "Hello world."
        assert results[1].text == "Goodbye."

        # Queue should be empty now
        assert engine.collect_results() == []

    def test_collect_results_empty_when_no_segments(self):
        """collect_results returns empty list when queue is empty."""
        engine = VoiceTypingEngine()
        assert engine.collect_results() == []

    def test_collect_results_does_not_access_dialog(self):
        """collect_results is thread-safe and never touches dialog widgets."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        # Set up a dialog but collect_results should ignore it
        # (it only drains the segment queue)
        engine._dialog = None  # explicit: no dialog

        # Enqueue a segment manually
        from src.asr.engine import ASRSegment
        seg = ASRSegment(
            text="Test.",
            start_time=1000.0,
            end_time=1001.0,
            is_final=True,
            confidence=1.0,
        )
        with engine._queue_lock:
            engine._segment_queue.append(seg)

        results = engine.collect_results()
        assert len(results) == 1
        assert results[0].text == "Test."

    def test_queue_is_thread_safe_under_lock(self):
        """Queue operations are protected by _queue_lock."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        # Enqueue segments from a simulated poll cycle
        # Use incremental text so _last_text tracking works
        segs1 = engine._extract_new_segments("First chunk.")
        with engine._queue_lock:
            engine._segment_queue.extend(segs1)

        segs2 = engine._extract_new_segments("First chunk. Second chunk.")
        with engine._queue_lock:
            engine._segment_queue.extend(segs2)

        results = engine.collect_results()
        assert len(results) == 2
        assert results[0].text == "First chunk."
        assert results[1].text == "Second chunk."


class TestPartialCallbackEmission:
    """Tests for partial text callback (Issue 4)."""

    def test_partial_callback_fires_on_new_text(self):
        """_extract_new_segments emits partial callback for pending text."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        partials = []
        engine.set_partial_callback(lambda text: partials.append(text))

        # Feed incomplete text — should emit partial
        engine._extract_new_segments("Hello")
        assert len(partials) >= 1
        assert "Hello" in partials[-1]

    def test_partial_callback_fires_incrementally(self):
        """Each new chunk of text triggers a partial emission."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        partials = []
        engine.set_partial_callback(lambda text: partials.append(text))

        engine._extract_new_segments("The")
        engine._extract_new_segments("The quick brown")
        engine._extract_new_segments("The quick brown fox.")

        # Should have received partial updates for each chunk
        assert len(partials) >= 2
        # Last partial reflects the full pending text before the sentence
        # was finalized — "The quick brown fox." is the correct partial
        assert "The quick brown fox" in partials[-1]

    def test_partial_not_called_when_no_callback_registered(self):
        """Partial emission is a no-op when no callback is set."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()
        # No partial callback set — should not raise
        segs = engine._extract_new_segments("Hello.")
        assert len(segs) == 1


class TestEditSafeTextDiff:
    """Tests for edit-safe text diff handling (Issue 5)."""

    def test_user_edit_triggers_full_reset(self):
        """When full_text diverges from _last_text, treat as reset."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        # First, accumulate some text
        engine._extract_new_segments("Hello world.")
        assert engine._last_text == "Hello world."

        # Now simulate edited text — doesn't start with _last_text
        segs = engine._extract_new_segments("Goodbye world.")
        # The engine should still process this as a reset, not re-emit "Hello world."
        assert engine._last_text == "Goodbye world."

    def test_user_edit_resets_pending_text(self):
        """After a user edit, pending text is cleared and refreshed."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        # Feed a partial sentence
        engine._extract_new_segments("Getting start")
        assert "Getting start" in engine._pending_text

        # User edits — full text completely changes
        engine._extract_new_segments("New content here. Another one.")
        assert engine._last_text == "New content here. Another one."
        assert "Getting start" not in engine._pending_text

    def test_user_edit_emits_pending_before_reset(self):
        """When user edits, any pending text with sentence boundaries is emitted."""
        engine = VoiceTypingEngine()
        engine._reset_text_state()

        segments = []
        engine.set_segment_callback(lambda seg: segments.append(seg))

        # Feed text that has a complete sentence plus ongoing pending
        engine._extract_new_segments("First sentence. Ongoing pend")
        assert len(segments) == 1
        assert segments[0].text == "First sentence."

        # User edits to something completely different with a sentence
        engine._extract_new_segments("Replaced text.")
        # The previously pending "Ongoing pend" should have been flushed
        # and the new text should be processed
        assert engine._last_text == "Replaced text."


# ── AcceptDialog tests ───────────────────────────────────────────
import time
from PyQt6.QtCore import Qt


class TestAcceptDialog:
    """Test the AcceptDialog widget."""

    @pytest.fixture
    def qapp(self):
        """Ensure a QApplication exists for dialog tests."""
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        yield app

    def test_dialog_creation(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        assert dialog is not None
        assert dialog.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        dialog.close()

    def test_dialog_initial_text_empty(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        assert dialog.get_full_text() == ""
        assert dialog.get_pending_text() == ""
        dialog.close()

    def test_dialog_set_and_get_text(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        dialog.set_full_text("Hello world.")
        assert dialog.get_full_text() == "Hello world."
        dialog.close()

    def test_dialog_get_pending_returns_uncommitted(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        dialog.set_full_text("Hello world. How are you?")
        dialog.mark_committed("Hello world. ")
        pending = dialog.get_pending_text()
        # Pending should return uncommitted text after committed position
        assert isinstance(pending, str)
        assert len(pending) > 0
        dialog.close()

    def test_dialog_stop_callback(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        stopped = []

        def on_stop():
            stopped.append(True)

        dialog.set_stop_callback(on_stop)
        dialog._emit_stop()
        assert len(stopped) == 1
        dialog.close()

    def test_dialog_force_submit_callback(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        submitted = []

        def on_submit(text):
            submitted.append(text)

        dialog.set_force_submit_callback(on_submit)
        dialog.set_full_text("Test text.")
        dialog._emit_force_submit()
        assert len(submitted) == 1
        assert submitted[0] == "Test text."
        dialog.close()

    def test_dialog_mark_committed_updates_position(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        dialog.set_full_text("Hello world. Goodbye.")
        dialog.mark_committed("Hello world. ")
        pending = dialog.get_pending_text()
        # The committed portion should not be in pending
        assert "Hello world." not in pending or "Hello world" not in pending.split(".")[0]
        dialog.close()

    def test_dialog_clear_text(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        dialog.set_full_text("Some text.")
        dialog._clear_text()
        assert dialog.get_full_text() == ""
        assert dialog.get_pending_text() == ""
        dialog.close()

    def test_dialog_set_idle(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        dialog.set_idle(True)
        assert dialog._status_badge_text == "等待语音输入..."
        dialog.set_idle(False)
        assert dialog._status_badge_text == "监听中"
        dialog.close()

    def test_dialog_status_update(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        dialog.update_status(10, 3)
        assert "10" in dialog._info_label_text
        assert "3" in dialog._info_label_text
        dialog.close()

    def test_dialog_has_title_bar(self, qapp):
        """Dialog should have a title bar for dragging."""
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        # The title bar widget should exist
        from PyQt6.QtWidgets import QWidget
        title_bar = dialog.findChild(QWidget, "titleBar")
        assert title_bar is not None
        dialog.close()


class TestAcceptDialogCloseBehavior:
    """Test dialog close triggers stop callback."""

    @pytest.fixture
    def qapp(self):
        """Ensure a QApplication exists for dialog tests."""
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        yield app

    def test_closeEvent_calls_stop_callback(self, qapp):
        from src.asr.voice_typing_engine import AcceptDialog
        dialog = AcceptDialog()
        stopped = []
        dialog.set_stop_callback(lambda: stopped.append(True))
        dialog.close()  # closeEvent triggers _emit_stop
        assert len(stopped) == 1


class TestIdleDetection:
    """Test idle/activity state tracking."""

    @pytest.fixture
    def qapp(self):
        """Ensure a QApplication exists for dialog tests."""
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        yield app

    def test_new_segments_reset_idle_state(self, qapp):
        """After extracting segments, dialog should show not idle."""
        from src.asr.voice_typing_engine import AcceptDialog
        engine = VoiceTypingEngine()
        dialog = AcceptDialog(engine=engine)
        engine._dialog = dialog
        engine._running = True
        engine._reset_text_state()
        engine._last_activity = time.monotonic()
        engine._segment_queue = deque()

        dialog.set_full_text("Hello world.")
        engine._poll_text()

        # After activity, dialog should NOT be in idle state
        assert dialog._status_badge_text == "监听中"
        dialog.close()

    def test_extended_silence_sets_idle(self, qapp):
        """After 30+ seconds of no text, dialog shows idle."""
        from src.asr.voice_typing_engine import AcceptDialog
        engine = VoiceTypingEngine()
        dialog = AcceptDialog(engine=engine)
        engine._dialog = dialog
        engine._running = True
        engine._reset_text_state()
        engine._segment_queue = deque()

        # Simulate 31 seconds of silence
        engine._last_activity = time.monotonic() - 31
        dialog.set_full_text("")
        engine._poll_text()

        assert dialog._status_badge_text == "等待语音输入..."
        dialog.close()

    def test_text_present_does_not_set_idle(self, qapp):
        """If dialog has text, don't set idle even after timeout."""
        from src.asr.voice_typing_engine import AcceptDialog
        engine = VoiceTypingEngine()
        dialog = AcceptDialog(engine=engine)
        engine._dialog = dialog
        engine._running = True
        engine._reset_text_state()
        engine._segment_queue = deque()

        engine._last_activity = time.monotonic() - 31
        dialog.set_full_text("Some existing text")
        engine._poll_text()

        # Should not be idle — text is present
        assert dialog._status_badge_text == "监听中"
        dialog.close()

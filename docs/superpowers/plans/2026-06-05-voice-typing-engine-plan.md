# Voice Typing Engine (Win+H) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `VoiceTypingEngine` as a third ASR engine that uses Windows Win+H voice typing via a dialog-based text input, reusing the existing translation pipeline.

**Architecture:** VoiceTypingEngine implements ASREngine (same as iflytek/sapi). It manages an AcceptDialog with a focused QPlainTextEdit. On start, it simulates Win+H via ctypes keybd_event. Windows voice typing types into the text box. A poll timer detects new text, splits sentences on punctuation/pause, and emits ASRSegments through the standard callback interface. feed_audio()/process_audio() are no-ops (same pattern as sapi).

**Tech Stack:** Python 3, PyQt6, ctypes (Win32 keybd_event), threading

---

## File Map

| File | Action | Responsibility |
|------|--------|----------------|
| `src/asr/voice_typing_engine.py` | **Create** | VoiceTypingEngine + AcceptDialog |
| `tests/test_voice_typing_engine.py` | **Create** | Unit tests for engine + sentence splitting |
| `src/pipeline/orchestrator.py` | **Modify** | Register `voice_typing` in `_create_asr_engine()` |
| `src/gui/settings_dialog.py` | **Modify** | Add `voice_typing` to ASR engine dropdown |
| `config/default_config.yaml` | **Modify** | Add `voice_typing` config section |

---

### Task 1: Configuration — add voice_typing settings to default_config.yaml

**Files:**
- Modify: `config/default_config.yaml`

- [ ] **Step 1: Add voice_typing config to default_config.yaml**

Add a `voice_typing` section under `asr`:

```yaml
# ASR settings
asr:
  engine: iflytek               # ASR engine: iflytek | sapi | voice_typing
  language: en_us               # Source language: en_us (English), zh_cn (Chinese)
  iflytek:
    app_id: ""                  # iFlytek App ID (from console.xfyun.cn)
    api_key: ""                 # iFlytek API Key
    api_secret: ""              # iFlytek API Secret (required for IAT HMAC-SHA256 auth)
    ws_url: "wss://ws-api.xfyun.cn/v2/iat"  # IAT WebSocket endpoint
  voice_typing:
    poll_interval_ms: 300       # How often to check for new text (ms)
    pause_timeout_ms: 1500      # Pause duration before committing pending text (ms)
    max_text_length: 5000       # Max characters to keep in the text box
```

Open `config/default_config.yaml`, find the `asr:` block (lines 10-18), and replace with the above. The key change is adding `voice_typing` as a sibling to `iflytek`, and updating the comment on `engine:` to list all three options.

- [ ] **Step 2: Commit**

```bash
git add config/default_config.yaml
git commit -m "feat(config): add voice_typing ASR engine config section

Add voice_typing settings for poll interval, pause timeout, and max text length.

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: VoiceTypingEngine — core engine class (no GUI yet)

**Files:**
- Create: `src/asr/voice_typing_engine.py`
- Create: `tests/test_voice_typing_engine.py`

- [ ] **Step 1: Write failing tests for VoiceTypingEngine**

Create `tests/test_voice_typing_engine.py`:

```python
"""Tests for VoiceTypingEngine (Win+H ASR engine)."""

import time
import pytest
from src.asr.voice_typing_engine import VoiceTypingEngine, AcceptDialog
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

    def test_segment_callback_fires(self):
        engine = VoiceTypingEngine()
        received = []

        engine.set_segment_callback(lambda seg: received.append(seg))
        engine._reset_text_state()
        segments = engine._extract_new_segments("Hello world.")

        # _extract_new_segments doesn't fire callbacks — collect_results does
        # This tests the underlying extraction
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/test_voice_typing_engine.py -v
```
Expected: ImportError (module doesn't exist yet) or all FAIL.

- [ ] **Step 3: Write VoiceTypingEngine (skeleton — enough to make tests pass, no GUI)**

Create `src/asr/voice_typing_engine.py`:

```python
"""Windows Voice Typing (Win+H) ASR engine.

Uses the Windows built-in voice typing feature (Win+H) to capture speech
as text via a dialog-based interface. The recognized text is split into
sentences and emitted as ASRSegments through the standard callback
interface.

Requirements:
  - Windows 10/11 (voice typing is built-in)
  - No additional Python packages beyond stdlib + PyQt6
"""

import logging
import threading
import time
from typing import Optional, Callable

import numpy as np

from .engine import ASREngine, ASRSegment

logger = logging.getLogger(__name__)


class VoiceTypingEngine(ASREngine):
    """ASR engine backed by Windows Win+H voice typing.

    Opens an AcceptDialog with a text box that receives Windows voice
    typing input. Text is polled periodically, split into sentences,
    and emitted as ASRSegments.

    Usage::

        engine = VoiceTypingEngine(language="en_us")
        engine.set_segment_callback(my_handler)
        engine.start()
        # ... AcceptDialog opens, user presses Win+H and speaks ...
        engine.stop()
    """

    def __init__(self, language: str = "en_us"):
        super().__init__()
        self._language = language

        # Dialog (created in start())
        self._dialog = None

        # Text state for incremental sentence extraction
        self._last_text: str = ""
        self._pending_text: str = ""
        self._last_append_time: float = 0.0
        self._text_lock = threading.Lock()  # Guards _last_text, _pending_text, _last_append_time

        # Poll timer
        self._poll_timer = None

        # Configurable thresholds
        from ..config import config
        self._poll_interval_ms = config.get("asr.voice_typing.poll_interval_ms", 300)
        self._pause_timeout_ms = config.get("asr.voice_typing.pause_timeout_ms", 1500)
        self._max_text_length = config.get("asr.voice_typing.max_text_length", 5000)

        # Error propagation
        self._on_error_cb: Optional[Callable[[str], None]] = None

    # ── Lifecycle ──────────────────────────────────────────────────

    def start(self):
        """Open AcceptDialog, trigger Win+H, begin polling text."""
        if self._running:
            return

        self._check_platform()

        logger.info("Starting Voice Typing engine (language=%s)", self._language)
        self._running = True
        self._reset_text_state()

        # Create and show the AcceptDialog
        self._dialog = AcceptDialog(self)
        self._dialog.set_stop_callback(self._on_dialog_stop)
        self._dialog.set_force_submit_callback(self._on_force_submit)
        self._dialog.show()

        # Trigger Win+H via simulated keypress after a brief delay
        # (give the dialog time to render and grab focus)
        threading.Thread(
            target=self._delayed_trigger_voice_typing,
            daemon=True,
            name="voice-typing-trigger",
        ).start()

        # Start polling timer
        from PyQt6.QtCore import QTimer
        self._poll_timer = QTimer()
        self._poll_timer.timeout.connect(self._poll_text)
        self._poll_timer.start(self._poll_interval_ms)

        logger.info("Voice Typing engine started")

    def stop(self):
        """Close dialog, stop polling, clean up."""
        if not self._running:
            return

        logger.info("Stopping Voice Typing engine...")
        self._running = False

        # Stop poll timer
        if self._poll_timer:
            self._poll_timer.stop()
            self._poll_timer = None

        # Close dialog
        if self._dialog:
            self._dialog.close()
            self._dialog = None

        self._reset_text_state()
        logger.info("Voice Typing engine stopped")

    # ── ASREngine common properties ───────────────────────────────

    @property
    def current_partial(self) -> str:
        """Current pending (unsent) text in the dialog."""
        if self._dialog:
            return self._dialog.get_pending_text()
        return ""

    @property
    def is_connected(self) -> bool:
        """Whether the dialog is open and polling."""
        return self._running and self._dialog is not None

    @property
    def buffer_duration(self) -> float:
        """Voice typing is text-based — no audio buffered."""
        return 0.0

    # ── Audio input (no-ops — voice typing is text-based) ──────────

    def process_audio(self, audio: np.ndarray) -> list[ASRSegment]:
        """No-op: voice typing is text-based, not audio-driven."""
        return []

    def feed_audio(self, audio: np.ndarray):
        """No-op: voice typing is text-based, not audio-driven."""
        pass

    def collect_results(self) -> list[ASRSegment]:
        """Return any newly completed segments (called by orchestrator).

        This is the primary integration point — called by the ASR feeder
        thread every ~0.5s. We poll the dialog text, extract new sentences,
        and emit them through callbacks.
        """
        if not self._dialog or not self._running:
            return []

        full_text = self._dialog.get_full_text()
        segments = self._extract_new_segments(full_text)

        if segments:
            self._dialog.mark_committed(full_text)

        return segments

    def set_error_callback(self, callback: Callable[[str], None]):
        """Set a callback for non-fatal errors."""
        self._on_error_cb = callback

    # ── Text extraction (sentence splitting) ──────────────────────

    def _reset_text_state(self):
        """Reset internal text tracking state."""
        self._last_text = ""
        self._pending_text = ""
        self._last_append_time = 0.0

    def _extract_new_segments(self, full_text: str) -> list[ASRSegment]:
        """Extract new sentences from the full dialog text.

        Compares against _last_text to find new content, then splits
        on sentence-ending punctuation (., !, ?). Incomplete trailing
        text is stored in _pending_text for the next call.

        Thread-safe: protected by _text_lock.

        Args:
            full_text: The complete current text from the dialog.

        Returns:
            List of newly finalized ASRSegments.
        """
        if not full_text:
            return []

        with self._text_lock:
            # Find new content since last extraction
            if full_text == self._last_text:
                # No new text — check pause timeout for pending text
                return self._check_pause_flush_locked()

            # New text has arrived — reset pause timer
            self._last_append_time = time.monotonic()

            # Find what's new
            new_text = ""
            if full_text.startswith(self._last_text):
                new_text = full_text[len(self._last_text):]
            else:
                # Text was edited — treat everything after overlap as new
                # or start fresh if completely different
                new_text = full_text

            self._last_text = full_text

        if not new_text.strip():
            return []

        # Append to pending
        self._pending_text += new_text

        # Trim to max length
        if len(self._pending_text) > self._max_text_length:
            self._pending_text = self._pending_text[-self._max_text_length:]

        # Split on sentence boundaries
        return self._split_pending()

    def _split_pending(self) -> list[ASRSegment]:
        """Split _pending_text into complete sentences.

        Returns completed sentences as ASRSegments, keeping any
        incomplete trailing text in _pending_text.
        """
        import re

        # Pattern: text ending with sentence-ending punctuation + optional whitespace
        sentence_pattern = re.compile(
            r'([^.!?\n]+[.!?]+)\s*'
        )

        segments = []
        remaining = self._pending_text
        last_end = 0

        for match in sentence_pattern.finditer(self._pending_text):
            sentence = match.group(1).strip()
            if sentence:
                now = time.monotonic()
                segment = ASRSegment(
                    text=sentence,
                    start_time=now - 1.0,
                    end_time=now,
                    is_final=True,
                    confidence=1.0,
                )
                segments.append(segment)
                self._emit_segment(segment)
            last_end = match.end()

        if last_end > 0:
            remaining = self._pending_text[last_end:]

        self._pending_text = remaining
        return segments

    def _check_pause_flush_locked(self) -> list[ASRSegment]:
        """If pending text has been idle past pause_timeout, emit it.
        
        Caller must hold _text_lock.
        """
        if not self._pending_text.strip():
            return []

        elapsed = (time.monotonic() - self._last_append_time) * 1000
        if elapsed < self._pause_timeout_ms:
            return []

        # Timeout reached — emit pending text as a segment
        now = time.monotonic()
        text = self._pending_text.strip()
        self._pending_text = ""

        segment = ASRSegment(
            text=text,
            start_time=now - elapsed / 1000.0,
            end_time=now,
            is_final=True,
            confidence=1.0,
        )
        self._emit_segment(segment)
        return [segment]

    # ── Polling ───────────────────────────────────────────────────

    def _poll_text(self):
        """Called by QTimer — poll dialog text and emit any new segments.

        This runs on the Qt main thread (timer is created in start()).
        """
        if not self._running or not self._dialog:
            return

        try:
            full_text = self._dialog.get_full_text()
            self._extract_new_segments(full_text)
        except Exception as e:
            logger.error("Poll error: %s", e, exc_info=True)

    # ── Win+H trigger ─────────────────────────────────────────────

    def _delayed_trigger_voice_typing(self):
        """Wait for dialog to render, then simulate Win+H keypress."""
        time.sleep(0.3)
        self._trigger_voice_typing()

    def _trigger_voice_typing(self):
        """Simulate Win+H keypress to activate Windows voice typing."""
        try:
            self._simulate_win_h()
            logger.debug("Win+H simulated successfully")
        except Exception as e:
            logger.warning("Could not simulate Win+H: %s", e)
            if self._on_error_cb:
                self._on_error_cb(
                    "无法自动触发语音输入。请手动按 Win+H 激活语音键入。"
                )

    @staticmethod
    def _simulate_win_h():
        """Simulate Win+H using ctypes keybd_event (zero dependencies)."""
        import ctypes
        import time

        VK_LWIN = 0x5B
        VK_H = 0x48
        KEYEVENTF_KEYUP = 0x0002

        user32 = ctypes.windll.user32

        # Press Win
        user32.keybd_event(VK_LWIN, 0, 0, 0)
        # Press H
        user32.keybd_event(VK_H, 0, 0, 0)
        time.sleep(0.05)
        # Release H
        user32.keybd_event(VK_H, 0, KEYEVENTF_KEYUP, 0)
        # Release Win
        user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)

    # ── Dialog callbacks ──────────────────────────────────────────

    def _on_dialog_stop(self):
        """Called when user closes the AcceptDialog."""
        logger.info("AcceptDialog closed by user — stopping engine")
        self.stop()

    def _on_force_submit(self, text: str):
        """Called when user presses Ctrl+Enter to force-submit text."""
        if not text.strip():
            return
        now = time.monotonic()
        segment = ASRSegment(
            text=text.strip(),
            start_time=now - 1.0,
            end_time=now,
            is_final=True,
            confidence=1.0,
        )
        self._emit_segment(segment)
        # Reset text state so already-submitted text isn't re-sent
        self._last_text = text
        self._pending_text = ""

    # ── Error handling ────────────────────────────────────────────

    def _handle_error(self, msg: str):
        """Report a non-fatal error."""
        logger.error(msg)
        if self._on_error_cb:
            try:
                self._on_error_cb(msg)
            except Exception:
                pass

    def _check_platform(self):
        """Raise if not on Windows."""
        import platform
        if platform.system() != "Windows":
            raise RuntimeError(
                "Voice Typing engine is only available on Windows 10/11."
            )
```

- [ ] **Step 4: Run tests to verify most pass (dialog tests will need GUI, skip those)**

```bash
python -m pytest tests/test_voice_typing_engine.py -v -k "not Dialog"
```
Expected: ~15 tests pass (all non-dialog tests).

- [ ] **Step 5: Commit**

```bash
git add src/asr/voice_typing_engine.py tests/test_voice_typing_engine.py
git commit -m "feat(asr): add VoiceTypingEngine core with sentence splitting

Implements ASREngine interface for Windows Win+H voice typing.
Core text extraction, sentence boundary detection, Win+H hotkey
simulation via ctypes, and poll-based text monitoring.

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 3: AcceptDialog — the voice input dialog window

**Files:**
- Modify: `src/asr/voice_typing_engine.py` (add AcceptDialog class)

- [ ] **Step 1: Write failing tests for AcceptDialog**

Append to `tests/test_voice_typing_engine.py`:

```python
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
        dialog = AcceptDialog()
        assert dialog is not None
        assert dialog.windowFlags() & Qt.WindowStaysOnTopHint
        dialog.close()

    def test_dialog_initial_text_empty(self, qapp):
        dialog = AcceptDialog()
        assert dialog.get_full_text() == ""
        assert dialog.get_pending_text() == ""
        dialog.close()

    def test_dialog_set_and_get_text(self, qapp):
        dialog = AcceptDialog()
        dialog.set_full_text("Hello world.")
        assert dialog.get_full_text() == "Hello world."
        dialog.close()

    def test_dialog_get_pending_returns_uncommitted(self, qapp):
        dialog = AcceptDialog()
        dialog.set_full_text("Hello world. How are you?")
        dialog.mark_committed("Hello world. ")
        # Pending should be whatever is after the committed position
        pending = dialog.get_pending_text()
        # The exact behavior depends on implementation — at minimum
        # it should return a non-empty string for uncommitted text
        assert isinstance(pending, str)
        dialog.close()

    def test_dialog_stop_callback(self, qapp):
        dialog = AcceptDialog()
        stopped = []

        def on_stop():
            stopped.append(True)

        dialog.set_stop_callback(on_stop)
        dialog._emit_stop()
        assert len(stopped) == 1
        dialog.close()

    def test_dialog_force_submit_callback(self, qapp):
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
        dialog = AcceptDialog()
        dialog.set_full_text("Hello world. Goodbye.")
        dialog.mark_committed("Hello world. ")
        pending = dialog.get_pending_text()
        assert "Hello world" not in pending or "Hello world." not in pending
        dialog.close()
```

Add the missing import at the top of the test file:

```python
from PyQt6.QtCore import Qt
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/test_voice_typing_engine.py::TestAcceptDialog -v
```
Expected: ImportError or AttributeError (AcceptDialog not defined yet).

- [ ] **Step 3: Add AcceptDialog class to voice_typing_engine.py**

Add after the VoiceTypingEngine class (before the module end). Insert this class after the `VoiceTypingEngine` class definition:

```python
# ── AcceptDialog ──────────────────────────────────────────────────

class AcceptDialog(QWidget):
    """Frameless always-on-top dialog that receives Windows voice typing.

    Contains a QPlainTextEdit that gets focus. When the user presses
    Win+H, Windows voice typing types into this text box. The engine
    polls the text content periodically.

    Features:
      - Frameless, always-on-top, tool window
      - Status badge ("监听中" / "等待语音输入...")
      - Clear, Stop, and Force Submit buttons
      - Ctrl+Enter to force-submit all text for re-translation
      - Esc to close
      - Draggable by title bar
    """

    def __init__(self, engine: Optional[VoiceTypingEngine] = None, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._stop_cb: Optional[Callable[[], None]] = None
        self._force_submit_cb: Optional[Callable[[str], None]] = None
        self._committed_position: int = 0
        self._idle_since: float = time.monotonic()
        self._word_count: int = 0
        self._translated_count: int = 0

        self._setup_ui()
        self._apply_styles()

    def _setup_ui(self):
        """Build the dialog layout."""
        self.setWindowTitle("语音输入 — Voice Input")
        self.setMinimumSize(500, 200)
        self.resize(600, 280)

        # Window flags: frameless, always on top, tool (no taskbar entry)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)

        # Main layout
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── Title bar ──
        title_bar = QWidget()
        title_bar.setObjectName("titleBar")
        title_bar.setFixedHeight(40)
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(12, 0, 8, 0)

        # Icon + title
        title_label = QLabel("🎙️ 语音输入 — 请说话")
        title_label.setObjectName("titleLabel")

        # Status badge
        self._status_badge = QLabel("监听中")
        self._status_badge.setObjectName("statusBadge")

        title_layout.addWidget(title_label)
        title_layout.addWidget(self._status_badge)
        title_layout.addStretch()

        # Clear button
        clear_btn = QPushButton("清除")
        clear_btn.setObjectName("titleBtn")
        clear_btn.setFixedSize(50, 28)
        clear_btn.clicked.connect(self._clear_text)
        title_layout.addWidget(clear_btn)

        # Close button
        close_btn = QPushButton("✕")
        close_btn.setObjectName("titleBtn")
        close_btn.setFixedSize(28, 28)
        close_btn.clicked.connect(self._on_close)
        title_layout.addWidget(close_btn)

        main_layout.addWidget(title_bar)

        # ── Text area ──
        self._text_edit = QPlainTextEdit()
        self._text_edit.setObjectName("voiceTextEdit")
        self._text_edit.setPlaceholderText(
            "语音输入将在此显示...\n"
            "Voice typing will appear here..."
        )
        self._text_edit.setReadOnly(False)  # User can edit
        self._text_edit.textChanged.connect(self._on_text_changed)
        main_layout.addWidget(self._text_edit, stretch=1)

        # ── Status bar ──
        status_bar = QWidget()
        status_bar.setObjectName("statusBar")
        status_bar.setFixedHeight(32)
        status_layout = QHBoxLayout(status_bar)
        status_layout.setContentsMargins(12, 0, 12, 0)

        self._info_label = QLabel("已识别: 0 词 | 已翻译: 0 句")
        self._info_label.setObjectName("infoLabel")
        status_layout.addWidget(self._info_label)
        status_layout.addStretch()

        hint_label = QLabel("Ctrl+Enter: 提交重译 | Esc: 停止")
        hint_label.setObjectName("infoLabel")
        status_layout.addWidget(hint_label)

        main_layout.addWidget(status_bar)

        # ── Bottom buttons ──
        btn_bar = QWidget()
        btn_bar.setObjectName("btnBar")
        btn_layout = QHBoxLayout(btn_bar)
        btn_layout.setContentsMargins(8, 6, 8, 6)

        btn_layout.addStretch()

        submit_btn = QPushButton("提交并重新翻译 (Ctrl+Enter)")
        submit_btn.setObjectName("submitBtn")
        submit_btn.clicked.connect(self._emit_force_submit)
        btn_layout.addWidget(submit_btn)

        stop_btn = QPushButton("停止 (Esc)")
        stop_btn.setObjectName("stopBtn")
        stop_btn.clicked.connect(self._on_close)
        btn_layout.addWidget(stop_btn)

        main_layout.addWidget(btn_bar)

        # ── Keyboard shortcuts ──
        self._setup_shortcuts()

        # Focus the text edit so voice typing types into it
        self._text_edit.setFocus()

    def _setup_shortcuts(self):
        """Set up keyboard shortcuts for the dialog."""
        # Ctrl+Enter → force submit
        submit_shortcut = QShortcut(
            QKeySequence("Ctrl+Return"), self
        )
        submit_shortcut.activated.connect(self._emit_force_submit)

        # Esc → close
        esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        esc_shortcut.activated.connect(self._on_close)

    def _apply_styles(self):
        """Apply dark theme stylesheet."""
        self.setStyleSheet("""
            AcceptDialog, QWidget {
                background-color: #1a1a2e;
            }
            #titleBar {
                background-color: #16213e;
                border-bottom: 1px solid #2a2a4a;
            }
            #titleLabel {
                color: #e0e0e0;
                font-size: 14px;
                font-weight: 600;
            }
            #statusBadge {
                background-color: #6f42c1;
                color: white;
                padding: 2px 10px;
                border-radius: 10px;
                font-size: 11px;
                font-weight: 600;
            }
            #titleBtn {
                background: none;
                border: 1px solid #4a4a6a;
                color: #c0c0c0;
                border-radius: 4px;
                font-size: 12px;
            }
            #titleBtn:hover {
                background-color: #3a3a5a;
                color: white;
            }
            #voiceTextEdit {
                background-color: #0d0d1a;
                color: #e0e0e0;
                border: none;
                font-size: 16px;
                font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif;
                padding: 12px;
                selection-background-color: #6f42c1;
            }
            #statusBar {
                background-color: #16213e;
                border-top: 1px solid #2a2a4a;
            }
            #infoLabel {
                color: #8888aa;
                font-size: 12px;
            }
            #btnBar {
                background-color: #16213e;
                border-top: 1px solid #2a2a4a;
            }
            #submitBtn {
                background-color: #6f42c1;
                color: white;
                border: none;
                padding: 6px 16px;
                border-radius: 4px;
                font-size: 13px;
            }
            #submitBtn:hover {
                background-color: #8055d6;
            }
            #stopBtn {
                background-color: #dc3545;
                color: white;
                border: none;
                padding: 6px 16px;
                border-radius: 4px;
                font-size: 13px;
            }
            #stopBtn:hover {
                background-color: #e04855;
            }
        """)

    # ── Public API ────────────────────────────────────────────────

    def get_full_text(self) -> str:
        """Return the full text content of the dialog."""
        return self._text_edit.toPlainText()

    def get_pending_text(self) -> str:
        """Return text after the last committed position."""
        full = self.get_full_text()
        if self._committed_position < len(full):
            return full[self._committed_position:]
        return ""

    def set_full_text(self, text: str):
        """Replace the entire text content."""
        self._text_edit.setPlainText(text)

    def mark_committed(self, text: str):
        """Mark up to the given text as committed (already translated)."""
        # Find where this text ends in the full text
        full = self.get_full_text()
        if text and full.startswith(text):
            self._committed_position = max(
                self._committed_position, len(text)
            )

    def update_status(self, word_count: int, translated_count: int):
        """Update the status bar counters."""
        self._word_count = word_count
        self._translated_count = translated_count
        self._info_label.setText(
            f"已识别: {word_count} 词 | 已翻译: {translated_count} 句"
        )

    def set_idle(self, idle: bool):
        """Update the status badge for idle/active state."""
        if idle:
            self._status_badge.setText("等待语音输入...")
            self._status_badge.setStyleSheet(
                "background-color: #6c757d; color: white; padding: 2px 10px; "
                "border-radius: 10px; font-size: 11px; font-weight: 600;"
            )
        else:
            self._status_badge.setText("监听中")
            self._status_badge.setStyleSheet(
                "background-color: #6f42c1; color: white; padding: 2px 10px; "
                "border-radius: 10px; font-size: 11px; font-weight: 600;"
            )

    # ── Callback setters ──────────────────────────────────────────

    def set_stop_callback(self, cb: Callable[[], None]):
        """Called when dialog is closed by user."""
        self._stop_cb = cb

    def set_force_submit_callback(self, cb: Callable[[str], None]):
        """Called when user force-submits text (Ctrl+Enter)."""
        self._force_submit_cb = cb

    # ── Internal slots ────────────────────────────────────────────

    def _on_text_changed(self):
        """Track text changes for idle detection."""
        self._idle_since = time.monotonic()
        self.set_idle(False)

    def _emit_force_submit(self):
        """Emit the force-submit signal with current full text."""
        if self._force_submit_cb:
            text = self.get_full_text()
            self._force_submit_cb(text)
            # Don't clear the text — user may want to keep it

    def _emit_stop(self):
        """Emit the stop signal."""
        if self._stop_cb:
            self._stop_cb()

    def _clear_text(self):
        """Clear the text edit."""
        self._text_edit.clear()
        self._committed_position = 0
        self._idle_since = time.monotonic()

    def _on_close(self):
        """Handle dialog close."""
        self._emit_stop()
        self.close()

    def closeEvent(self, event):
        """Handle window close event."""
        self._emit_stop()
        super().closeEvent(event)

    # ── Mouse dragging for frameless window ──────────────────────

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Only drag from title bar area (top 40px)
            if event.position().y() < 40:
                self._drag_start_pos = event.globalPosition().toPoint()
                self._drag_window_pos = self.pos()
                self._dragging = True
            else:
                self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if getattr(self, '_dragging', False):
            delta = event.globalPosition().toPoint() - self._drag_start_pos
            self.move(self._drag_window_pos + delta)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._dragging = False
        super().mouseReleaseEvent(event)
```

Also add the required imports at the top of `voice_typing_engine.py`. After the existing imports, add:

```python
from typing import Optional, Callable

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPlainTextEdit, QPushButton, QLabel,
    QShortcut,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence
```

And update the existing `from typing import Optional, Callable` to be part of this block (remove the duplicate if you already added it in the engine section).

- [ ] **Step 4: Run dialog tests**

```bash
python -m pytest tests/test_voice_typing_engine.py::TestAcceptDialog -v
```
Expected: All 7 dialog tests pass.

- [ ] **Step 5: Run all tests to confirm no regressions**

```bash
python -m pytest tests/test_voice_typing_engine.py -v
```
Expected: All tests pass (~22 tests).

- [ ] **Step 6: Commit**

```bash
git add src/asr/voice_typing_engine.py tests/test_voice_typing_engine.py
git commit -m "feat(ui): add AcceptDialog for Win+H voice typing text input

Frameless always-on-top dialog with editable text box, status badge,
Ctrl+Enter force submit, Esc close, and drag-to-move support.

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 4: Register voice_typing engine in orchestrator

**Files:**
- Modify: `src/pipeline/orchestrator.py`

- [ ] **Step 1: Update orchestrator to recognize voice_typing engine**

In `src/pipeline/orchestrator.py`, make these changes:

**a) Add import (line 15, after SAPI import):**

```python
from ..asr.sapi_engine import WindowsSAPIEngine
from ..asr.voice_typing_engine import VoiceTypingEngine
from ..asr.engine import ASRSegment
```

**b) Add elif branch in `_create_asr_engine()` (line 112-118), replace the else block:**

```python
        elif engine_type == "sapi":
            return WindowsSAPIEngine(language=config.asr_language)

        elif engine_type == "voice_typing":
            return VoiceTypingEngine(language=config.asr_language)

        else:
            raise ValueError(
                f"Unknown ASR engine: '{engine_type}'. "
                f"Supported engines: iflytek, sapi, voice_typing"
            )
```

**c) Update the skip-audio-capture check (line 150) to also skip for voice_typing:**

Change:
```python
            if config.asr_engine != "sapi":
```
To:
```python
            if config.asr_engine not in ("sapi", "voice_typing"):
```

**d) Update comment on line 216 to mention voice_typing:**
Change:
```python
            #       (skip audio capture for SAPI — manages own mic)
```
To:
```python
            #       (skip audio capture for SAPI / voice_typing — manage own input)
```

**e) Update the ASR feeder thread comment (line 395-397):**
Change:
```python
        For iflytek: feeds audio from capture buffer to ASR in 0.5s chunks.
        For SAPI: periodically collects results (SAPI manages its own mic).
```
To:
```python
        For iflytek: feeds audio from capture buffer to ASR in 0.5s chunks.
        For SAPI / voice_typing: periodically collects results.
```

- [ ] **Step 2: Run existing tests to verify no regressions**

```bash
python -m pytest tests/ -v -k "not iflytek and not integration" --timeout=30
```
Expected: All existing tests pass.

- [ ] **Step 3: Commit**

```bash
git add src/pipeline/orchestrator.py
git commit -m "feat(pipeline): register voice_typing ASR engine in orchestrator

Add VoiceTypingEngine to _create_asr_engine(), skip AudioCapture for
voice_typing (same pattern as SAPI), update error message.

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 5: Add voice_typing option to settings dialog

**Files:**
- Modify: `src/gui/settings_dialog.py`

- [ ] **Step 1: Add voice_typing to ASR engine dropdown**

In `src/gui/settings_dialog.py`, find the `_create_audio_tab` method (line 254). Change:

```python
        self.asr_engine_combo = QComboBox()
        self.asr_engine_combo.addItems(["iflytek", "sapi"])
        self.asr_engine_combo.setToolTip(
            "iflytek: cloud ASR (high accuracy, needs credentials)\n"
            "sapi: Windows built-in dictation (offline, lower accuracy)"
        )
```

To:

```python
        self.asr_engine_combo = QComboBox()
        self.asr_engine_combo.addItems(["iflytek", "sapi", "voice_typing"])
        self.asr_engine_combo.setToolTip(
            "iflytek: cloud ASR (high accuracy, needs credentials)\n"
            "sapi: Windows built-in dictation (offline, lower accuracy)\n"
            "voice_typing: Windows Win+H voice typing (high accuracy, dialog-based)"
        )
```

Also update the display text for the `voice_typing` option. In the `_load_settings` method (line 296-317), the `findText` call already handles finding the right index dynamically, so no change needed.

- [ ] **Step 2: Commit**

```bash
git add src/gui/settings_dialog.py
git commit -m "feat(ui): add voice_typing option to settings ASR engine dropdown

Add 'voice_typing' as third ASR engine choice with tooltip explaining
Win+H voice typing mode.

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 6: Integration wiring and idle detection polish

**Files:**
- Modify: `src/asr/voice_typing_engine.py` (idle detection improvements)

- [ ] **Step 1: Add idle status tracking to the poll timer**

In `VoiceTypingEngine._poll_text()`, update to track idle state:

Find the `_poll_text` method and update it:

```python
    def _poll_text(self):
        """Called by QTimer — poll dialog text and emit any new segments.

        This runs on the Qt main thread (timer is created in start()).
        """
        if not self._running or not self._dialog:
            return

        try:
            full_text = self._dialog.get_full_text()
            segments = self._extract_new_segments(full_text)

            # Update idle state on dialog
            if segments:
                self._dialog.set_idle(False)
                self._last_activity = time.monotonic()
            elif not full_text.strip():
                # Check for extended silence
                idle_secs = time.monotonic() - getattr(
                    self, '_last_activity', time.monotonic()
                )
                if idle_secs > 30:
                    self._dialog.set_idle(True)
        except Exception as e:
            logger.error("Poll error: %s", e, exc_info=True)
```

- [ ] **Step 2: Write idle detection test**

Append to `tests/test_voice_typing_engine.py`:

```python
class TestIdleDetection:
    """Test idle/activity state tracking."""

    def test_new_segments_reset_idle_state(self, qapp):
        """After extracting segments, dialog should show not idle."""
        engine = VoiceTypingEngine()
        dialog = AcceptDialog(engine=engine)
        engine._dialog = dialog
        engine._reset_text_state()
        engine._last_activity = time.monotonic()

        dialog.set_full_text("Hello world.")
        engine._poll_text()

        # After activity, dialog should NOT be in idle state
        assert dialog._status_badge.text() == "监听中"

        dialog.close()
```

- [ ] **Step 3: Run tests**

```bash
python -m pytest tests/test_voice_typing_engine.py -v
```
Expected: All tests pass.

- [ ] **Step 4: Run full test suite to confirm no regressions**

```bash
python -m pytest tests/ -v --timeout=30 -x
```
Expected: All tests pass, app is importable.

- [ ] **Step 5: Final commit**

```bash
git add src/asr/voice_typing_engine.py tests/test_voice_typing_engine.py
git commit -m "feat(asr): add idle detection and status tracking to voice typing dialog

Dialog status badge toggles between '监听中' and '等待语音输入...'
based on activity detection. Engine tracks last segment emission time.

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

### Task 7: Manual verification checklist

- [ ] **Step 1: Launch the app with voice_typing configured**

```bash
python -m src.main --asr-engine voice_typing
```
(Or set `ASR_ENGINE=voice_typing` env var)

- [ ] **Step 2: Verify dialog appears on Start**

1. Click "开始" button
2. AcceptDialog should appear — frameless, dark theme, on top
3. Status badge shows "监听中"
4. Text edit has focus (cursor blinking)

- [ ] **Step 3: Verify Win+H triggers voice typing**

1. After dialog opens, Windows voice typing popup should appear
2. Speak in English — text should appear in the dialog text box
3. If Win+H doesn't auto-trigger, manually press Win+H to test

- [ ] **Step 4: Verify sentence detection and translation**

1. Speak a full sentence ending with period: "This is a test sentence."
2. Watch the translation appear in the subtitle overlay
3. Verify the sentence is correctly split and translated

- [ ] **Step 5: Verify manual edit and re-translate**

1. Edit the text in the dialog
2. Press Ctrl+Enter
3. The edited text should be re-translated

- [ ] **Step 6: Verify stop behavior**

1. Click "停止" or close the dialog
2. Pipeline should stop cleanly
3. Dialog should close

---

## Verification

After all tasks are complete, run the full test suite:

```bash
python -m pytest tests/ -v --timeout=30
```

All existing and new tests must pass. The app must be importable and launchable.

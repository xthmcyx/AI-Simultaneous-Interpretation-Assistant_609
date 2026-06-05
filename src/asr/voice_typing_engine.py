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
import re
import threading
import time
from collections import deque
from typing import Optional, Callable

import numpy as np

from .engine import ASREngine, ASRSegment

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPlainTextEdit, QPushButton, QLabel,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QShortcut, QKeySequence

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
        self._last_activity: float = 0.0
        self._text_lock = threading.Lock()

        # Segment queue — filled by _poll_text (Qt main thread), drained by collect_results (any thread)
        self._segment_queue: deque[ASRSegment] = deque()
        self._queue_lock = threading.Lock()

        # Poll timer
        self._poll_timer = None

        # Configurable thresholds
        from ..config import config
        self._poll_interval_ms = config.get("asr.voice_typing.poll_interval_ms", 300)
        self._pause_timeout_ms = config.get("asr.voice_typing.pause_timeout_ms", 1500)
        self._max_text_length = config.get("asr.voice_typing.max_text_length", 5000)

    # ── Lifecycle ──────────────────────────────────────────────────

    def start(self):
        """Open AcceptDialog, trigger Win+H, begin polling text.

        Qt widgets and timers MUST live on the main (GUI) thread.
        start() may be called from any thread (e.g. PipelineWorker QThread),
        so GUI operations are dispatched to the main thread.
        """
        if self._running:
            return

        self._check_platform()

        logger.info("Starting Voice Typing engine (language=%s)", self._language)
        self._running = True
        self._reset_text_state()

        # threading.Event synchronises GUI setup before we return so the
        # Win+H trigger thread below doesn't race against dialog creation.
        self._gui_ready = threading.Event()

        from PyQt6.QtCore import QTimer
        QTimer.singleShot(0, self._setup_gui)
        # ^ singleShot with interval=0 queues the callable on the main
        #   thread's event loop regardless of which thread we're on.

        if not self._gui_ready.wait(timeout=5.0):
            logger.error("Timed out waiting for GUI setup on main thread")
            self._running = False
            raise RuntimeError(
                "Voice Typing GUI setup timed out — is the Qt event loop running?"
            )

        # Trigger Win+H via simulated keypress after a brief delay
        # (give the dialog time to render and grab focus)
        threading.Thread(
            target=self._delayed_trigger_voice_typing,
            daemon=True,
            name="voice-typing-trigger",
        ).start()

        logger.info("Voice Typing engine started")

    def _setup_gui(self):
        """Create dialog and poll timer — MUST run on the Qt main thread."""
        try:
            self._dialog = AcceptDialog(self)
            self._dialog.set_stop_callback(self._on_dialog_stop)
            self._dialog.set_force_submit_callback(self._on_force_submit)
            self._dialog.show()

            from PyQt6.QtCore import QTimer
            self._poll_timer = QTimer()
            self._poll_timer.timeout.connect(self._poll_text)
            self._poll_timer.start(self._poll_interval_ms)
        finally:
            self._gui_ready.set()

    def stop(self):
        """Close dialog, stop polling, clean up.

        Qt widget operations (close, timer stop) are dispatched to the
        main thread when we're not already on it.
        """
        if not self._running:
            return

        logger.info("Stopping Voice Typing engine...")
        self._running = False

        from PyQt6.QtCore import QTimer

        def _teardown_gui():
            """Run on the Qt main thread — stop timer and close dialog."""
            if self._poll_timer:
                self._poll_timer.stop()
                self._poll_timer = None
            if self._dialog:
                self._dialog.close()
                self._dialog = None

        QTimer.singleShot(0, _teardown_gui)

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

        Thread-safe — drains the segment queue populated by _poll_text
        (Qt main thread) without accessing dialog widgets directly.
        """
        with self._queue_lock:
            if not self._segment_queue:
                return []
            result = list(self._segment_queue)
            self._segment_queue.clear()
            return result

    # ── Text extraction (sentence splitting) ──────────────────────

    def _reset_text_state(self):
        """Reset internal text tracking state."""
        with self._text_lock:
            self._last_text = ""
            self._pending_text = ""
            self._last_append_time = 0.0
            self._last_activity = time.monotonic()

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
            if full_text.startswith(self._last_text):
                new_text = full_text[len(self._last_text):]
            else:
                # User edited text — full reset: emit any pending, then
                # start fresh tracking from the new full text
                segments = self._split_pending_locked()
                self._pending_text = ""
                self._last_text = full_text
                # Emit partial with the new full text so the downstream
                # sees the reset state
                self._emit_partial(full_text)
                return segments

            self._last_text = full_text

            if not new_text.strip():
                return []

            # Append to pending
            self._pending_text += new_text

            # Trim to max length
            if len(self._pending_text) > self._max_text_length:
                self._pending_text = self._pending_text[-self._max_text_length:]

            # Emit accumulated pending text as partial for live feedback
            if self._pending_text.strip():
                self._emit_partial(self._pending_text)

            # Split on sentence boundaries
            return self._split_pending_locked()

    def _split_pending_locked(self) -> list[ASRSegment]:
        """Split _pending_text into complete sentences.

        Caller must hold _text_lock.

        Returns completed sentences as ASRSegments, keeping any
        incomplete trailing text in _pending_text.
        """
        # Pattern: text ending with sentence-ending punctuation + optional whitespace
        sentence_pattern = re.compile(
            r'([^.!?\n]+[.!?]+)\s*'
        )

        segments = []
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

        remaining = self._pending_text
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
        Tracks idle state: updates dialog badge to '等待语音输入...'
        after 30 seconds of inactivity.
        """
        if not self._running or not self._dialog:
            return

        try:
            full_text = self._dialog.get_full_text()
            segments = self._extract_new_segments(full_text)

            if segments:
                if self._segment_queue is not None:
                    with self._queue_lock:
                        self._segment_queue.extend(segments)
                self._dialog.mark_committed(full_text)
                self._dialog.set_idle(False)
                self._last_activity = time.monotonic()
            elif not full_text.strip():
                # Check for extended silence
                idle_secs = time.monotonic() - self._last_activity
                if idle_secs > 30:
                    self._dialog.set_idle(True)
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
            if self._on_error:
                self._on_error(
                    "无法自动触发语音输入。请手动按 Win+H 激活语音键入。"
                )

    @staticmethod
    def _simulate_win_h():
        """Simulate Win+H using ctypes keybd_event (zero dependencies)."""
        import ctypes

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
        with self._text_lock:
            self._last_text = text
            self._pending_text = ""

    # ── Error handling ────────────────────────────────────────────

    def _handle_error(self, msg: str):
        """Report a non-fatal error."""
        logger.error(msg)
        if self._on_error:
            try:
                self._on_error(msg)
            except Exception:
                pass

    def _check_platform(self):
        """Raise if not on Windows."""
        import platform
        if platform.system() != "Windows":
            raise RuntimeError(
                "Voice Typing engine is only available on Windows 10/11."
            )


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

    def __init__(self, engine=None, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._stop_cb = None
        self._force_submit_cb = None
        self._committed_position = 0
        self._idle_since = time.monotonic()
        self._word_count = 0
        self._translated_count = 0
        self._status_badge_text = "监听中"
        self._info_label_text = "已识别: 0 词 | 已翻译: 0 句"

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
        title_label = QLabel("\U0001F399️ 语音输入 — 请说话")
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
        submit_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        submit_shortcut.activated.connect(self._emit_force_submit)

        # Esc → close
        esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        esc_shortcut.activated.connect(self._on_close)

    def _apply_styles(self):
        """Apply dark theme stylesheet."""
        self.setStyleSheet("""
            QWidget {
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
        full = self.get_full_text()
        if text and full.startswith(text):
            self._committed_position = max(
                self._committed_position, len(text)
            )

    def update_status(self, word_count: int, translated_count: int):
        """Update the status bar counters."""
        self._word_count = word_count
        self._translated_count = translated_count
        self._info_label_text = (
            f"已识别: {word_count} 词 | 已翻译: {translated_count} 句"
        )
        self._info_label.setText(self._info_label_text)

    def set_idle(self, idle: bool):
        """Update the status badge for idle/active state."""
        if idle:
            self._status_badge_text = "等待语音输入..."
            self._status_badge.setText("等待语音输入...")
            self._status_badge.setStyleSheet(
                "background-color: #6c757d; color: white; padding: 2px 10px; "
                "border-radius: 10px; font-size: 11px; font-weight: 600;"
            )
        else:
            self._status_badge_text = "监听中"
            self._status_badge.setText("监听中")
            self._status_badge.setStyleSheet(
                "background-color: #6f42c1; color: white; padding: 2px 10px; "
                "border-radius: 10px; font-size: 11px; font-weight: 600;"
            )

    # ── Callback setters ──────────────────────────────────────────

    def set_stop_callback(self, cb):
        """Called when dialog is closed by user."""
        self._stop_cb = cb

    def set_force_submit_callback(self, cb):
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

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
        """Called by QTimer — poll dialog text and enqueue new segments.

        This runs on the Qt main thread (timer is created in start()),
        so it is safe to access dialog widgets here.
        """
        if not self._running or not self._dialog:
            return

        try:
            full_text = self._dialog.get_full_text()
            segments = self._extract_new_segments(full_text)
            if segments:
                with self._queue_lock:
                    self._segment_queue.extend(segments)
                self._dialog.mark_committed(full_text)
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


# ── AcceptDialog (stub) ───────────────────────────────────────────
# Placeholder so the engine code can reference AcceptDialog.
# The real implementation will replace this in Task 3.


from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPlainTextEdit, QPushButton, QLabel,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QShortcut, QKeySequence


class AcceptDialog(QWidget):
    """Stub AcceptDialog — full implementation in Task 3.

    Provides enough API surface for the engine tests to pass.
    """

    def __init__(self, engine: Optional[VoiceTypingEngine] = None, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._stop_cb: Optional[Callable[[], None]] = None
        self._force_submit_cb: Optional[Callable[[str], None]] = None
        self._committed_position: int = 0
        self._full_text: str = ""

        self._status_badge_text = "监听中"
        self._info_label_text = "已识别: 0 词 | 已翻译: 0 句"

    def get_full_text(self) -> str:
        """Return the full text content."""
        return self._full_text

    def get_pending_text(self) -> str:
        """Return text after the last committed position."""
        if self._committed_position < len(self._full_text):
            return self._full_text[self._committed_position:]
        return ""

    def set_full_text(self, text: str):
        """Replace the entire text content."""
        self._full_text = text

    def mark_committed(self, text: str):
        """Mark up to the given text as committed."""
        full = self.get_full_text()
        if text and full.startswith(text):
            self._committed_position = max(
                self._committed_position, len(text)
            )

    def update_status(self, word_count: int, translated_count: int):
        """Update the status bar counters."""
        self._info_label_text = (
            f"已识别: {word_count} 词 | 已翻译: {translated_count} 句"
        )

    def set_idle(self, idle: bool):
        """Update the status badge for idle/active state."""
        self._status_badge_text = (
            "等待语音输入..." if idle else "监听中"
        )

    def set_stop_callback(self, cb: Callable[[], None]):
        self._stop_cb = cb

    def set_force_submit_callback(self, cb: Callable[[str], None]):
        self._force_submit_cb = cb

    def _emit_force_submit(self):
        """Emit the force-submit signal with current full text."""
        if self._force_submit_cb:
            self._force_submit_cb(self.get_full_text())

    def _emit_stop(self):
        """Emit the stop signal."""
        if self._stop_cb:
            self._stop_cb()

    def _clear_text(self):
        """Clear the text."""
        self._full_text = ""
        self._committed_position = 0

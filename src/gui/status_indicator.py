"""Status indicator widget."""

from PyQt6.QtWidgets import QWidget, QHBoxLayout, QLabel
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPainter, QColor, QBrush


class StatusDot(QWidget):
    """A small colored dot indicating system status."""

    def __init__(self, color: str = "#2ed573", size: int = 10, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._size = size
        self.setFixedSize(size + 4, size + 4)

    def set_color(self, color: str):
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QBrush(self._color))
        painter.setPen(Qt.PenStyle.NoPen)

        center = self.rect().center()
        radius = self._size // 2
        painter.drawEllipse(center, radius, radius)


class StatusIndicator(QWidget):
    """Composite status indicator with label and animated dot.

    Shows the health of each pipeline subsystem:
    - Audio capture
    - ASR (speech recognition)
    - Translation
    - TTS (voice output)
    - Correction
    """

    STATUS_COLORS = {
        "ok": "#2ed573",       # Green
        "warning": "#ffa502",  # Orange
        "error": "#ff4757",    # Red
        "idle": "#666666",     # Gray
        "processing": "#1e90ff",  # Blue
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dots: dict[str, StatusDot] = {}
        self._labels: dict[str, QLabel] = {}
        self._setup_ui()
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._update_blink)
        self._blink_state = False
        self._blinking_dots: set[str] = set()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        subsystems = [
            ("audio", "🎤 音频"),
            ("asr", "🔊 识别"),
            ("translation", "🔄 翻译"),
            ("tts", "🔊 语音"),
            ("correction", "✏️ 修正"),
        ]

        for key, label_text in subsystems:
            dot = StatusDot(color=self.STATUS_COLORS["idle"])
            label = QLabel(label_text)
            label.setStyleSheet("font-size: 11px;")

            self._dots[key] = dot
            self._labels[key] = label

            layout.addWidget(dot)
            layout.addWidget(label)
            layout.addSpacing(10)

        layout.addStretch()

    def set_status(self, subsystem: str, status: str):
        """Set the status of a subsystem.

        Args:
            subsystem: One of 'audio', 'asr', 'translation', 'tts', 'correction'.
            status: One of 'ok', 'warning', 'error', 'idle', 'processing'.
        """
        if subsystem not in self._dots:
            return

        color = self.STATUS_COLORS.get(status, self.STATUS_COLORS["idle"])
        self._dots[subsystem].set_color(color)

        if status == "processing":
            self._blinking_dots.add(subsystem)
            if not self._blink_timer.isActive():
                self._blink_timer.start(500)
        else:
            self._blinking_dots.discard(subsystem)
            if not self._blinking_dots:
                self._blink_timer.stop()

    def set_all_ok(self):
        """Set all subsystems to OK status."""
        for subsystem in self._dots:
            self.set_status(subsystem, "ok")

    def set_all_idle(self):
        """Set all subsystems to idle."""
        for subsystem in self._dots:
            self.set_status(subsystem, "idle")

    def _update_blink(self):
        self._blink_state = not self._blink_state
        for key in self._blinking_dots:
            if key in self._dots:
                if self._blink_state:
                    self._dots[key].set_color(self.STATUS_COLORS["processing"])
                else:
                    self._dots[key].set_color("#444444")

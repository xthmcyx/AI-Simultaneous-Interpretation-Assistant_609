"""Transparent subtitle overlay window.

A borderless, semi-transparent, always-on-top window that displays
current English text and Chinese translation as a subtitle overlay.
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QHBoxLayout, QPushButton, QFrame,
)
from PyQt6.QtCore import Qt, QPoint, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QMouseEvent, QColor, QPalette

from .styles import get_theme


class SubtitleOverlay(QWidget):
    """Borderless always-on-top subtitle overlay window.

    Shows:
    - Original English text (smaller, above)
    - Chinese translation (larger, below)
    - Correction flash animation
    """

    closed = pyqtSignal()

    def __init__(
        self,
        is_dark: bool = True,
        opacity: float = 0.85,
        font_size: int = 18,
        position: str = "bottom",
    ):
        super().__init__()

        self._is_dark = is_dark
        self._opacity = opacity
        self._font_size = font_size
        self._position = position
        self._dragging = False
        self._drag_pos = QPoint()

        self._setup_window()
        self._setup_ui()
        self._setup_position()

        # Fade-in animation timer
        self._fade_timer = QTimer(self)
        self._fade_timer.timeout.connect(self._fade_step)
        self._fade_alpha = 0.0
        self._fade_step_size = 0.1

    def _setup_window(self):
        """Configure window flags for overlay behavior."""
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    def _setup_ui(self):
        t = get_theme(self._is_dark)

        # Main container
        self._container = QFrame(self)
        self._container.setStyleSheet(f"""
            QFrame {{
                background-color: {t['bg_overlay']};
                border-radius: 12px;
                padding: 10px;
            }}
        """)

        layout = QVBoxLayout(self._container)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(4)

        # English subtitle (original)
        self.en_label = QLabel("")
        self.en_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.en_label.setWordWrap(True)
        self.en_label.setStyleSheet(f"""
            QLabel {{
                color: {t['text_secondary']};
                font-size: {self._font_size - 4}px;
                font-style: italic;
                background: transparent;
            }}
        """)

        # Chinese subtitle (translation)
        self.zh_label = QLabel("等待音频输入...")
        self.zh_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zh_label.setWordWrap(True)
        self.zh_label.setStyleSheet(f"""
            QLabel {{
                color: {t['text_primary']};
                font-size: {self._font_size}px;
                font-weight: bold;
                background: transparent;
            }}
        """)

        layout.addWidget(self.en_label)
        layout.addWidget(self.zh_label)

        # Close button (small, subtle)
        close_layout = QHBoxLayout()
        close_layout.addStretch()

        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: transparent;
                color: {t['text_secondary']};
                border: none;
                font-size: 14px;
                padding: 0px;
            }}
            QPushButton:hover {{
                color: {t['error']};
            }}
        """)
        self.close_btn.clicked.connect(self.hide)
        close_layout.addWidget(self.close_btn)

        layout.addLayout(close_layout)

        # Main layout (for the window itself)
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self._container)

    def _setup_position(self):
        """Position the overlay based on configuration."""
        screen = self.screen().geometry()

        width = min(900, screen.width() - 100)
        height = 150

        if self._position == "bottom":
            x = (screen.width() - width) // 2
            y = screen.height() - height - 40
        elif self._position == "top":
            x = (screen.width() - width) // 2
            y = 40
        else:
            # Center
            x = (screen.width() - width) // 2
            y = screen.height() // 3

        self.setGeometry(x, y, width, height)

    def set_texts(self, en_text: str, zh_text: str):
        """Update the subtitle display.

        Args:
            en_text: Original English text.
            zh_text: Chinese translation.
        """
        self.en_label.setText(en_text)
        self.zh_label.setText(zh_text)

        # Trigger subtle animation
        self._start_fade_in()

    def set_partial_en(self, text: str):
        """Show partial/uncommitted English text."""
        if text:
            self.en_label.setText(text + " …")

    def set_partial_zh(self, text: str):
        """Show partial/uncommitted Chinese text."""
        if text:
            self.zh_label.setText(text)

    def flash_correction(self):
        """Flash the overlay to indicate a correction."""
        t = get_theme(self._is_dark)
        original = self._container.styleSheet()

        self._container.setStyleSheet(f"""
            QFrame {{
                background-color: {t['highlight']};
                border: 2px solid {t['accent']};
                border-radius: 12px;
                padding: 10px;
            }}
        """)

        # Reset after 2 seconds
        QTimer.singleShot(2000, lambda: self._container.setStyleSheet(original))

    def _start_fade_in(self):
        """Start a subtle fade-in animation."""
        self._fade_alpha = 0.0
        self._fade_timer.start(16)  # ~60fps

    def _fade_step(self):
        """One step of fade-in animation."""
        self._fade_alpha += self._fade_step_size
        if self._fade_alpha >= 1.0:
            self._fade_alpha = 1.0
            self._fade_timer.stop()

        self.setWindowOpacity(
            self._opacity * min(1.0, self._fade_alpha)
        )

    # ── Dragging support ─────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._dragging:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._dragging = False
        event.accept()

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)

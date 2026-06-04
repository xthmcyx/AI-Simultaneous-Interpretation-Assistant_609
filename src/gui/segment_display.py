"""Scrollable segment display widget.

Shows recent segments with original English, Chinese translation,
and correction highlights.
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QScrollArea, QLabel, QFrame, QHBoxLayout,
    QSizePolicy,
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QFont, QColor, QPalette

from ..correction.segment_store import Segment
from ..correction.merger import CorrectionMerger
from .styles import get_theme


class SegmentCard(QFrame):
    """A single segment card showing EN original and ZH translation."""

    clicked = pyqtSignal(int)  # segment_id

    def __init__(self, segment: Segment, is_dark: bool = True, parent=None):
        super().__init__(parent)
        self.segment = segment
        self._is_dark = is_dark
        self._highlighted = False
        self._setup_ui()

    def _setup_ui(self):
        t = get_theme(self._is_dark)

        self.setFrameStyle(QFrame.Shape.StyledPanel)
        self.setStyleSheet(f"""
            SegmentCard {{
                background-color: {t['bg_secondary']};
                border: 1px solid {t['border']};
                border-radius: 8px;
                padding: 8px;
                margin: 4px 0px;
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        # English text (original)
        self.en_label = QLabel(self.segment.en_text)
        self.en_label.setStyleSheet(f"""
            QLabel {{
                color: {t['text_secondary']};
                font-size: 12px;
                font-style: italic;
            }}
        """)
        self.en_label.setWordWrap(True)

        # Chinese text (translation)
        self.zh_label = QLabel(self.segment.zh_text)
        self.zh_label.setStyleSheet(f"""
            QLabel {{
                color: {t['text_primary']};
                font-size: 15px;
                font-weight: bold;
            }}
        """)
        self.zh_label.setWordWrap(True)

        # Time indicator
        self.time_label = QLabel(
            f"{self.segment.beg_ts:.1f}s"
        )
        self.time_label.setStyleSheet(f"""
            QLabel {{
                color: {t['text_secondary']};
                font-size: 10px;
            }}
        """)

        layout.addWidget(self.en_label)
        layout.addWidget(self.zh_label)

        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(self.time_label)
        layout.addLayout(bottom)

    def set_highlighted(self, highlighted: bool):
        """Highlight this card to indicate a correction."""
        t = get_theme(self._is_dark)
        if highlighted:
            self.setStyleSheet(f"""
                SegmentCard {{
                    background-color: {t['highlight']};
                    border: 2px solid {t['accent']};
                    border-radius: 8px;
                    padding: 8px;
                    margin: 4px 0px;
                }}
            """)
        else:
            self.setStyleSheet(f"""
                SegmentCard {{
                    background-color: {t['bg_secondary']};
                    border: 1px solid {t['border']};
                    border-radius: 8px;
                    padding: 8px;
                    margin: 4px 0px;
                }}
            """)
        self._highlighted = highlighted

    def mousePressEvent(self, event):
        self.clicked.emit(self.segment.id)
        super().mousePressEvent(event)


class SegmentDisplay(QScrollArea):
    """Scrollable history of recent interpretation segments."""

    def __init__(self, correction_merger: CorrectionMerger, is_dark: bool = True, parent=None):
        super().__init__(parent)
        self._is_dark = is_dark
        self.correction_merger = correction_merger
        self._segments: list[SegmentCard] = []
        self._max_visible = 20

        self._setup_ui()

        # Periodic highlight refresh
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._refresh_highlights)
        self._refresh_timer.start(1000)

    def _setup_ui(self):
        t = get_theme(self._is_dark)

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(f"""
            QScrollArea {{
                border: none;
                background-color: transparent;
            }}
        """)

        # Container widget
        self._container = QWidget()
        self._container.setStyleSheet(f"background-color: transparent;")
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(8, 8, 8, 8)
        self._layout.setSpacing(4)
        self._layout.addStretch()

        self.setWidget(self._container)

    def add_segment(self, segment: Segment):
        """Add a new segment to the display."""
        card = SegmentCard(segment, self._is_dark)

        # Insert before the stretch
        self._layout.insertWidget(self._layout.count() - 1, card)
        self._segments.append(card)

        # Remove oldest if over limit
        while len(self._segments) > self._max_visible:
            old = self._segments.pop(0)
            self._layout.removeWidget(old)
            old.deleteLater()

        # Auto-scroll to bottom
        self._scroll_to_bottom()

    def update_segment(self, segment_id: int, **kwargs):
        """Update an existing segment's displayed text."""
        for card in self._segments:
            if card.segment.id == segment_id:
                if "zh_text" in kwargs:
                    card.zh_label.setText(kwargs["zh_text"])
                    card.segment.zh_text = kwargs["zh_text"]
                if "en_text" in kwargs:
                    card.en_label.setText(kwargs["en_text"])
                    card.segment.en_text = kwargs["en_text"]
                break

    def _refresh_highlights(self):
        """Refresh correction highlights."""
        for card in self._segments:
            should_hl = self.correction_merger.should_highlight(card.segment.id)
            if card._highlighted != should_hl:
                card.set_highlighted(should_hl)

    def _scroll_to_bottom(self):
        """Scroll to the latest segment."""
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def clear(self):
        """Clear all segments."""
        for card in self._segments:
            self._layout.removeWidget(card)
            card.deleteLater()
        self._segments.clear()

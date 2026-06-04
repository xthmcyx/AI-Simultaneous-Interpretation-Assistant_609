"""Correction merger for integrating corrections into the display stream.

Handles the visual presentation of corrections, including highlighting
and smooth transition from old to corrected text.
"""

import time
import threading
from dataclasses import dataclass, field
from typing import Optional, Callable

logger = __import__("logging").getLogger(__name__)


@dataclass
class CorrectionEvent:
    """A displayed correction event."""

    segment_id: int
    field: str               # "en_text" or "zh_text"
    old_text: str
    new_text: str
    timestamp: float = field(default_factory=time.time)
    acknowledged: bool = False  # User has seen/acknowledged


class CorrectionMerger:
    """Merges corrections into the live display stream.

    Handles:
    - Highlighting corrected segments
    - Brief visual feedback for corrections
    - History of corrections for display
    """

    def __init__(self, max_correction_history: int = 50):
        """
        Args:
            max_correction_history: Maximum correction events to store.
        """
        self._corrections: list[CorrectionEvent] = []
        self._lock = threading.Lock()
        self._max_history = max_correction_history

        # Recently highlighted segment IDs
        self._highlighted: set[int] = set()
        self._highlight_times: dict[int, float] = {}
        self._highlight_duration = 3.0  # seconds

        # Callbacks
        self._on_correction_display: Optional[Callable[[CorrectionEvent], None]] = None
        self._on_highlight: Optional[Callable[[int], None]] = None

    def set_correction_display_callback(
        self, callback: Callable[[CorrectionEvent], None]
    ):
        """Set callback when a correction should be shown."""
        self._on_correction_display = callback

    def set_highlight_callback(self, callback: Callable[[int], None]):
        """Set callback when a segment should be highlighted."""
        self._on_highlight = callback

    def apply_correction(
        self,
        segment_id: int,
        field: str,
        old_text: str,
        new_text: str,
    ):
        """Register a correction for display.

        Args:
            segment_id: ID of the corrected segment.
            field: Corrected field ('en_text' or 'zh_text').
            old_text: Original text.
            new_text: Corrected text.
        """
        event = CorrectionEvent(
            segment_id=segment_id,
            field=field,
            old_text=old_text,
            new_text=new_text,
        )

        with self._lock:
            self._corrections.append(event)

            # Trim history
            if len(self._corrections) > self._max_history:
                self._corrections = self._corrections[-self._max_history:]

            # Mark segment for highlighting
            self._highlighted.add(segment_id)
            self._highlight_times[segment_id] = time.time()

        if self._on_correction_display:
            self._on_correction_display(event)

        if self._on_highlight:
            self._on_highlight(segment_id)

    def should_highlight(self, segment_id: int) -> bool:
        """Check if a segment should be visually highlighted."""
        if segment_id not in self._highlighted:
            return False

        elapsed = time.time() - self._highlight_times.get(segment_id, 0)
        if elapsed > self._highlight_duration:
            self._highlighted.discard(segment_id)
            self._highlight_times.pop(segment_id, None)
            return False

        return True

    def acknowledge(self, segment_id: int):
        """Acknowledge viewing a correction (removes highlight)."""
        with self._lock:
            self._highlighted.discard(segment_id)
            self._highlight_times.pop(segment_id, None)

            for event in self._corrections:
                if event.segment_id == segment_id:
                    event.acknowledged = True

    def get_recent_corrections(self, n: int = 10) -> list[CorrectionEvent]:
        """Get the N most recent corrections."""
        with self._lock:
            return list(self._corrections[-n:])

    def get_segment_corrections(self, segment_id: int) -> list[CorrectionEvent]:
        """Get all corrections for a specific segment."""
        with self._lock:
            return [e for e in self._corrections if e.segment_id == segment_id]

    @property
    def unacknowledged_count(self) -> int:
        """Number of unacknowledged corrections."""
        with self._lock:
            return sum(1 for e in self._corrections if not e.acknowledged)

    @property
    def total_corrections(self) -> int:
        with self._lock:
            return len(self._corrections)

    def clear(self):
        """Clear all correction history."""
        with self._lock:
            self._corrections.clear()
            self._highlighted.clear()
            self._highlight_times.clear()

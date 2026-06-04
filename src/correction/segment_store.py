"""Rolling window segment store for correction context."""

import threading
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Segment:
    """A single segment in the interpretation pipeline."""

    id: int
    beg_ts: float           # Start timestamp (seconds from stream start)
    end_ts: float            # End timestamp
    en_text: str             # Original English ASR text
    zh_text: str             # Chinese translation
    en_is_final: bool = True  # False if ASR may still revise
    zh_is_final: bool = False # True after sentence-final pass
    corrected_fields: set = field(default_factory=set)
    correction_history: list[dict] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.end_ts - self.beg_ts


class SegmentStore:
    """Thread-safe rolling window of recent segments.

    Provides context to the correction engine for reviewing
    earlier ASR and translation decisions.
    """

    def __init__(self, max_segments: int = 10):
        """
        Args:
            max_segments: Maximum segments to retain in memory.
        """
        self.max_segments = max_segments
        self._segments: list[Segment] = []
        self._lock = threading.Lock()
        self._id_counter = 0
        self._new_since_last_check = 0

    def add(self, segment: Segment) -> Segment:
        """Add a new segment to the store.

        Args:
            segment: The segment to add. If id is None, an ID is auto-assigned.

        Returns:
            The stored segment (with assigned ID).
        """
        with self._lock:
            if segment.id <= 0:
                self._id_counter += 1
                segment.id = self._id_counter

            self._segments.append(segment)
            self._new_since_last_check += 1

            # Trim to max size
            if len(self._segments) > self.max_segments:
                self._segments = self._segments[-self.max_segments:]

            return segment

    def update(self, segment_id: int, **kwargs) -> Optional[Segment]:
        """Update an existing segment's fields.

        Args:
            segment_id: ID of the segment to update.
            **kwargs: Fields to update (en_text, zh_text, etc.).

        Returns:
            Updated segment or None if not found.
        """
        with self._lock:
            for seg in self._segments:
                if seg.id == segment_id:
                    for key, value in kwargs.items():
                        if hasattr(seg, key):
                            old_value = getattr(seg, key)
                            setattr(seg, key, value)
                            # Record correction history
                            if old_value != value:
                                seg.correction_history.append({
                                    "field": key,
                                    "old_text": old_value,
                                    "new_text": value,
                                })
                                seg.corrected_fields.add(key)
                    return seg
        return None

    def apply_correction(self, segment_id: int, field: str, new_text: str) -> bool:
        """Apply a correction to a segment.

        Args:
            segment_id: ID of the segment to correct.
            field: Field to correct ('en_text' or 'zh_text').
            new_text: Corrected text.

        Returns:
            True if the correction was applied.
        """
        old = self.get(segment_id)
        if old is None:
            return False

        old_text = getattr(old, field, "")
        if old_text == new_text:
            return False  # No change needed

        return self.update(segment_id, **{field: new_text}) is not None

    def get(self, segment_id: int) -> Optional[Segment]:
        """Get a segment by ID."""
        with self._lock:
            for seg in self._segments:
                if seg.id == segment_id:
                    return seg
        return None

    def get_range(self, start_id: int, end_id: int) -> list[Segment]:
        """Get segments in an ID range."""
        with self._lock:
            return [s for s in self._segments if start_id <= s.id <= end_id]

    def get_recent(self, n: int = 5) -> list[Segment]:
        """Get the N most recent segments."""
        with self._lock:
            return list(self._segments[-n:])

    def get_all(self) -> list[Segment]:
        """Get all current segments."""
        with self._lock:
            return list(self._segments)

    def get_unfinalized(self) -> list[Segment]:
        """Get segments that are not yet finalized."""
        with self._lock:
            return [s for s in self._segments if not s.zh_is_final]

    @property
    def new_since_last_check(self) -> int:
        """Number of new segments since last correction check."""
        return self._new_since_last_check

    def reset_check_counter(self):
        """Reset the new segment counter after a correction pass."""
        self._new_since_last_check = 0

    @property
    def last_id(self) -> int:
        """ID of the most recent segment."""
        with self._lock:
            if self._segments:
                return self._segments[-1].id
            return 0

    def clear(self):
        """Clear all segments."""
        with self._lock:
            self._segments.clear()
            self._new_since_last_check = 0

    def __len__(self):
        return len(self._segments)

    def __getitem__(self, index):
        return self._segments[index]

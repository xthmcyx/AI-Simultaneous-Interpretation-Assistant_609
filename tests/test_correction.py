"""Tests for self-correction module."""

import pytest

from src.correction.segment_store import Segment, SegmentStore
from src.correction.merger import CorrectionMerger


class TestSegmentStore:
    """Tests for rolling segment store."""

    def test_add_segment(self, segment_store):
        seg = Segment(
            id=0,
            beg_ts=0.0,
            end_ts=2.0,
            en_text="Hello world",
            zh_text="你好世界",
        )
        stored = segment_store.add(seg)
        assert stored.id == 1  # Auto-assigned
        assert len(segment_store) == 1

    def test_auto_trim(self, segment_store):
        """Test that old segments are trimmed when max exceeded."""
        segment_store.max_segments = 3
        for i in range(5):
            seg = Segment(
                id=i + 1,
                beg_ts=float(i),
                end_ts=float(i + 1),
                en_text=f"Segment {i}",
                zh_text=f"段 {i}",
            )
            segment_store.add(seg)

        assert len(segment_store) == 3
        assert segment_store[-1].en_text == "Segment 4"

    def test_update_segment(self, segment_store):
        seg = Segment(id=1, beg_ts=0.0, end_ts=1.0, en_text="old", zh_text="旧")
        segment_store.add(seg)

        updated = segment_store.update(1, en_text="new")
        assert updated is not None
        assert updated.en_text == "new"
        assert "en_text" in updated.corrected_fields

    def test_update_nonexistent(self, segment_store):
        result = segment_store.update(999, en_text="does not exist")
        assert result is None

    def test_apply_correction(self, segment_store):
        seg = Segment(id=1, beg_ts=0.0, end_ts=1.0, en_text="bank", zh_text="银行")
        segment_store.add(seg)

        success = segment_store.apply_correction(1, "zh_text", "河岸")
        assert success
        assert segment_store.get(1).zh_text == "河岸"

    def test_new_since_last_check(self, segment_store):
        for i in range(5):
            seg = Segment(id=i + 1, beg_ts=float(i), end_ts=float(i + 1),
                         en_text=f"text {i}", zh_text=f"文本 {i}")
            segment_store.add(seg)

        assert segment_store.new_since_last_check == 5
        segment_store.reset_check_counter()
        assert segment_store.new_since_last_check == 0

    def test_get_recent(self, segment_store):
        for i in range(5):
            seg = Segment(id=i + 1, beg_ts=float(i), end_ts=float(i + 1),
                         en_text=f"text {i}", zh_text=f"文本 {i}")
            segment_store.add(seg)

        recent = segment_store.get_recent(3)
        assert len(recent) == 3
        assert recent[-1].en_text == "text 4"


class TestCorrectionMerger:
    """Tests for CorrectionMerger."""

    def test_apply_correction(self, correction_merger):
        correction_merger.apply_correction(
            segment_id=1,
            field="zh_text",
            old_text="银行",
            new_text="河岸",
        )

        assert correction_merger.total_corrections == 1
        assert correction_merger.unacknowledged_count == 1

    def test_highlight_management(self, correction_merger):
        correction_merger.apply_correction(1, "zh_text", "old", "new")

        assert correction_merger.should_highlight(1) is True
        assert correction_merger.should_highlight(999) is False

    def test_acknowledge(self, correction_merger):
        correction_merger.apply_correction(1, "zh_text", "old", "new")
        correction_merger.acknowledge(1)

        assert correction_merger.unacknowledged_count == 0
        assert correction_merger.should_highlight(1) is False

    def test_segment_corrections(self, correction_merger):
        correction_merger.apply_correction(1, "en_text", "old_en", "new_en")
        correction_merger.apply_correction(1, "zh_text", "old_zh", "new_zh")
        correction_merger.apply_correction(2, "en_text", "other", "fixed")

        seg1_corrections = correction_merger.get_segment_corrections(1)
        assert len(seg1_corrections) == 2

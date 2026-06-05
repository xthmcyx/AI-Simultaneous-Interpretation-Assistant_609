"""Tests for self-correction module."""

import pytest
from unittest.mock import MagicMock

from src.correction.segment_store import Segment, SegmentStore
from src.correction.corrector import ContextCorrector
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


class TestContextCorrector:
    """Tests for ContextCorrector — LLM-based correction engine."""

    # ── helpers ────────────────────────────────────────────────

    def _make_corrector(self, segment_store, **kwargs):
        """Build a ContextCorrector with defaults and apply kwargs."""
        defaults = dict(
            segment_store=segment_store,
            check_interval=3,
            context_window=8,
        )
        defaults.update(kwargs)
        return ContextCorrector(**defaults)

    def _add_segments(self, store, count: int):
        """Add *count* segments to the store with auto-ids."""
        from src.correction.segment_store import Segment
        for i in range(count):
            store.add(Segment(
                id=i + 1, beg_ts=float(i), end_ts=float(i + 1),
                en_text=f"text {i}", zh_text=f"文本 {i}",
            ))

    # ── _format_segments ───────────────────────────────────────

    def test_format_segments(self, sample_segments):
        c = self._make_corrector(MagicMock())
        output = c._format_segments(sample_segments)
        assert "[1] EN: Hello everyone" in output
        assert "[1] ZH: 大家好" in output
        assert "[1] Time: 0.0s-2.0s" in output
        assert "[2] EN: Welcome to the conference" in output
        assert "[3] EN: Today we will discuss AI" in output

    def test_format_segments_with_corrected_fields(self):
        seg = Segment(id=1, beg_ts=0.0, end_ts=2.0, en_text="test", zh_text="测试")
        seg.corrected_fields = {"en_text"}
        c = self._make_corrector(MagicMock())
        output = c._format_segments([seg])
        assert "Already corrected" in output
        assert "en_text" in output

    # ── _parse_corrections ─────────────────────────────────────

    def test_parse_valid_json_array(self):
        c = self._make_corrector(MagicMock())
        result = c._parse_corrections(
            '[{"segment_id": 1, "field": "en_text", "new_text": "hello"}]'
        )
        assert len(result) == 1
        assert result[0]["segment_id"] == 1

    def test_parse_markdown_fenced_json(self):
        c = self._make_corrector(MagicMock())
        result = c._parse_corrections(
            '```json\n[{"segment_id": 2, "field": "zh_text", "new_text": "你好"}]\n```'
        )
        assert len(result) == 1
        assert result[0]["segment_id"] == 2

    def test_parse_plain_fence_json(self):
        c = self._make_corrector(MagicMock())
        result = c._parse_corrections(
            '```\n[{"segment_id": 3, "field": "en_text", "new_text": "fixed"}]\n```'
        )
        assert len(result) == 1
        assert result[0]["segment_id"] == 3

    def test_parse_invalid_json_returns_empty(self):
        c = self._make_corrector(MagicMock())
        assert c._parse_corrections("not valid json") == []

    def test_parse_non_list_json_returns_empty(self):
        c = self._make_corrector(MagicMock())
        assert c._parse_corrections('{"key": "value"}') == []

    def test_parse_empty_string_returns_empty(self):
        c = self._make_corrector(MagicMock())
        assert c._parse_corrections("") == []

    # ── should_check ───────────────────────────────────────────

    def test_should_check_false_when_not_running(self, segment_store):
        c = self._make_corrector(segment_store)
        assert c.should_check() is False

    def test_should_check_false_when_store_empty(self, segment_store):
        c = self._make_corrector(segment_store)
        c._running = True
        assert c.should_check() is False  # < 2 segments

    def test_should_check_false_below_interval(self, segment_store):
        c = self._make_corrector(segment_store, check_interval=5)
        c._running = True
        self._add_segments(segment_store, 3)  # 3 < 5
        assert c.should_check() is False

    def test_should_check_true_when_conditions_met(self, segment_store):
        c = self._make_corrector(segment_store, check_interval=3)
        c._running = True
        self._add_segments(segment_store, 5)  # 5 ≥ 3 and ≥ 2
        assert c.should_check() is True

    # ── _apply_corrections ─────────────────────────────────────

    def test_apply_valid_correction(self, segment_store):
        c = self._make_corrector(segment_store)
        self._add_segments(segment_store, 3)

        # Spy on callbacks
        calls = []
        c.set_correction_callback(lambda sid, f, old, new: calls.append((sid, f, old, new)))

        corrections = [
            {"segment_id": 1, "field": "en_text", "old_text": "text 0", "new_text": "corrected"}
        ]
        c._apply_corrections(corrections)
        assert segment_store.get(1).en_text == "corrected"
        assert len(calls) == 1
        assert calls[0] == (1, "en_text", "text 0", "corrected")

    def test_apply_correction_skips_last_segment(self, segment_store):
        c = self._make_corrector(segment_store)
        self._add_segments(segment_store, 4)  # last_id = 4

        c._apply_corrections([
            {"segment_id": 4, "field": "en_text", "old_text": "text 3", "new_text": "fixed"}
        ])
        # Most recent segment (id == last_id) MUST NOT be corrected
        assert segment_store.get(4).en_text == "text 3"

    def test_apply_skips_missing_segment_id(self, segment_store):
        c = self._make_corrector(segment_store)
        self._add_segments(segment_store, 3)
        c._apply_corrections([
            {"segment_id": None, "field": "en_text", "new_text": "changed"},
        ])
        assert segment_store.get(1).en_text == "text 0"

    def test_apply_skips_empty_field(self, segment_store):
        c = self._make_corrector(segment_store)
        self._add_segments(segment_store, 3)
        c._apply_corrections([
            {"segment_id": 1, "field": "", "new_text": "changed"},
        ])
        assert segment_store.get(1).en_text == "text 0"

    def test_apply_skips_empty_new_text(self, segment_store):
        c = self._make_corrector(segment_store)
        self._add_segments(segment_store, 3)
        c._apply_corrections([
            {"segment_id": 1, "field": "en_text", "new_text": ""},
        ])
        assert segment_store.get(1).en_text == "text 0"

    def test_apply_empty_list(self, segment_store):
        c = self._make_corrector(segment_store)
        self._add_segments(segment_store, 3)
        # Should not raise
        c._apply_corrections([])

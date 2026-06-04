"""Tests for ASR engine components."""

import pytest
import numpy as np

from src.asr.engine import ASRSegment


class TestASRSegment:
    """Test the ASRSegment data class."""

    def test_creation(self):
        seg = ASRSegment(
            text="hello world",
            start_time=0.0,
            end_time=2.0,
        )
        assert seg.text == "hello world"
        assert seg.start_time == 0.0
        assert seg.end_time == 2.0
        assert seg.duration == 2.0
        assert seg.is_final is True

    def test_empty_text(self):
        seg = ASRSegment(text="", start_time=0.0, end_time=1.0)
        assert seg.text == ""


class TestRingBuffer:
    """Test the RingBuffer implementation."""

    def test_write_and_read(self):
        from src.audio.ring_buffer import RingBuffer

        buf = RingBuffer(capacity_seconds=2.0, sample_rate=16000)
        audio = np.ones(8000, dtype=np.float32)  # 0.5 seconds
        buf.write(audio)

        assert buf.available_samples() == 8000
        assert pytest.approx(buf.available_seconds, 0.01) == 0.5

        read = buf.read(8000)
        assert len(read) == 8000
        assert np.all(read == 1.0)

    def test_overwrite_old_data(self):
        from src.audio.ring_buffer import RingBuffer

        buf = RingBuffer(capacity_seconds=1.0, sample_rate=16000)

        # Fill buffer
        audio = np.ones(16000, dtype=np.float32)
        buf.write(audio)

        # Write more, overflowing
        more = np.full(8000, 2.0, dtype=np.float32)
        buf.write(more)

        # Should have read some, discarded some; capacity is 16384 (power of 2)
        # After writing 24000 total to a 16384 buffer, available should be <= 16384
        available = buf.available_samples()
        assert 0 < available <= 16384

    def test_empty_read(self):
        from src.audio.ring_buffer import RingBuffer

        buf = RingBuffer(capacity_seconds=1.0, sample_rate=16000)
        result = buf.read(8000, timeout=0.01)
        assert len(result) == 0

    def test_clear(self):
        from src.audio.ring_buffer import RingBuffer

        buf = RingBuffer(capacity_seconds=1.0, sample_rate=16000)
        buf.write(np.ones(4000, dtype=np.float32))
        buf.clear()
        assert buf.available_samples() == 0


class TestFasterWhisperEngine:
    """Tests for FasterWhisperEngine (offline mode)."""

    def test_initialization(self):
        from src.asr.faster_whisper_engine import FasterWhisperEngine

        engine = FasterWhisperEngine(
            model_size="tiny",
            device="cpu",
            compute_type="int8",
        )
        assert engine.model_size == "tiny"
        assert not engine.is_running

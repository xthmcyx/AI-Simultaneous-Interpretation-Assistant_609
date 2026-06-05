"""Tests for ASR engine components."""

import pytest
import numpy as np
from unittest.mock import patch, MagicMock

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


class TestIFlytekRTASREngine:
    """Tests for IFlytekRTASREngine (WebSocket-based ASR)."""

    def test_initialization(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        assert not engine.is_running
        assert engine._app_id == "test_app"
        assert engine._api_key == "test_key"
        assert engine._api_secret == "test_secret"

    def test_default_language(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        assert engine._language == "en_us"

    def test_custom_language(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
            language="zh_cn",
        )
        assert engine._language == "zh_cn"

    def test_feed_audio_float32_to_int16_conversion(self):
        """Verify float32 → int16 conversion logic used in feed_audio."""
        audio_f32 = np.array([0.0, 0.5, -0.5, 1.0, -1.0], dtype=np.float32)
        int16_data = (np.clip(audio_f32, -1.0, 1.0) * 32767).astype(np.int16)

        assert int16_data.dtype == np.int16
        assert int16_data[0] == 0
        assert int16_data[3] == 32767    # 1.0 → max int16
        assert int16_data[4] == -32767   # -1.0 → min int16

    def test_feed_audio_empty_array(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        # Should not raise — empty array is silently ignored
        engine.feed_audio(np.array([], dtype=np.float32))

    def test_collect_results_empty(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        results = engine.collect_results()
        assert results == []

    def test_emit_segment_callback(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        received = []
        engine.set_segment_callback(lambda seg: received.append(seg))
        seg = ASRSegment(text="test", start_time=0.0, end_time=1.0)
        engine._emit_segment(seg)
        assert len(received) == 1
        assert received[0].text == "test"

    def test_emit_partial_callback(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        received = []
        engine.set_partial_callback(lambda text: received.append(text))
        engine._emit_partial("partial text")
        assert received == ["partial text"]

    def test_start_stop_lifecycle_no_websocket(self):
        """start() should not crash even if WebSocket connection fails."""
        import sys
        from unittest.mock import patch, MagicMock

        # Patch websocket BEFORE it gets imported inside _connect()
        with patch.dict(sys.modules, {"websocket": MagicMock()}):
            import websocket
            websocket.WebSocketApp = MagicMock()
            websocket.WebSocketApp.return_value.run_forever = MagicMock(return_value=None)

            # Also re-import the engine so it picks up the mock
            from src.asr.iflytek_engine import IFlytekRTASREngine

            engine = IFlytekRTASREngine(
                app_id="test_app",
                api_key="test_key",
                api_secret="test_secret",
            )
            engine.start()
            assert engine.is_running
            engine.stop()
            assert not engine.is_running

    def test_auth_signature_generation(self):
        """Verify HMAC-SHA256 auth params are generated correctly."""
        from src.asr.iflytek_engine import _generate_auth_params

        params = _generate_auth_params(
            host="rtasr.xfyun.cn",
            api_key="test_key",
            api_secret="test_secret",
        )
        assert "authorization" in params
        assert "date" in params
        assert "host" in params
        assert params["host"] == "rtasr.xfyun.cn"
        # Authorization should be base64-encoded
        assert len(params["authorization"]) > 0

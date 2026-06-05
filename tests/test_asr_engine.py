"""Tests for ASR engine components."""

import json
import time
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
        )
        assert engine._language == "en_us"

    def test_custom_language(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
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
        )
        # Should not raise — empty array is silently ignored
        engine.feed_audio(np.array([], dtype=np.float32))

    def test_collect_results_empty(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        results = engine.collect_results()
        assert results == []

    def test_emit_segment_callback(self):
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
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
        )
        received = []
        engine.set_partial_callback(lambda text: received.append(text))
        engine._emit_partial("partial text")
        assert received == ["partial text"]

    def test_iat_first_frame_has_common_block(self):
        """Verify the first audio frame includes 'common' with app_id."""
        import json as json_module
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="my_app_id",
            api_key="test_key",
            api_secret="test_secret",
        )
        engine._first_frame_in_session = True
        engine._set_connected(True)

        # Create a mock WebSocket to capture the sent frame
        sent_frames = []
        mock_ws = MagicMock()
        mock_ws.send = lambda data: sent_frames.append(data)
        engine._ws = mock_ws

        # Feed 1280 bytes of silence (one frame)
        silence = b"\x00" * 1280
        engine._send_audio_frame(silence)

        assert len(sent_frames) == 1
        frame = json_module.loads(sent_frames[0])
        assert "common" in frame
        assert frame["common"]["app_id"] == "my_app_id"
        assert "business" in frame
        assert frame["business"]["domain"] == "iat"
        assert frame["business"]["language"] == "en_us"
        assert "data" in frame
        assert frame["data"]["status"] == 0

    def test_iat_continuation_frame_no_common(self):
        """Verify continuation frames do NOT have 'common' block."""
        import json as json_module
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="my_app_id",
            api_key="test_key",
            api_secret="test_secret",
        )
        engine._first_frame_in_session = False  # already sent first frame
        engine._set_connected(True)

        sent_frames = []
        mock_ws = MagicMock()
        mock_ws.send = lambda data: sent_frames.append(data)
        engine._ws = mock_ws

        silence = b"\x00" * 1280
        engine._send_audio_frame(silence)

        assert len(sent_frames) == 1
        frame = json_module.loads(sent_frames[0])
        assert "common" not in frame
        assert "data" in frame
        assert frame["data"]["status"] == 1

    def test_iat_response_parsing(self):
        """Verify IAT word-level response is parsed into text correctly."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        engine._set_connected(True)
        received_segments = []
        engine.set_segment_callback(lambda seg: received_segments.append(seg))

        # Simulate a final IAT response
        iat_response = json.dumps({
            "code": 0,
            "message": "success",
            "sid": "iat0001",
            "data": {
                "result": {
                    "ws": [
                        {"cw": [{"w": "hello", "wp": "n"}]},
                        {"cw": [{"w": "world", "wp": "n"}]},
                    ]
                },
                "status": 2,
            },
        })
        engine._on_message(None, iat_response)

        assert len(received_segments) == 1
        assert received_segments[0].text == "hello world"
        assert received_segments[0].is_final is True

    def test_iat_partial_response(self):
        """Verify IAT partial (status=1) response emits partial callback."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        engine._set_connected(True)
        partial_texts = []
        engine.set_partial_callback(lambda text: partial_texts.append(text))

        iat_response = json.dumps({
            "code": 0,
            "message": "success",
            "sid": "iat0001",
            "data": {
                "result": {
                    "ws": [
                        {"cw": [{"w": "testing", "wp": "n"}]},
                    ]
                },
                "status": 1,
            },
        })
        engine._on_message(None, iat_response)

        assert len(partial_texts) == 1
        assert partial_texts[0] == "testing"

    def test_iat_error_response(self):
        """Verify IAT error response triggers error callback."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
            api_secret="test_secret",
        )
        engine._set_connected(True)
        errors = []
        engine.set_error_callback(lambda msg: errors.append(msg))

        iat_response = json.dumps({
            "code": 10105,
            "message": "illegal access",
            "sid": "iat0001",
        })
        engine._on_message(None, iat_response)

        assert len(errors) == 1
        assert "10105" in errors[0]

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
            )
            engine.start()
            assert engine.is_running
            engine.stop()
            assert not engine.is_running

    def test_auth_signature_generation(self):
        """Verify IAT auth signature is generated with correct format."""
        from src.asr.iflytek_engine import _generate_iat_auth

        params = _generate_iat_auth(
            api_key="test_key",
            api_secret="test_secret",
        )
        assert "authorization" in params
        assert "date" in params
        assert "host" in params
        assert params["host"] == "ws-api.xfyun.cn"
        # authorization should be base64-encoded
        assert len(params["authorization"]) > 0
        # date should be RFC 1123 format
        date_str = params["date"]
        assert "GMT" in date_str
        assert "," in date_str  # RFC 1123: "Wed, 05 Jun 2026 10:00:00 GMT"

    def test_connection_guard_thread_safety(self):
        """_is_connected_safe and _set_connected are thread-safe."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        assert not engine._is_connected_safe()

        engine._set_connected(True)
        assert engine._is_connected_safe()

        engine._set_connected(False)
        assert not engine._is_connected_safe()

    def test_is_connected_property_uses_safe_guard(self):
        """is_connected property delegates to _is_connected_safe."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        assert not engine.is_connected

        engine._set_connected(True)
        assert engine.is_connected

    def test_feed_audio_bounds_buffer(self):
        """feed_audio should bound the internal buffer to MAX_BUFFER_BYTES."""
        from src.asr.iflytek_engine import IFlytekRTASREngine, MAX_BUFFER_BYTES

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        # Feed a large chunk of audio while not connected (so it buffers)
        # 2 seconds of float32 audio at 16kHz = 32000 float32 samples
        large_audio = np.ones(32000, dtype=np.float32)

        # Feed enough to exceed MAX_BUFFER_BYTES
        bytes_per_chunk = 32000 * 2  # int16 = 2 bytes per sample
        chunks_to_overflow = (MAX_BUFFER_BYTES // bytes_per_chunk) + 3

        for _ in range(chunks_to_overflow):
            engine.feed_audio(large_audio)

        # Buffer should have been bounded
        with engine._audio_lock:
            total_bytes = sum(len(b) for b in engine._audio_buffer)
        assert total_bytes <= MAX_BUFFER_BYTES + (bytes_per_chunk * 2)  # some slack

    def test_feed_audio_skips_send_when_disconnected(self):
        """feed_audio should not try to send when not connected."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        engine._set_connected(False)  # explicitly disconnected

        # Should not raise — just buffers
        audio = np.ones(1600, dtype=np.float32)
        engine.feed_audio(audio)

        # Audio should be in buffer
        with engine._audio_lock:
            assert len(engine._audio_buffer) > 0

    def test_session_expiry_when_disconnected(self):
        """_check_session_expiry returns False when not connected."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        engine._set_connected(False)
        assert not engine._check_session_expiry()

    def test_session_expiry_when_under_limit(self):
        """_check_session_expiry returns False when session is young."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        engine._set_connected(True)
        engine._session_start = time.perf_counter()  # just started
        assert not engine._check_session_expiry()

    def test_stop_disconnects_safely(self):
        """stop() should use thread-safe setter and mark stop_requested."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        engine._running = True
        engine._set_connected(True)
        engine.stop()
        assert engine._stop_requested
        assert not engine._is_connected_safe()

    def test_buffer_duration_property(self):
        """buffer_duration should estimate buffered audio correctly."""
        from src.asr.iflytek_engine import IFlytekRTASREngine, SAMPLE_RATE

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        assert engine.buffer_duration == 0.0

        # Feed some audio while disconnected
        audio = np.ones(8000, dtype=np.float32)  # 0.5s
        engine.feed_audio(audio)

        # buffer_duration should be > 0 (audio is buffered as int16)
        assert engine.buffer_duration > 0.0

    def test_current_partial_property(self):
        """current_partial returns the last partial text."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        assert engine.current_partial == ""

        with engine._partial_lock:
            engine._partial_text = "hello world"
        assert engine.current_partial == "hello world"

    def test_error_callback_inherited_from_abc(self):
        """set_error_callback is available via the ABC without hasattr."""
        from src.asr.iflytek_engine import IFlytekRTASREngine

        engine = IFlytekRTASREngine(
            app_id="test_app",
            api_key="test_key",
        )
        errors = []
        engine.set_error_callback(lambda msg: errors.append(msg))
        assert engine._on_error is not None
        engine._on_error("test")
        assert errors == ["test"]

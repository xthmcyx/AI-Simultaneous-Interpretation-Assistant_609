"""Tests for TTS engine components."""

import pytest


class TestTTSOutputQueue:
    """Tests for TTSOutputQueue."""

    @pytest.mark.asyncio
    async def test_enqueue_basic(self):
        from src.tts.output_queue import TTSOutputQueue
        from src.tts.edge_tts_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        queue = TTSOutputQueue(engine, max_queue_size=5)

        queue.enqueue("你好世界")
        assert queue.pending_count == 1

    @pytest.mark.asyncio
    async def test_enqueue_final_purges_non_final(self):
        from src.tts.output_queue import TTSOutputQueue
        from src.tts.edge_tts_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        queue = TTSOutputQueue(engine, max_queue_size=10)

        # Add non-final items
        queue.enqueue("streaming partial 1", is_final=False)
        queue.enqueue("streaming partial 2", is_final=False)
        assert queue.pending_count == 2

        # Add final version - should purge non-finals
        queue.enqueue("final version", is_final=True)
        assert queue.pending_count == 1

    @pytest.mark.asyncio
    async def test_queue_overflow(self):
        from src.tts.output_queue import TTSOutputQueue
        from src.tts.edge_tts_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        queue = TTSOutputQueue(engine, max_queue_size=3)

        for i in range(5):
            queue.enqueue(f"text {i}")

        # Should have dropped oldest items
        assert queue.pending_count <= 3

"""Tests for translation engine."""

import pytest
from unittest.mock import patch, AsyncMock

from src.translation.engine import TranslationResult


class TestTranslationResult:
    """Test TranslationResult data class."""

    def test_creation(self):
        result = TranslationResult(
            source_text="Hello world",
            translated_text="你好世界",
            is_final=True,
        )
        assert result.source_text == "Hello world"
        assert result.translated_text == "你好世界"
        assert result.is_final is True


class TestLLMTranslationEngine:
    """Tests for LLMTranslationEngine."""

    def test_initialization_without_keys(self):
        from src.translation.llm_engine import LLMTranslationEngine

        engine = LLMTranslationEngine(
            openai_api_key="",
            anthropic_api_key="",
        )
        assert not engine.has_api_key

    def test_initialization_with_openai_key(self):
        from src.translation.llm_engine import LLMTranslationEngine

        engine = LLMTranslationEngine(
            openai_api_key="sk-test-key",
        )
        assert engine.has_api_key

    def test_context_building(self):
        from src.translation.llm_engine import LLMTranslationEngine

        engine = LLMTranslationEngine(openai_api_key="sk-test")
        engine._context_buffer = ["Previous sentence.", "Another one."]

        # Should keep max 5 segments
        assert len(engine._context_buffer) == 2

    def test_clear_context(self):
        from src.translation.llm_engine import LLMTranslationEngine

        engine = LLMTranslationEngine(openai_api_key="sk-test")
        engine._context_buffer = ["a", "b", "c"]
        engine.clear_context()
        assert len(engine._context_buffer) == 0

    @pytest.mark.asyncio
    async def test_translate_empty_text(self):
        from src.translation.llm_engine import LLMTranslationEngine

        engine = LLMTranslationEngine(openai_api_key="sk-test")
        result = await engine.translate("")
        assert result.translated_text == ""


class TestSentenceAccumulator:
    """Tests for SentenceAccumulator."""

    def test_sentence_detection(self):
        from src.translation.sentence_accumulator import SentenceAccumulator

        sentences = []
        acc = SentenceAccumulator()
        acc.set_sentence_callback(lambda text, final: sentences.append((text, final)))

        # Feed tokens
        acc.add_token("这")
        acc.add_token("是")
        acc.add_token("一个")
        acc.add_token("测试")
        acc.add_token("。")

        assert len(sentences) == 1
        assert sentences[0][0] == "这是一个测试。"
        assert sentences[0][1] is True

    def test_flush(self):
        from src.translation.sentence_accumulator import SentenceAccumulator

        sentences = []
        acc = SentenceAccumulator()
        acc.set_sentence_callback(lambda text, final: sentences.append((text, final)))

        acc.add_token("未完成的句子")
        acc.flush()

        assert len(sentences) == 1
        assert sentences[0][1] is False  # Flushed, not natural end

    def test_reset(self):
        from src.translation.sentence_accumulator import SentenceAccumulator

        acc = SentenceAccumulator()
        acc.add_token("一些内容")
        acc.reset()

        assert acc._buffer == ""

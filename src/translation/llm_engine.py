"""LLM-based translation engine using OpenAI/Anthropic APIs.

Supports streaming translation with context window for coherence.
"""

import logging
import time
from typing import AsyncIterator, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from openai import AsyncOpenAI
    from anthropic import AsyncAnthropic

from .engine import TranslationEngine, TranslationResult

logger = logging.getLogger(__name__)

# System prompt for simultaneous interpretation
SYSTEM_PROMPT = """You are a professional simultaneous interpreter translating English to Chinese.

Critical Rules:
1. Output ONLY the Chinese translation. No explanations, no notes, no English.
2. Translate CONCISELY - use spoken Chinese, not written/literary Chinese.
3. Start outputting IMMEDIATELY - do NOT wait for the full sentence to complete.
4. For incomplete or fragmentary input, translate what you have without guessing the rest.
5. Keep pace with the speaker - prefer shorter, faster translations over perfect literary quality.
6. For technical terms, keep the English term in parentheses on first use.
7. Use natural Chinese spoken rhythm - short clauses, natural pauses.
8. If the input is too fragmented to translate, output "…" and wait for more context.
9. Preserve the speaker's tone (question, exclamation, uncertainty).
10. For numbers, dates, and proper nouns, render them naturally in Chinese."""


class LLMTranslationEngine(TranslationEngine):
    """Translation engine using OpenAI or Anthropic LLM APIs.

    Features:
    - Streaming token output for minimal perceived latency
    - Context window for coherent multi-segment translation
    - Automatic sentence boundary detection
    - Fallback between OpenAI and Anthropic
    """

    def __init__(
        self,
        openai_api_key: str = "",
        openai_base_url: str = "https://api.openai.com/v1",
        anthropic_api_key: str = "",
        model: str = "gpt-4o-mini",
        source_lang: str = "en",
        target_lang: str = "zh",
        temperature: float = 0.3,
        max_tokens: int = 200,
        prefer_provider: str = "openai",
    ):
        """
        Args:
            openai_api_key: OpenAI API key.
            openai_base_url: OpenAI API base URL.
            anthropic_api_key: Anthropic API key.
            model: Model name (gpt-4o-mini, gpt-4o, claude-3-haiku, etc.).
            source_lang: Source language code.
            target_lang: Target language code.
            temperature: Translation temperature (lower = more consistent).
            max_tokens: Maximum output tokens.
            prefer_provider: Preferred API provider (openai or anthropic).
        """
        super().__init__()
        self.model = model
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.prefer_provider = prefer_provider

        self._openai_client = None
        self._anthropic_client = None

        if openai_api_key:
            try:
                from openai import AsyncOpenAI
                self._openai_client = AsyncOpenAI(
                    api_key=openai_api_key,
                    base_url=openai_base_url,
                )
            except ImportError:
                logger.warning("openai package not installed; OpenAI translation unavailable")

        if anthropic_api_key:
            try:
                from anthropic import AsyncAnthropic
                self._anthropic_client = AsyncAnthropic(
                    api_key=anthropic_api_key,
                )
            except ImportError:
                logger.warning("anthropic package not installed; Anthropic translation unavailable")

        self._context_buffer: list[str] = []
        self._max_context = 5  # Keep last 5 segments for context

    async def translate(self, text: str, context: str = "") -> TranslationResult:
        """Batch translation of complete text."""
        if not text.strip():
            return TranslationResult(source_text=text, translated_text="")

        start = time.perf_counter()

        try:
            translated = ""
            async for token in self.translate_streaming(text, context):
                translated += token

            elapsed = time.perf_counter() - start
            logger.debug("Translation completed in %.2fs: %s → %s", elapsed, text[:50], translated[:50])

            result = TranslationResult(
                source_text=text,
                translated_text=translated.strip(),
                is_final=True,
                timestamp=time.time(),
            )
            self._emit_complete(result)

            # Update context buffer
            self._context_buffer.append(text)
            if len(self._context_buffer) > self._max_context:
                self._context_buffer.pop(0)

            return result

        except Exception as e:
            logger.error("Translation error: %s", e)
            return TranslationResult(
                source_text=text,
                translated_text=f"[翻译失败: {str(e)[:50]}]",
            )

    async def translate_streaming(
        self, text: str, context: str = ""
    ) -> AsyncIterator[str]:
        """Streaming translation, yielding tokens as they arrive."""
        if not text.strip():
            return

        # Build messages
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
        ]

        # Add context if available
        combined_context = context or " ".join(self._context_buffer[-3:])
        if combined_context:
            messages.append({
                "role": "user",
                "content": f"Previous context: {combined_context}\n\nNow translate: {text}",
            })
        else:
            messages.append({"role": "user", "content": text})

        # Try OpenAI first
        if self._openai_client:
            try:
                async for token in self._stream_openai(messages):
                    self._emit_token(token)
                    yield token
                return
            except Exception as e:
                logger.warning("OpenAI streaming failed: %s", e)

        # Fallback to Anthropic
        if self._anthropic_client:
            try:
                async for token in self._stream_anthropic(messages):
                    self._emit_token(token)
                    yield token
                return
            except Exception as e:
                logger.warning("Anthropic streaming failed: %s", e)

        logger.error("No translation API available")

    async def _stream_openai(self, messages: list[dict]) -> AsyncIterator[str]:
        """Stream from OpenAI API."""
        stream = await self._openai_client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            stream=True,
        )

        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    async def _stream_anthropic(self, messages: list[dict]) -> AsyncIterator[str]:
        """Stream from Anthropic API."""
        # Convert OpenAI message format to Anthropic
        system_prompt = ""
        user_messages = []
        for msg in messages:
            if msg["role"] == "system":
                system_prompt = msg["content"]
            else:
                user_messages.append(msg)

        async with self._anthropic_client.messages.stream(
            model=self.model if self.model.startswith("claude") else "claude-3-haiku-20240307",
            max_tokens=self.max_tokens,
            system=system_prompt,
            messages=[
                {"role": "user", "content": m["content"]}
                for m in user_messages
            ],
        ) as stream:
            async for text in stream.text_stream:
                yield text

    def clear_context(self):
        """Clear the translation context buffer."""
        self._context_buffer.clear()

    @property
    def has_api_key(self) -> bool:
        """Check if at least one API key is configured."""
        return self._openai_client is not None or self._anthropic_client is not None

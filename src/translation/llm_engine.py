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
    """Translation engine using OpenAI, Anthropic, DeepSeek, Zhipu (智谱), or any OpenAI-compatible API.

    Features:
    - Streaming token output for minimal perceived latency
    - Context window for coherent multi-segment translation
    - Automatic sentence boundary detection
    - Multi-provider support with automatic fallback
    - DeepSeek and Zhipu use OpenAI-compatible APIs for easy integration
    """

    # Provider defaults: name -> (default_base_url, default_model)
    PROVIDER_DEFAULTS = {
        "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
        "deepseek": ("https://api.deepseek.com/v1", "deepseek-chat"),
        "zhipu": ("https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"),
        "openai_compatible": ("https://api.openai.com/v1", "gpt-4o-mini"),
        "anthropic": ("", "claude-3-haiku-20240307"),
    }

    def __init__(
        self,
        openai_api_key: str = "",
        openai_base_url: str = "https://api.openai.com/v1",
        anthropic_api_key: str = "",
        deepseek_api_key: str = "",
        deepseek_base_url: str = "https://api.deepseek.com/v1",
        zhipu_api_key: str = "",
        zhipu_base_url: str = "https://open.bigmodel.cn/api/paas/v4",
        model: str = "gpt-4o-mini",
        provider: str = "openai",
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
            deepseek_api_key: DeepSeek API key.
            deepseek_base_url: DeepSeek API base URL.
            zhipu_api_key: Zhipu (智谱) API key.
            zhipu_base_url: Zhipu (智谱) API base URL.
            model: Model name (gpt-4o-mini, deepseek-chat, glm-4-flash, etc.).
            provider: Translation provider (openai, anthropic, deepseek, zhipu, openai_compatible).
            source_lang: Source language code.
            target_lang: Target language code.
            temperature: Translation temperature (lower = more consistent).
            max_tokens: Maximum output tokens.
            prefer_provider: Preferred API provider for fallback chain.
        """
        super().__init__()
        self.model = model
        self.provider = provider
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.prefer_provider = prefer_provider

        self._openai_clients: dict[str, object] = {}  # provider name -> AsyncOpenAI
        self._anthropic_client = None

        # Initialize OpenAI-compatible clients (OpenAI, DeepSeek, Zhipu, custom)
        providers_config = {
            "openai": (openai_api_key, openai_base_url),
            "deepseek": (deepseek_api_key, deepseek_base_url),
            "zhipu": (zhipu_api_key, zhipu_base_url),
        }

        for pname, (api_key, base_url) in providers_config.items():
            if api_key:
                try:
                    from openai import AsyncOpenAI
                    client = AsyncOpenAI(
                        api_key=api_key,
                        base_url=base_url,
                    )
                    self._openai_clients[pname] = client
                    logger.info("%s translation client initialized (base_url=%s)", pname, base_url)
                except ImportError:
                    logger.warning("openai package not installed; %s translation unavailable", pname)

        # Support generic OpenAI-compatible provider via custom base_url + API key
        if provider == "openai_compatible" and openai_api_key:
            try:
                from openai import AsyncOpenAI
                client = AsyncOpenAI(
                    api_key=openai_api_key,
                    base_url=openai_base_url,
                )
                self._openai_clients["openai_compatible"] = client
                logger.info("OpenAI-compatible client initialized (base_url=%s)", openai_base_url)
            except ImportError:
                logger.warning("openai package not installed")

        # Initialize Anthropic client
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
        """Streaming translation, yielding tokens as they arrive.

        Routes to the configured provider (openai, deepseek, zhipu, anthropic, or openai_compatible).
        Falls back to other available providers if the primary one fails.
        """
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

        # Build fallback chain: primary provider first, then alternatives
        fallback_chain = self._build_fallback_chain()

        last_error = None
        for provider_name in fallback_chain:
            try:
                if provider_name == "anthropic":
                    async for token in self._stream_anthropic(messages):
                        self._emit_token(token)
                        yield token
                    return
                else:
                    # All OpenAI-compatible providers (openai, deepseek, zhipu, openai_compatible)
                    client = self._openai_clients.get(provider_name)
                    if client:
                        async for token in self._stream_openai(messages, client, provider_name):
                            self._emit_token(token)
                            yield token
                        return
            except Exception as e:
                last_error = e
                logger.warning("%s streaming failed: %s, trying next provider", provider_name, e)

        # All providers failed
        if last_error:
            logger.error("All translation providers failed. Last error: %s", last_error)
        else:
            logger.error("No translation API available — configure at least one API key")

    def _build_fallback_chain(self) -> list[str]:
        """Build an ordered list of providers to try based on preferred provider and availability."""
        chain = []

        # Start with the preferred/configured provider
        primary = self.prefer_provider or self.provider or "openai"
        if primary not in chain:
            chain.append(primary)

        # Anthropic needs special handling since it's not in _openai_clients
        if primary != "anthropic" and self._anthropic_client:
            chain.append("anthropic")

        # Add all other available OpenAI-compatible providers
        for pname in self._openai_clients:
            if pname not in chain:
                chain.append(pname)

        return chain

    async def _stream_openai(
        self, messages: list[dict], client=None, provider_name: str = ""
    ) -> AsyncIterator[str]:
        """Stream from an OpenAI-compatible API (OpenAI, DeepSeek, Zhipu, etc.)."""
        _client = client or self._openai_clients.get("openai")
        if not _client:
            raise RuntimeError("No OpenAI-compatible client available")

        # Use provider-appropriate model
        model = self._resolve_model(provider_name)

        stream = await _client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            stream=True,
        )

        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    def _resolve_model(self, provider_name: str) -> str:
        """Resolve the appropriate model name for a given provider.

        If the configured model doesn't match the provider, use the provider's default.
        """
        model = self.model

        # If model is clearly mismatched (e.g., "gpt-*" on deepseek), use provider default
        model_lower = model.lower()
        if provider_name == "deepseek":
            if not any(kw in model_lower for kw in ("deepseek",)):
                _, default = self.PROVIDER_DEFAULTS.get("deepseek", ("", "deepseek-chat"))
                logger.debug("Using DeepSeek default model %s instead of %s", default, model)
                return default
        elif provider_name == "zhipu":
            if not any(kw in model_lower for kw in ("glm", "cogview", "zhipu")):
                _, default = self.PROVIDER_DEFAULTS.get("zhipu", ("", "glm-4-flash"))
                logger.debug("Using Zhipu default model %s instead of %s", default, model)
                return default

        return model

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

        # Resolve model: if not a claude model, use a sensible default
        model = self.model if self.model.startswith("claude") else "claude-3-haiku-20240307"

        async with self._anthropic_client.messages.stream(
            model=model,
            max_tokens=self.max_tokens,
            system=system_prompt,
            messages=[
                {"role": "user", "content": m["content"]}
                for m in user_messages
            ],
        ) as stream:
            async for text in stream.text_stream:
                yield text

    @property
    def has_api_key(self) -> bool:
        """Check if at least one API key is configured."""
        return (
            len(self._openai_clients) > 0
            or self._anthropic_client is not None
        )

    def clear_context(self):
        """Clear the translation context buffer."""
        self._context_buffer.clear()

"""Abstract translation engine interface."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator, Optional, Callable


@dataclass
class TranslationResult:
    """A completed translation result."""

    source_text: str
    translated_text: str
    is_final: bool = False  # True after sentence-final polishing
    timestamp: float = 0.0


class TranslationEngine(ABC):
    """Abstract base class for translation engines.

    Supports both streaming (token-by-token) and batch translation.
    """

    def __init__(self):
        self._on_token: Optional[Callable[[str], None]] = None
        self._on_complete: Optional[Callable[[TranslationResult], None]] = None

    def set_token_callback(self, callback: Callable[[str], None]):
        """Set callback for each translated token as it arrives."""
        self._on_token = callback

    def set_complete_callback(self, callback: Callable[[TranslationResult], None]):
        """Set callback when translation is complete."""
        self._on_complete = callback

    @abstractmethod
    async def translate(self, text: str, context: str = "") -> TranslationResult:
        """Translate text from source language to target language.

        Args:
            text: Text to translate.
            context: Optional preceding context for coherence.

        Returns:
            TranslationResult with the translated text.
        """

    @abstractmethod
    async def translate_streaming(
        self, text: str, context: str = ""
    ) -> AsyncIterator[str]:
        """Streaming translation, yielding tokens as they arrive.

        Args:
            text: Text to translate.
            context: Optional preceding context.

        Yields:
            Translated text tokens.
        """

    def _emit_token(self, token: str):
        """Emit a translated token."""
        if self._on_token:
            self._on_token(token)

    def _emit_complete(self, result: TranslationResult):
        """Emit a completed translation."""
        if self._on_complete:
            self._on_complete(result)

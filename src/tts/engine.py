"""Abstract TTS engine interface."""

from abc import ABC, abstractmethod
from typing import Optional, Callable


class TTSEngine(ABC):
    """Abstract base class for text-to-speech engines."""

    def __init__(self):
        self._on_start: Optional[Callable[[str], None]] = None
        self._on_complete: Optional[Callable[[], None]] = None
        self._running = False

    def set_start_callback(self, callback: Callable[[str], None]):
        """Set callback when TTS starts speaking."""
        self._on_start = callback

    def set_complete_callback(self, callback: Callable[[], None]):
        """Set callback when TTS finishes speaking."""
        self._on_complete = callback

    @abstractmethod
    async def speak(self, text: str):
        """Speak the given text.

        Args:
            text: Text to synthesize and speak.
        """

    @abstractmethod
    def stop(self):
        """Stop current speech output."""
        self._running = False

    @abstractmethod
    async def list_voices(self) -> list[dict]:
        """List available voices.

        Returns:
            List of voice metadata dicts.
        """

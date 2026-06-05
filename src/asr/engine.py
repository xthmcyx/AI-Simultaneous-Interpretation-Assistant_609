"""Abstract ASR engine interface."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass
class ASRSegment:
    """A recognized speech segment."""

    text: str
    start_time: float  # Seconds from stream start
    end_time: float
    is_final: bool = True  # True if this segment won't be revised
    confidence: float = 1.0

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time


class ASREngine(ABC):
    """Abstract base class for speech recognition engines.

    Implementations should handle model loading, audio processing,
    and emit recognized segments via a callback.
    """

    def __init__(self):
        self._on_segment: Optional[Callable[[ASRSegment], None]] = None
        self._on_partial: Optional[Callable[[str], None]] = None
        self._running = False
        self._on_error: Optional[Callable[[str], None]] = None

    def set_segment_callback(self, callback: Callable[[ASRSegment], None]):
        """Set callback for finalized speech segments."""
        self._on_segment = callback

    def set_partial_callback(self, callback: Callable[[str], None]):
        """Set callback for partial (uncommitted) transcription."""
        self._on_partial = callback

    @abstractmethod
    def start(self):
        """Start the ASR engine."""
        self._running = True

    @abstractmethod
    def stop(self):
        """Stop the ASR engine."""
        self._running = False

    @abstractmethod
    def process_audio(self, audio: "np.ndarray") -> list[ASRSegment]:
        """Process an audio chunk and return any new finalized segments.

        Args:
            audio: Float32 numpy array of audio samples at 16kHz.

        Returns:
            List of newly finalized segments.
        """

    @property
    def is_running(self) -> bool:
        return self._running

    def _emit_segment(self, segment: ASRSegment):
        """Emit a finalized segment to the callback."""
        if self._on_segment:
            self._on_segment(segment)

    def _emit_partial(self, text: str):
        """Emit partial transcription to the callback."""
        if self._on_partial:
            self._on_partial(text)

    # ── Common properties (may be overridden by engines) ──────

    @property
    def current_partial(self) -> str:
        """Current intermediate (unfinalized) recognition text.

        Engines that support partial recognition should override this.
        Default returns empty string.
        """
        return ""

    @property
    def is_connected(self) -> bool:
        """Whether the engine is currently connected to its backend.

        Default returns ``self._running``, which works for local engines
        (SAPI) and is overridden by networked engines (iFlytek).
        """
        return self._running

    @property
    def buffer_duration(self) -> float:
        """Duration (seconds) of audio buffered but not yet recognized.

        Engines that buffer audio internally should override this.
        Default returns 0.0.
        """
        return 0.0

    def set_error_callback(self, callback: Callable[[str], None]):
        """Register a callback for non-fatal engine errors.

        Args:
            callback: Called with an error message string.
        """
        self._on_error = callback

"""Sentence accumulator for streaming translation output.

Buffers streaming tokens and emits completed sentences when a sentence
boundary is detected.
"""

import time
import threading
from typing import Callable, Optional

from ..utils.text_utils import is_sentence_end


class SentenceAccumulator:
    """Accumulates streaming translation tokens into complete sentences.

    Detects sentence boundaries (。！？) and emits completed sentences.
    Includes a timeout mechanism for sentences without explicit punctuation.
    """

    def __init__(self, sentence_timeout: float = 3.0):
        """
        Args:
            sentence_timeout: Max seconds to wait for sentence completion.
        """
        self.sentence_timeout = sentence_timeout

        self._buffer = ""
        self._last_token_time = 0.0
        self._lock = threading.Lock()
        self._timer: Optional[threading.Timer] = None

        self._on_sentence: Optional[Callable[[str, bool], None]] = None
        self._on_partial: Optional[Callable[[str], None]] = None

    def set_sentence_callback(self, callback: Callable[[str, bool], None]):
        """Set callback for completed sentences.

        Args:
            callback: Called with (sentence_text, is_final).
        """
        self._on_sentence = callback

    def set_partial_callback(self, callback: Callable[[str], None]):
        """Set callback for partial (in-progress) text."""
        self._on_partial = callback

    def add_token(self, token: str):
        """Add a token to the accumulator.

        Args:
            token: A single translated token (could be char or multi-char).
        """
        with self._lock:
            self._buffer += token
            self._last_token_time = time.time()

            # Cancel existing timeout
            if self._timer:
                self._timer.cancel()

            # Check for sentence boundaries
            if is_sentence_end(self._buffer):
                self._emit_sentence()
            else:
                # Set timeout for sentence completion
                self._timer = threading.Timer(
                    self.sentence_timeout, self._on_timeout
                )
                self._timer.daemon = True
                self._timer.start()

        # Emit partial text
        if self._on_partial:
            self._on_partial(self._buffer)

    def flush(self):
        """Force-emit current buffer as a sentence."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
            if self._buffer.strip():
                self._emit_sentence(final=False)

    def _emit_sentence(self, final: bool = True):
        """Emit accumulated text as a sentence."""
        sentence = self._buffer.strip()
        self._buffer = ""
        if self._timer:
            self._timer.cancel()
            self._timer = None

        if sentence and self._on_sentence:
            self._on_sentence(sentence, final)

    def _on_timeout(self):
        """Called when sentence timeout is reached."""
        with self._lock:
            if self._buffer.strip():
                elapsed = time.time() - self._last_token_time
                if elapsed >= self.sentence_timeout:
                    self._emit_sentence(final=False)

    def reset(self):
        """Reset the accumulator state."""
        with self._lock:
            self._buffer = ""
            self._last_token_time = 0.0
            if self._timer:
                self._timer.cancel()
                self._timer = None

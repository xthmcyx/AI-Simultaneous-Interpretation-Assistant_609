"""TTS output queue for managing sequential speech playback.

Prevents overlapping TTS by queuing text and processing sequentially.
Drops stale items when the queue grows too large.
"""

import asyncio
import logging
import threading
from typing import Optional, Callable

from .engine import TTSEngine

logger = logging.getLogger(__name__)


class TTSOutputQueue:
    """Queue-based TTS output manager.

    Ensures:
    - Only one TTS utterance plays at a time
    - Stale items are dropped when queue overflows
    - Non-final segments are skipped if final version arrives
    """

    def __init__(
        self,
        engine: TTSEngine,
        max_queue_size: int = 5,
    ):
        """
        Args:
            engine: TTSEngine instance for speech synthesis.
            max_queue_size: Maximum items in queue before dropping oldest.
        """
        self.engine = engine
        self.max_queue_size = max_queue_size

        self._queue: asyncio.Queue = asyncio.Queue()
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._lock = threading.Lock()

        self._on_speaking: Optional[Callable[[str], None]] = None
        self._on_idle: Optional[Callable[[], None]] = None

    def set_speaking_callback(self, callback: Callable[[str], None]):
        """Set callback when TTS starts speaking a sentence."""
        self._on_speaking = callback

    def set_idle_callback(self, callback: Callable[[], None]):
        """Set callback when TTS queue becomes idle."""
        self._on_idle = callback

    async def start(self):
        """Start the TTS queue processor."""
        self._running = True
        self._task = asyncio.create_task(self._process_queue())
        logger.info("TTS output queue started")

    async def stop(self):
        """Stop the TTS queue and cancel pending items."""
        self._running = False

        # Clear queue
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except asyncio.QueueEmpty:
                break

        self.engine.stop()

        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        logger.info("TTS output queue stopped")

    def enqueue(self, text: str, is_final: bool = False):
        """Add text to the TTS queue.

        Args:
            text: Text to speak.
            is_final: If True, this is a sentence-final translation.
                      Non-final items may be dropped if a final version arrives.
        """
        if not text.strip():
            return

        with self._lock:
            # If this is a final version, remove pending non-final versions
            # of similar text to avoid duplicate/outdated speech
            if is_final:
                self._purge_non_final()

            # Drop oldest if queue is full
            if self._queue.qsize() >= self.max_queue_size:
                try:
                    old_text = self._queue.get_nowait()
                    self._queue.task_done()
                    logger.debug("Dropped stale TTS item: %s", old_text[:50])
                except asyncio.QueueEmpty:
                    pass

            self._queue.put_nowait((text, is_final))

    def _purge_non_final(self):
        """Remove non-final items from the queue."""
        # Rebuild queue keeping only final items
        items = []
        while not self._queue.empty():
            try:
                text, final = self._queue.get_nowait()
                if final:
                    items.append((text, final))
            except asyncio.QueueEmpty:
                break

        for item in items:
            self._queue.put_nowait(item)

    async def _process_queue(self):
        """Main queue processing loop."""
        while self._running:
            try:
                # Wait for an item with timeout (allows checking _running)
                text, is_final = await asyncio.wait_for(
                    self._queue.get(), timeout=1.0
                )

                if self._on_speaking:
                    self._on_speaking(text)

                await self.engine.speak(text)
                self._queue.task_done()

                if self._on_idle and self._queue.empty():
                    self._on_idle()

            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("TTS queue processing error: %s", e)

    @property
    def pending_count(self) -> int:
        """Number of items waiting in the queue."""
        return self._queue.qsize()

"""LLM-based context correction engine.

Periodically reviews recent segments and corrects ASR/translation errors
using accumulated context.
"""

import json
import logging
import threading
from typing import Optional, Callable

from .segment_store import SegmentStore

logger = logging.getLogger(__name__)

CORRECTION_PROMPT = """You are reviewing a live transcript and its Chinese translation for accuracy.

Below are the recent segments in chronological order:
{segments_text}

Your Task:
1. Check if any EARLIER segments contain ASR errors (English misrecognition) that can now be corrected based on later context.
   - Focus on homophones and words with multiple meanings.
   - Example: "bank" might mean "river bank" vs "financial bank" — later context may clarify.
2. Check if any EARLIER translations are incorrect given new context.
   - A word translated one way may need revision when its true meaning becomes clear.
3. If corrections exist, output them as a JSON array:
   [{{"segment_id": <int>, "field": "en_text"|"zh_text", "old_text": "<original>", "new_text": "<corrected>"}}]
4. If NO corrections are needed, output an empty array: []
5. Do NOT suggest corrections for the most recent segment (it may still be incomplete).
6. Only suggest corrections when you are highly confident. Uncertain changes are worse than no change."""


class ContextCorrector:
    """LLM-based context correction engine.

    Runs periodic background passes over recent segments to:
    1. Correct ASR errors (misheard words that context now clarifies)
    2. Fix mistranslations (words that should have been translated differently)
    """

    def __init__(
        self,
        segment_store: SegmentStore,
        llm_client=None,  # AsyncOpenAI or similar
        check_interval: int = 3,
        context_window: int = 8,
        confidence_threshold: float = 0.7,
        model: str = "gpt-4o-mini",
    ):
        """
        Args:
            segment_store: Rolling segment store for context.
            llm_client: OpenAI-compatible async client for correction LLM calls.
            check_interval: Check for corrections every N new segments.
            context_window: Max segments to include in correction context.
            confidence_threshold: Minimum confidence to apply correction.
            model: Model name for correction (defaults to a cheap model).
        """
        self.segment_store = segment_store
        self.llm_client = llm_client
        self.check_interval = check_interval
        self.context_window = context_window
        self.confidence_threshold = confidence_threshold
        self.model = model

        self._running = False
        self._lock = threading.Lock()
        self._pending_corrections: list[dict] = []

        # Callbacks
        self._on_correction: Optional[Callable[[int, str, str, str], None]] = None
        self._on_no_correction: Optional[Callable[[], None]] = None

    def set_correction_callback(
        self, callback: Callable[[int, str, str, str], None]
    ):
        """Set callback for corrections.

        Args:
            callback: Called with (segment_id, field, old_text, new_text).
        """
        self._on_correction = callback

    def start(self):
        """Start the correction engine."""
        self._running = True
        logger.info("Context correction engine started")

    def stop(self):
        """Stop the correction engine."""
        self._running = False
        logger.info("Context correction engine stopped")

    def should_check(self) -> bool:
        """Check if enough new segments have arrived for a correction pass."""
        return (
            self._running
            and self.segment_store.new_since_last_check >= self.check_interval
            and len(self.segment_store) >= 2
        )

    async def run_correction_pass(self) -> list[dict]:
        """Run one correction pass using LLM.

        Returns:
            List of corrections applied.
        """
        if not self.should_check():
            return []

        segments = self.segment_store.get_recent(self.context_window)
        if len(segments) < 2:
            return []

        # Format segments for LLM
        segments_text = self._format_segments(segments)
        prompt = CORRECTION_PROMPT.format(segments_text=segments_text)

        corrections = []
        try:
            if self.llm_client:
                response = await self._llm_correct(prompt)
                corrections = self._parse_corrections(response)

            self._apply_corrections(corrections)
            self.segment_store.reset_check_counter()

        except Exception as e:
            logger.error("Correction pass error: %s", e)

        if not corrections and self._on_no_correction:
            self._on_no_correction()

        return corrections

    async def _llm_correct(self, prompt: str) -> str:
        """Send correction prompt to LLM and get response."""
        try:
            response = await self.llm_client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a quality assurance reviewer. Output valid JSON only.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.2,
                max_tokens=500,
            )
            return response.choices[0].message.content
        except Exception as e:
            logger.warning("LLM correction call failed: %s", e)
            return "[]"

    def _format_segments(self, segments: list) -> str:
        """Format segments for the correction prompt."""
        lines = []
        for seg in segments:
            lines.append(f"[{seg.id}] EN: {seg.en_text}")
            lines.append(f"[{seg.id}] ZH: {seg.zh_text}")
            lines.append(f"[{seg.id}] Time: {seg.beg_ts:.1f}s-{seg.end_ts:.1f}s")
            if seg.corrected_fields:
                lines.append(f"[{seg.id}] Already corrected: {seg.corrected_fields}")
            lines.append("")
        return "\n".join(lines)

    def _parse_corrections(self, response: str) -> list[dict]:
        """Parse LLM correction response as JSON."""
        try:
            # Extract JSON from response (may be wrapped in markdown)
            if "```json" in response:
                start = response.index("```json") + 7
                end = response.index("```", start)
                response = response[start:end]
            elif "```" in response:
                start = response.index("```") + 3
                end = response.index("```", start)
                response = response[start:end]

            corrections = json.loads(response.strip())
            if not isinstance(corrections, list):
                return []
            return corrections
        except (json.JSONDecodeError, ValueError) as e:
            logger.debug("Failed to parse correction response: %s", e)
            return []

    def _apply_corrections(self, corrections: list[dict]):
        """Apply parsed corrections to the segment store."""
        applied_count = 0
        for corr in corrections:
            seg_id = corr.get("segment_id")
            field = corr.get("field")
            new_text = corr.get("new_text", "")

            if not seg_id or not field or not new_text:
                continue

            # Don't correct the most recent segment
            if seg_id >= self.segment_store.last_id:
                continue

            success = self.segment_store.apply_correction(seg_id, field, new_text)
            if success:
                applied_count += 1
                logger.info(
                    "Correction applied: segment %d, field '%s' corrected",
                    seg_id,
                    field,
                )
                if self._on_correction:
                    old_text = corr.get("old_text", "")
                    self._on_correction(seg_id, field, old_text, new_text)

        if applied_count > 0:
            logger.info("Applied %d correction(s) in this pass", applied_count)

    def get_pending_corrections(self) -> list[dict]:
        """Get corrections that have been applied but not yet shown."""
        with self._lock:
            pending = list(self._pending_corrections)
            self._pending_corrections.clear()
        return pending

    @property
    def is_running(self) -> bool:
        return self._running

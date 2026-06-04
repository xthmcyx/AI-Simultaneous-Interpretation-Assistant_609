"""Performance timing utilities."""

import time
from contextlib import contextmanager
from collections import defaultdict
from typing import Optional


class LatencyTracker:
    """Track latency statistics for pipeline stages."""

    def __init__(self):
        self._samples: defaultdict[str, list[float]] = defaultdict(list)
        self._start_times: dict[str, float] = {}

    def start(self, stage: str):
        """Mark the start of a stage."""
        self._start_times[stage] = time.perf_counter()

    def end(self, stage: str) -> float:
        """Mark the end of a stage and return elapsed seconds."""
        elapsed = time.perf_counter() - self._start_times.pop(stage, time.perf_counter())
        self._samples[stage].append(elapsed)
        return elapsed

    @contextmanager
    def measure(self, stage: str):
        """Context manager to measure a stage."""
        self.start(stage)
        try:
            yield
        finally:
            self.end(stage)

    def stats(self, stage: str) -> dict:
        """Get statistics for a stage."""
        samples = self._samples.get(stage, [])
        if not samples:
            return {"count": 0, "avg": 0, "min": 0, "max": 0, "p95": 0}
        sorted_samples = sorted(samples)
        p95_idx = int(len(sorted_samples) * 0.95)
        return {
            "count": len(samples),
            "avg": sum(samples) / len(samples),
            "min": min(samples),
            "max": max(samples),
            "p95": sorted_samples[min(p95_idx, len(sorted_samples) - 1)],
        }

    def all_stats(self) -> dict[str, dict]:
        """Get statistics for all stages."""
        return {stage: self.stats(stage) for stage in self._samples}

    def reset(self):
        """Clear all statistics."""
        self._samples.clear()
        self._start_times.clear()


# Global latency tracker
latency_tracker = LatencyTracker()

"""QThread workers for audio, ASR, translation, and correction modules."""

import asyncio
import time
from typing import Optional

import numpy as np

from PyQt6.QtCore import QThread, pyqtSignal

from ..pipeline.orchestrator import PipelineOrchestrator, PipelineState
from ..audio.capture import AudioSource
from ..correction.segment_store import Segment
from ..correction.merger import CorrectionEvent


class PipelineWorker(QThread):
    """Worker thread that manages the pipeline lifecycle."""

    state_changed = pyqtSignal(str)          # PipelineState value
    segment_received = pyqtSignal(object)    # Segment
    partial_en = pyqtSignal(str)
    partial_zh = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    status_update = pyqtSignal(dict)
    correction_applied = pyqtSignal(object)  # CorrectionEvent

    def __init__(self, parent=None):
        super().__init__(parent)
        self.orchestrator = PipelineOrchestrator()
        self._source = AudioSource.MICROPHONE

    def set_source(self, source: AudioSource):
        self._source = source

    def run(self):
        """Start the pipeline in this thread."""
        # Setup callbacks
        self.orchestrator.set_callbacks(
            on_state_change=lambda s: self.state_changed.emit(s.value),
            on_segment=self._on_segment,
            on_partial_en=lambda t: self.partial_en.emit(t),
            on_partial_zh=lambda t: self.partial_zh.emit(t),
            on_correction=lambda e: self.correction_applied.emit(e),
            on_error=lambda e: self.error_occurred.emit(e),
            on_status=self._on_status,
        )

        # Start pipeline
        self.orchestrator.start(source=self._source)

        # Keep thread alive while pipeline runs
        while self.orchestrator.state in (
            PipelineState.RUNNING,
            PipelineState.STARTING,
            PipelineState.PAUSED,
        ):
            time.sleep(0.5)

    def stop_pipeline(self):
        """Stop the pipeline."""
        self.orchestrator.stop()

    def pause_pipeline(self):
        self.orchestrator.pause()

    def resume_pipeline(self):
        self.orchestrator.resume()

    def toggle_tts(self) -> bool:
        return self.orchestrator.toggle_tts()

    def toggle_correction(self) -> bool:
        return self.orchestrator.toggle_correction()

    def set_low_latency(self, enabled: bool) -> bool:
        return self.orchestrator.set_low_latency(enabled)

    def _on_segment(self, segment: Segment):
        self.segment_received.emit(segment)

    def _on_status(self, status: dict):
        self.status_update.emit(status)


class StatusPollingWorker(QThread):
    """Polls pipeline status for GUI updates."""

    status_ready = pyqtSignal(dict)

    def __init__(self, orchestrator: PipelineOrchestrator, parent=None):
        super().__init__(parent)
        self.orchestrator = orchestrator
        self._running = True

    def run(self):
        while self._running:
            if self.orchestrator:
                status = self.orchestrator.get_status()
                self.status_ready.emit(status)
            time.sleep(1.0)

    def stop(self):
        self._running = False

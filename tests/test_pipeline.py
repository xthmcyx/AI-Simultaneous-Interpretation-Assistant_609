"""End-to-end pipeline tests."""

import pytest
from unittest.mock import patch, MagicMock, AsyncMock


class TestPipelineOrchestrator:
    """Tests for the pipeline orchestrator."""

    def test_initial_state(self):
        from src.pipeline.orchestrator import PipelineOrchestrator, PipelineState

        orch = PipelineOrchestrator()
        assert orch.state == PipelineState.STOPPED

    def test_start_without_api_keys(self):
        """Test that starting without API keys shows appropriate status."""
        from src.pipeline.orchestrator import PipelineOrchestrator, PipelineState

        orch = PipelineOrchestrator()
        # Should start but translation won't work without keys
        # We don't actually start because it requires real hardware

    def test_pause_resume_state(self):
        from src.pipeline.orchestrator import PipelineOrchestrator, PipelineState

        orch = PipelineOrchestrator()

        # Can't pause when stopped
        orch.pause()
        assert orch.state == PipelineState.STOPPED

        # Can't resume when stopped
        orch.resume()
        assert orch.state == PipelineState.STOPPED

    def test_toggle_tts(self):
        from src.pipeline.orchestrator import PipelineOrchestrator

        orch = PipelineOrchestrator()
        initial = orch._tts_enabled

        new_state = orch.toggle_tts()
        assert new_state == (not initial)

        new_state = orch.toggle_tts()
        assert new_state == initial

    def test_toggle_correction(self):
        from src.pipeline.orchestrator import PipelineOrchestrator

        orch = PipelineOrchestrator()
        initial = orch._correction_enabled

        new_state = orch.toggle_correction()
        assert new_state == (not initial)

    def test_get_status(self):
        from src.pipeline.orchestrator import PipelineOrchestrator
        from src.pipeline.orchestrator import PipelineState

        orch = PipelineOrchestrator()
        status = orch.get_status()

        assert "state" in status
        assert status["state"] == PipelineState.STOPPED.value
        assert "segments_processed" in status
        assert "corrections_applied" in status

"""Shared test fixtures and utilities."""

import pytest
import numpy as np
from unittest.mock import MagicMock, AsyncMock


@pytest.fixture
def sample_audio() -> np.ndarray:
    """Generate a 1-second sine wave at 440Hz as test audio."""
    sample_rate = 16000
    duration = 1.0
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    audio = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    return audio


@pytest.fixture
def silent_audio() -> np.ndarray:
    """Generate a silent audio chunk."""
    return np.zeros(16000, dtype=np.float32)


@pytest.fixture
def sample_segments():
    """Create sample segments for testing."""
    from src.correction.segment_store import Segment

    return [
        Segment(id=1, beg_ts=0.0, end_ts=2.0, en_text="Hello everyone", zh_text="大家好"),
        Segment(id=2, beg_ts=2.0, end_ts=4.5, en_text="Welcome to the conference", zh_text="欢迎来到本次大会"),
        Segment(id=3, beg_ts=4.5, end_ts=7.0, en_text="Today we will discuss AI", zh_text="今天我们将讨论人工智能"),
    ]


@pytest.fixture
def mock_openai_client():
    """Create a mock OpenAI async client."""
    mock = AsyncMock()
    mock.chat = MagicMock()
    mock.chat.completions = MagicMock()
    return mock


@pytest.fixture
def segment_store():
    """Create a SegmentStore instance."""
    from src.correction.segment_store import SegmentStore
    return SegmentStore(max_segments=10)


@pytest.fixture
def correction_merger():
    """Create a CorrectionMerger instance."""
    from src.correction.merger import CorrectionMerger
    return CorrectionMerger(max_correction_history=20)

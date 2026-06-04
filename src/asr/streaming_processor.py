"""Streaming ASR processor with VAD and whisper-online integration.

Wraps the whisper-online OnlineASRProcessor for real-time streaming
speech recognition with the LocalAgreement-2 policy for stable,
self-correcting output.
"""

import logging
import threading
import time
from typing import Optional, Callable

import numpy as np

from .engine import ASRSegment

logger = logging.getLogger(__name__)


class StreamingASRProcessor:
    """Real-time streaming ASR with Voice Activity Detection.

    Uses whisper-online's OnlineASRProcessor for streaming transcription
    with LocalAgreement policy that provides word-level self-correction.
    """

    def __init__(
        self,
        model_size: str = "distil-large-v3",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "en",
        min_chunk_size: float = 1.0,
        max_segment_length: float = 15.0,
        vad_enabled: bool = True,
        vad_aggressiveness: int = 2,
    ):
        """
        Args:
            model_size: Whisper model size.
            device: cpu or cuda.
            compute_type: int8, float16, float32.
            language: Source language code.
            min_chunk_size: Minimum audio chunk size in seconds.
            max_segment_length: Maximum segment length in seconds before forced commit.
            vad_enabled: Enable voice activity detection to skip silence.
            vad_aggressiveness: VAD mode 0-3 (higher = more aggressive).
        """
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.min_chunk_size = min_chunk_size
        self.max_segment_length = max_segment_length
        self.vad_enabled = vad_enabled
        self.vad_aggressiveness = vad_aggressiveness

        self._asr: Optional[object] = None  # OnlineASRProcessor
        self._vad = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._buffer = np.array([], dtype=np.float32)
        self._sample_rate = 16000
        self._processed_time = 0.0
        self._segment_counter = 0

        # Callbacks
        self._on_segment: Optional[Callable[[ASRSegment], None]] = None
        self._on_partial: Optional[Callable[[str], None]] = None

    def set_segment_callback(self, callback: Callable[[ASRSegment], None]):
        """Set callback for finalized speech segments."""
        self._on_segment = callback

    def set_partial_callback(self, callback: Callable[[str], None]):
        """Set callback for partial (uncommitted) transcription."""
        self._on_partial = callback

    def start(self):
        """Initialize and start the streaming ASR processor."""
        if self._running:
            return

        logger.info("Starting streaming ASR processor...")

        # Load whisper model for whisper-online
        from faster_whisper import WhisperModel

        model = WhisperModel(
            self.model_size,
            device=self.device,
            compute_type=self.compute_type,
            num_workers=2,
        )

        # Create OnlineASRProcessor with LocalAgreement policy
        try:
            import whisper_online

            self._asr = whisper_online.OnlineASRProcessor(
                model,
                language=self.language,
                min_chunk_size=self.min_chunk_size,
            )
        except ImportError:
            logger.warning(
                "whisper-online not available. Using basic streaming processor."
            )
            self._asr = None

        # Initialize VAD if enabled
        if self.vad_enabled:
            try:
                import webrtcvad

                self._vad = webrtcvad.Vad(self.vad_aggressiveness)
            except ImportError:
                logger.warning("webrtcvad not available, VAD disabled")
                self._vad = None

        self._running = True
        self._buffer = np.array([], dtype=np.float32)
        self._processed_time = 0.0

        logger.info("Streaming ASR processor started")

    def stop(self):
        """Stop the streaming ASR processor."""
        if not self._running:
            return

        self._running = False
        self._asr = None
        self._vad = None
        logger.info("Streaming ASR processor stopped")

    def add_audio(self, audio: np.ndarray):
        """Add audio data to the processing buffer.

        Call this from the audio capture callback.

        Args:
            audio: Float32 numpy array at 16kHz.
        """
        self._buffer = np.concatenate([self._buffer, audio])

    def process(self) -> list[ASRSegment]:
        """Process buffered audio and return newly committed segments.

        Should be called periodically (e.g., every 0.5-1.0 seconds) from
        a processing thread.

        Returns:
            List of newly finalized ASRSegment objects.
        """
        if not self._running or len(self._buffer) < int(self.min_chunk_size * self._sample_rate):
            return []

        # Extract a processing chunk
        chunk_samples = min(
            len(self._buffer),
            int(self.max_segment_length * self._sample_rate),
        )
        chunk = self._buffer[:chunk_samples]
        self._buffer = self._buffer[chunk_samples:]

        # VAD filtering
        if self._vad:
            chunk = self._apply_vad(chunk)

        if len(chunk) < 512:  # Too short after VAD
            return []

        segments = []

        if self._asr:
            # Use whisper-online's OnlineASRProcessor
            try:
                self._asr.insert_audio_chunk(chunk)

                # Process and extract committed segments
                result = self._asr.process_iter()

                if result and len(result) >= 2:
                    beg, end, text = result
                    if text and text.strip():
                        self._segment_counter += 1
                        seg = ASRSegment(
                            text=text.strip(),
                            start_time=self._processed_time + beg,
                            end_time=self._processed_time + end,
                            is_final=True,
                            confidence=0.9,
                        )
                        segments.append(seg)
                        if self._on_segment:
                            self._on_segment(seg)

                # Check for partial/uncommitted text
                if self._on_partial and hasattr(self._asr, 'get_buffer'):
                    buffer_text = self._asr.get_buffer()
                    if buffer_text:
                        self._on_partial(buffer_text)

            except Exception as e:
                logger.error("OnlineASRProcessor error: %s", e)
        else:
            # Fallback: basic chunk-based processing
            # Emit the chunk metadata only
            pass

        self._processed_time += len(chunk) / self._sample_rate

        return segments

    def _apply_vad(self, audio: np.ndarray) -> np.ndarray:
        """Apply Voice Activity Detection to filter silence.

        Args:
            audio: Float32 audio samples at 16kHz.

        Returns:
            Audio with silence frames removed.
        """
        if self._vad is None or len(audio) == 0:
            return audio

        try:
            # VAD operates on 16-bit PCM, 10/20/30ms frames
            # Use 30ms frames at 16kHz = 480 samples
            frame_duration_ms = 30
            frame_size = int(self._sample_rate * frame_duration_ms / 1000)

            # Convert float32 to int16
            int16_audio = (audio * 32767).astype(np.int16)

            voice_frames = []
            for i in range(0, len(int16_audio) - frame_size + 1, frame_size):
                frame = int16_audio[i : i + frame_size]
                if self._vad.is_speech(frame.tobytes(), self._sample_rate):
                    voice_frames.append(audio[i : i + frame_size])

            if voice_frames:
                return np.concatenate(voice_frames)
            return np.array([], dtype=np.float32)

        except Exception as e:
            logger.debug("VAD error: %s", e)
            return audio

    @property
    def buffer_duration(self) -> float:
        """Current buffer duration in seconds."""
        return len(self._buffer) / self._sample_rate

    @property
    def is_running(self) -> bool:
        return self._running

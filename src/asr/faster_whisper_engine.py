"""Faster-Whisper ASR engine implementation.

Uses faster-whisper (CTranslate2 backend) for efficient CPU inference.
"""

import logging
import time
import numpy as np
from typing import Optional

from .engine import ASREngine, ASRSegment

logger = logging.getLogger(__name__)


class FasterWhisperEngine(ASREngine):
    """ASR engine using faster-whisper for offline/batch transcription.

    For streaming use, see StreamingASRProcessor which wraps this with
    the whisper-online OnlineASRProcessor.
    """

    def __init__(
        self,
        model_size: str = "distil-large-v3",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "en",
        beam_size: int = 5,
    ):
        """
        Args:
            model_size: Whisper model size (tiny, base, small, medium, large-v3, turbo).
            device: Device for inference (cpu or cuda).
            compute_type: Quantization type (int8, float16, float32).
            language: Source language code.
            beam_size: Beam size for decoding.
        """
        super().__init__()
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.beam_size = beam_size
        self._model = None
        self._segment_counter = 0
        self._start_time: Optional[float] = None

    @property
    def model(self):
        """Lazy-load the Whisper model."""
        if self._model is None:
            from faster_whisper import WhisperModel

            logger.info(
                "Loading Whisper model: %s (device=%s, compute=%s)",
                self.model_size,
                self.device,
                self.compute_type,
            )
            start = time.perf_counter()

            try:
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    num_workers=2,
                )
            except Exception as e:
                error_msg = str(e)
                if "CERTIFICATE" in error_msg or "SSL" in error_msg or "ConnectError" in error_msg:
                    logger.warning(
                        "SSL certificate error downloading model. "
                        "Disabling SSL verification and retrying..."
                    )
                    self._apply_ssl_workaround()
                    self._model = WhisperModel(
                        self.model_size,
                        device=self.device,
                        compute_type=self.compute_type,
                        num_workers=2,
                    )
                else:
                    raise

            elapsed = time.perf_counter() - start
            logger.info("Model loaded in %.1f seconds", elapsed)

        return self._model

    def start(self):
        """Start the ASR engine and load model."""
        super().start()
        self._segment_counter = 0
        self._start_time = time.perf_counter()
        # Preload the model
        _ = self.model

    def stop(self):
        """Stop the ASR engine."""
        super().stop()
        self._model = None

    def process_audio(self, audio: np.ndarray) -> list[ASRSegment]:
        """Process audio and return recognized segments.

        Args:
            audio: Float32 numpy array at 16kHz.

        Returns:
            List of ASRSegment objects.
        """
        if not self._running or self._model is None:
            return []

        if len(audio) < 512:  # Too short to process
            return []

        segments = []
        try:
            whisper_segments, info = self.model.transcribe(
                audio,
                language=self.language,
                beam_size=self.beam_size,
                vad_filter=False,
                without_timestamps=False,
            )

            for seg in whisper_segments:
                self._segment_counter += 1
                asr_seg = ASRSegment(
                    text=seg.text.strip(),
                    start_time=seg.start,
                    end_time=seg.end,
                    is_final=True,
                    confidence=seg.avg_logprob,
                )
                segments.append(asr_seg)
                self._emit_segment(asr_seg)

        except Exception as e:
            logger.error("ASR processing error: %s", e)

        return segments

    def transcribe_file(self, audio_path: str) -> list[ASRSegment]:
        """Transcribe an audio file (for testing).

        Args:
            audio_path: Path to an audio file.

        Returns:
            List of ASRSegment objects.
        """
        import soundfile as sf

        audio, sr = sf.read(audio_path, dtype="float32")
        if sr != 16000:
            import librosa
            audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)

        if audio.ndim > 1:
            audio = audio.mean(axis=1)

        return self.process_audio(audio.astype(np.float32))

    @staticmethod
    def _apply_ssl_workaround():
        """Patch HTTP libraries to skip SSL verification.

        Modifies httpx, ssl, urllib3, and requests modules in-place
        so that huggingface_hub can download models on systems with
        broken CA bundles.
        """
        import os, ssl
        ssl._create_default_https_context = ssl._create_unverified_context
        os.environ.setdefault("HF_HUB_DISABLE_SSL_VERIFY", "1")

        try:
            import httpx
            _orig_client_init = httpx.Client.__init__
            def _patched_client_init(self, *args, **kwargs):
                kwargs.setdefault("verify", False)
                _orig_client_init(self, *args, **kwargs)
            httpx.Client.__init__ = _patched_client_init

            _orig_async_init = httpx.AsyncClient.__init__
            def _patched_async_init(self, *args, **kwargs):
                kwargs.setdefault("verify", False)
                _orig_async_init(self, *args, **kwargs)
            httpx.AsyncClient.__init__ = _patched_async_init
        except ImportError:
            pass

        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
        try:
            import requests
            requests.packages.urllib3.disable_warnings(
                requests.packages.urllib3.exceptions.InsecureRequestWarning
            )
        except Exception:
            pass

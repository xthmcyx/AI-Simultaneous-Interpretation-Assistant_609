"""Edge TTS engine implementation.

Uses Microsoft Edge's free TTS service for natural Chinese voice output.
Runs asynchronously and streams audio for low-latency playback.
"""

import asyncio
import io
import logging
import tempfile
import threading
import subprocess
import os
from typing import Optional

from .engine import TTSEngine

logger = logging.getLogger(__name__)

# Default Chinese voices (female, natural-sounding)
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"

# Rate and volume format for edge-tts
DEFAULT_RATE = "+10%"
DEFAULT_VOLUME = "+0%"


class EdgeTTSEngine(TTSEngine):
    """TTS engine using Microsoft Edge TTS (free, high-quality Chinese voices)."""

    def __init__(
        self,
        voice: str = DEFAULT_VOICE,
        rate: str = DEFAULT_RATE,
        volume: str = DEFAULT_VOLUME,
    ):
        """
        Args:
            voice: TTS voice name (e.g., 'zh-CN-XiaoxiaoNeural').
            rate: Speech rate modifier (e.g., '+10%', '-5%').
            volume: Volume modifier (e.g., '+0%', '-20%').
        """
        super().__init__()
        self.voice = voice
        self.rate = rate
        self.volume = volume
        self._current_process: Optional[subprocess.Popen] = None

    async def speak(self, text: str):
        """Speak text using edge-tts.

        Downloads audio to a temp file and plays it via system audio.
        """
        if not text.strip():
            return

        self._running = True

        try:
            import edge_tts

            communicate = edge_tts.Communicate(
                text=text,
                voice=self.voice,
                rate=self.rate,
                volume=self.volume,
            )

            # Stream audio to a temp file
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp_file:
                tmp_path = tmp_file.name

            await communicate.save(tmp_path)

            # Play the audio file
            if self._running:
                if self._on_start:
                    self._on_start(text)

                await self._play_audio(tmp_path)

            # Cleanup
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        except ImportError:
            logger.warning("edge-tts not installed. Install with: pip install edge-tts")
        except Exception as e:
            logger.error("TTS error: %s", e)
        finally:
            self._running = False
            if self._on_complete:
                self._on_complete()

    async def _play_audio(self, file_path: str):
        """Play an audio file using a background subprocess (non-blocking)."""
        try:
            if os.name == "nt":
                # Windows: use PowerShell to play
                self._current_process = subprocess.Popen(
                    [
                        "powershell",
                        "-c",
                        f'(New-Object Media.SoundPlayer "{file_path}").PlaySync()',
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                # Linux/Mac: use ffplay or aplay
                self._current_process = subprocess.Popen(
                    ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", file_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

            # Wait for playback to complete (with timeout)
            self._current_process.wait(timeout=30)

        except subprocess.TimeoutExpired:
            self._current_process.kill()
        except Exception as e:
            logger.debug("Audio playback error: %s", e)

    def stop(self):
        """Stop current speech playback."""
        self._running = False
        if self._current_process:
            try:
                self._current_process.kill()
            except Exception:
                pass
            self._current_process = None

    async def list_voices(self) -> list[dict]:
        """List available Edge TTS voices."""
        try:
            import edge_tts

            voices = await edge_tts.list_voices()
            return [
                {
                    "name": v["Name"],
                    "short_name": v["ShortName"],
                    "gender": v.get("Gender", "Unknown"),
                    "locale": v.get("Locale", ""),
                }
                for v in voices
            ]
        except Exception as e:
            logger.error("Failed to list voices: %s", e)
            return []

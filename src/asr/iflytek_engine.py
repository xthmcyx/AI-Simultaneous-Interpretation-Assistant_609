"""iFlytek IAT (Voice Dictation) WebSocket engine.

Real-time streaming speech recognition via iFlytek's IAT WebSocket API.
Uses HMAC-SHA256 authentication and streams audio in 40ms int16 PCM frames.

Requires: websocket-client>=1.8.0
Credentials: App ID, API Key, API Secret from https://console.xfyun.cn/
"""

import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from collections import deque
from datetime import datetime
from email.utils import formatdate
from typing import Optional, Callable
from urllib.parse import urlencode

import numpy as np

from .engine import ASREngine, ASRSegment

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────
DEFAULT_WS_URL = "wss://ws-api.xfyun.cn/v2/iat"
IAT_HOST = "ws-api.xfyun.cn"
IAT_PATH = "/v2/iat"
FRAME_SIZE_SAMPLES = 640       # 40ms at 16kHz
FRAME_SIZE_BYTES = 1280        # 640 samples × 2 bytes (int16)
SAMPLE_RATE = 16000
MAX_BUFFER_BYTES = 30 * SAMPLE_RATE * 2  # 30s of int16 audio = 960 KB
SESSION_MAX_SECONDS = 280      # Reconnect 20s before the 5-min server limit
RECONNECT_MAX_DELAY = 30.0     # Max exponential backoff (seconds)
RECONNECT_MAX_RETRIES = 5      # Max consecutive reconnect attempts


# ── Auth helper ───────────────────────────────────────────────────────

def _generate_iat_auth(api_key: str, api_secret: str) -> dict:
    """Generate IAT WebSocket URL authentication parameters.

    Uses the iFlytek IAT HMAC-SHA256 signature scheme:
      1. Generate RFC 1123 date string (GMT)
      2. signature_origin = "host: ws-api.xfyun.cn\ndate: {date}\nGET /v2/iat HTTP/1.1"
      3. signature = Base64(HmacSHA256(signature_origin, api_secret))
      4. authorization = Base64(api_key="{key}", algorithm="hmac-sha256",
                              headers="host date request-line", signature="{sig}")
      5. Return URL query params {authorization, date, host}.

    Returns:
        Dict with keys: authorization, date, host.
    """
    # Step 1: RFC 1123 date
    rfc1123_date = formatdate(timeval=None, localtime=False, usegmt=True)

    # Step 2: Build signature origin string
    signature_origin = (
        f"host: {IAT_HOST}\n"
        f"date: {rfc1123_date}\n"
        f"GET {IAT_PATH} HTTP/1.1"
    )

    # Step 3: HMAC-SHA256 with api_secret, then Base64
    signature_sha = hmac.new(
        api_secret.encode("utf-8"),
        signature_origin.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    signature = base64.b64encode(signature_sha).decode("utf-8")

    # Step 4: Build authorization string and Base64-encode it
    authorization_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    authorization = base64.b64encode(
        authorization_origin.encode("utf-8")
    ).decode("utf-8")

    # Step 5: Return URL query parameters
    return {
        "authorization": authorization,
        "date": rfc1123_date,
        "host": IAT_HOST,
    }


# ── Engine ────────────────────────────────────────────────────────────

class IFlytekRTASREngine(ASREngine):
    """Streaming ASR engine using iFlytek IAT (Voice Dictation) WebSocket API.

    Connects to iFlytek's IAT WebSocket endpoint, streams audio in
    40ms int16 PCM frames, and receives recognition results asynchronously.

    Follows the same interface as StreamingASRProcessor so the orchestrator
    wiring is a drop-in replacement:
      - feed_audio(audio: np.ndarray)   – push float32 audio
      - collect_results()               – pull finalized ASRSegments
      - set_segment_callback()          – real-time segment callback
      - set_partial_callback()          – intermediate result callback

    Public API (for orchestrator):
      start() / stop() / feed_audio() / collect_results()
    """

    def __init__(
        self,
        app_id: str = "",
        api_key: str = "",
        api_secret: str = "",
        language: str = "en_us",
        ws_url: str = DEFAULT_WS_URL,
    ):
        super().__init__()
        self._app_id = app_id
        self._api_key = api_key
        self._api_secret = api_secret
        self._language = language
        self._ws_url = ws_url

        # VAD end-of-sentence silence (ms). Lower = finalize sentences sooner so
        # translation fires per sentence. Driven by the low-latency toggle
        # (asr.low_latency_mode); asr.iflytek.vad_eos overrides it explicitly.
        try:
            from ..config import config as _cfg
            low_latency = str(_cfg.get("asr.low_latency_mode", True)).lower() == "true"
            self._vad_eos = int(_cfg.get("asr.iflytek.vad_eos", 1200 if low_latency else 2500))
        except Exception:
            self._vad_eos = 1200

        # Internal state
        self._ws = None
        self._ws_thread: Optional[threading.Thread] = None
        self._results: deque[ASRSegment] = deque()
        self._results_lock = threading.Lock()
        self._partial_text: str = ""
        self._partial_lock = threading.Lock()
        self._session_start: float = 0.0
        self._first_frame_in_session: bool = True
        self._audio_buffer: deque = deque()  # accumulated audio for sending
        self._audio_lock = threading.Lock()
        self._stop_requested: bool = False
        self._connected: bool = False
        self._connect_cond = threading.Condition()

        # Reconnect state
        self._reconnect_attempts: int = 0
        self._reconnect_lock = threading.Lock()

        # Connection state guard (protects _connected reads/writes across threads)
        self._connect_lock = threading.Lock()

        # Signal used to indicate the first connection is ready (or failed)
        self._connect_ready: Optional[threading.Event] = None

        # Error callback
        self._on_error: Optional[Callable[[str], None]] = None

        # Accumulate intermediate words for building final text
        self._accumulated_text: str = ""
        self._accumulate_lock = threading.Lock()

    # ── Callback registration ──────────────────────────────────────

    def set_error_callback(self, callback: Callable[[str], None]):
        """Set a callback for non-fatal errors (e.g. reconnect events)."""
        self._on_error = callback

    def apply_low_latency(self, enabled: bool):
        """Switch the VAD end-of-sentence silence preset.

        Note: vad_eos is sent in the per-session first frame, so this takes
        effect on the next session (reconnect), not the current one.
        """
        self._vad_eos = 1200 if enabled else 2500
        logger.info("iFlytek low-latency mode %s (vad_eos=%dms, applies next session)",
                    "ON" if enabled else "OFF", self._vad_eos)

    # ── Lifecycle ──────────────────────────────────────────────────

    def start(self):
        """Start the iFlytek WebSocket connection in a background thread."""
        if self._running:
            return

        logger.info("Starting iFlytek IAT engine (language=%s)", self._language)
        self._running = True
        self._stop_requested = False
        self._first_frame_in_session = True
        self._set_connected(False)
        self._reconnect_attempts = 0
        with self._results_lock:
            self._results.clear()
        with self._partial_lock:
            self._partial_text = ""
        with self._accumulate_lock:
            self._accumulated_text = ""
        with self._audio_lock:
            self._audio_buffer.clear()

        # Wait for the connection to be established before returning
        start_event = threading.Event()
        self._connect_ready = start_event

        self._ws_thread = threading.Thread(
            target=self._connect, args=(start_event,), daemon=True, name="iflytek-iat"
        )
        self._ws_thread.start()

        # Block until connected (or failed) with a timeout
        if not start_event.wait(timeout=10.0):
            logger.warning("WebSocket connect timed out after 10s")
        if not self._is_connected_safe():
            logger.warning("WebSocket not connected after start() — audio will be buffered")

        logger.info("iFlytek IAT engine started")

    def stop(self):
        """Gracefully close the WebSocket connection."""
        if not self._running:
            return

        logger.info("Stopping iFlytek IAT engine...")
        self._running = False
        self._stop_requested = True

        # Send end-of-session frame
        self._send_last_frame()

        # Close WebSocket
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None

        self._set_connected(False)

        if self._ws_thread and self._ws_thread.is_alive():
            self._ws_thread.join(timeout=3.0)

        logger.info("iFlytek IAT engine stopped")

    # ── Audio input (called from ASR feeder thread) ────────────────

    def process_audio(self, audio: np.ndarray) -> list[ASRSegment]:
        """Process an audio chunk (ASREngine ABC compatibility).

        Delegates to feed_audio + collect_results for backward
        compatibility. The pipeline orchestrator uses feed_audio()
        directly, but tests and simple consumers may call this.

        Args:
            audio: Float32 numpy array at 16kHz, values in [-1.0, 1.0].

        Returns:
            List of finalized ASRSegment objects.
        """
        self.feed_audio(audio)
        return self.collect_results()

    def feed_audio(self, audio: np.ndarray):
        """Feed float32 audio samples to the engine.

        Audio is buffered and sent to iFlytek in 40ms int16 PCM frames.
        Called from the ASR feeder thread (non-blocking).

        Args:
            audio: Float32 numpy array at 16kHz, values in [-1.0, 1.0].
        """
        if len(audio) == 0:
            return

        # Convert float32[-1,1] → int16
        int16_data = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)

        with self._audio_lock:
            self._audio_buffer.append(int16_data.tobytes())

            # Enforce max buffer — discard oldest chunks on overflow
            total = sum(len(b) for b in self._audio_buffer)
            while total > MAX_BUFFER_BYTES and self._audio_buffer:
                dropped = self._audio_buffer.popleft()
                total -= len(dropped)

        # Send buffered audio frames if connected and flush if needed
        if self._is_connected_safe() and self._ws:
            self._flush_audio_buffer()
            self._check_session_expiry()

    # ── Result collection (called from ASR feeder thread) ──────────

    def collect_results(self) -> list[ASRSegment]:
        """Return any completed ASR segments (non-blocking).

        Returns:
            List of finalized ASRSegment objects. Empty list if none ready.
        """
        with self._results_lock:
            if not self._results:
                return []
            segments = list(self._results)
            self._results.clear()
            return segments

    # ── WebSocket connection ───────────────────────────────────────

    def _is_connected_safe(self) -> bool:
        """Thread-safe check of connection status."""
        with self._connect_lock:
            return self._connected

    def _set_connected(self, value: bool):
        """Thread-safe setter for connection status."""
        with self._connect_lock:
            self._connected = value

    def _connect(self, start_event: threading.Event):
        """Establish a WebSocket connection to iFlytek IAT.

        Sets start_event when either connected or failed.
        """
        import websocket

        try:
            # Build auth URL
            auth_params = _generate_iat_auth(self._api_key, self._api_secret)
            ws_url = self._ws_url + "?" + urlencode(auth_params)

            logger.debug("Connecting to iFlytek IAT WebSocket: %s?...", self._ws_url)
            self._ws = websocket.WebSocketApp(
                ws_url,
                on_open=self._on_open,
                on_message=self._on_message,
                on_error=self._on_ws_error,
                on_close=self._on_close,
            )

            # Run the WebSocket event loop in this thread
            # The websocket-client library blocks on run_forever()
            self._session_start = time.perf_counter()
            self._ws.run_forever(
                ping_interval=30,
                ping_timeout=10,
            )
        except Exception as e:
            logger.error("WebSocket connect failed: %s", e)
            start_event.set()  # Unblock the caller on failure

    def _on_open(self, ws):
        """WebSocket opened — ready to stream audio."""
        logger.info("iFlytek IAT WebSocket connected")
        self._set_connected(True)
        self._session_start = time.perf_counter()
        self._first_frame_in_session = True

        # Signal that the connection is ready
        if self._connect_ready:
            self._connect_ready.set()

        with self._reconnect_lock:
            self._reconnect_attempts = 0

        # Reset accumulated text on new session
        with self._accumulate_lock:
            self._accumulated_text = ""

        # Flush any buffered audio
        self._flush_audio_buffer()

    def _parse_iat_result(self, data_obj: dict) -> str:
        """Extract the recognized text from IAT's word-level JSON.

        IAT returns results as: data.result.ws[].cw[].w
        We join words with conditional spacing for punctuation.
        """
        if not data_obj or not isinstance(data_obj, dict):
            return ""

        result_block = data_obj.get("result")
        if not result_block or not isinstance(result_block, dict):
            return ""

        ws_list = result_block.get("ws", [])
        if not ws_list:
            return ""

        words = []
        for ws_item in ws_list:
            cw_list = ws_item.get("cw", [])
            for cw in cw_list:
                w = cw.get("w", "")
                if w:
                    words.append(w)

        if not words:
            return ""

        # Join words: add space between words except when adjacent to punctuation
        text = ""
        for i, w in enumerate(words):
            if i == 0:
                text += w
            elif w in (",", ".", "?", "!", "，", "。", "？", "！", ":", "：", ";", "；"):
                text += w
            elif text and text[-1] in (",", ".", "?", "!", "，", "。", "？", "！"):
                text += " " + w
            else:
                text += " " + w
        return text

    def _on_message(self, ws, message: str):
        """Parse recognition result from iFlytek IAT."""
        try:
            result = json.loads(message)
        except json.JSONDecodeError:
            logger.debug("Non-JSON WebSocket message: %s", message[:200])
            return

        code = result.get("code", -1)
        sid = result.get("sid", "")

        if code != 0:
            error_msg = result.get("message", result.get("desc", "unknown error"))
            logger.error("iFlytek IAT error (code=%s, sid=%s): %s", code, sid, error_msg)
            if self._on_error:
                self._on_error(f"iFlytek error {code}: {error_msg}")
            return

        # Parse the data block
        data = result.get("data")
        if not data or not isinstance(data, dict):
            return

        # data.status: 0=first frame ack, 1=intermediate, 2=final
        status = data.get("status", -1)

        if status == 0:
            # First frame acknowledged — session ready
            logger.info("iFlytek IAT session started (sid=%s)", sid)

        elif status == 1:
            # Intermediate result — emit partial text
            text = self._parse_iat_result(data)
            if text:
                with self._partial_lock:
                    self._partial_text = text
                self._emit_partial(text)

        elif status == 2:
            # Final result — emit segment
            text = self._parse_iat_result(data)
            if text:
                elapsed = time.perf_counter() - self._session_start
                seg = ASRSegment(
                    text=text,
                    start_time=max(0, elapsed - 2.0),  # rough estimate
                    end_time=elapsed,
                    is_final=True,
                    confidence=0.9,
                )
                with self._results_lock:
                    self._results.append(seg)
                self._emit_segment(seg)
                logger.debug("Final ASR: %s", text[:80])

                # Also update partial to reflect final text
                with self._partial_lock:
                    self._partial_text = text
            # Note: IAT sends status=2 for the end-of-session — this is normal close

    def _on_ws_error(self, ws, error):
        """Handle WebSocket transport errors."""
        logger.error("iFlytek WebSocket error: %s", error)
        self._set_connected(False)
        if self._on_error:
            self._on_error(f"WebSocket error: {error}")

    def _on_close(self, ws, close_status_code, close_msg):
        """Handle WebSocket close — attempt reconnect if still running."""
        logger.info(
            "iFlytek IAT WebSocket closed (code=%s, msg=%s)",
            close_status_code, close_msg,
        )
        self._set_connected(False)
        self._first_frame_in_session = True

        # Guard: only reconnect if not deliberately stopped
        if self._stop_requested:
            logger.info("iFlytek IAT WebSocket closed by request — not reconnecting")
            return

        if self._running:
            self._attempt_reconnect()

    def _attempt_reconnect(self):
        """Attempt reconnection with exponential backoff."""
        with self._reconnect_lock:
            self._reconnect_attempts += 1
            attempt = self._reconnect_attempts

        if attempt > RECONNECT_MAX_RETRIES:
            msg = f"iFlytek reconnect failed after {RECONNECT_MAX_RETRIES} attempts"
            logger.error(msg)
            if self._on_error:
                self._on_error(msg)
            return

        delay = min(2 ** (attempt - 1), RECONNECT_MAX_DELAY)
        logger.info("Reconnecting in %.1fs (attempt %d/%d)...", delay, attempt, RECONNECT_MAX_RETRIES)

        time.sleep(delay)

        if self._running and not self._stop_requested:
            self._connect_inline()

    def _connect_inline(self):
        """Establish a new WebSocket connection (called from _on_close context)."""
        import websocket
        from urllib.parse import urlencode

        try:
            auth_params = _generate_iat_auth(self._api_key, self._api_secret)
            ws_url = self._ws_url + "?" + urlencode(auth_params)

            logger.info("Reconnecting to iFlytek IAT WebSocket...")
            self._ws = websocket.WebSocketApp(
                ws_url,
                on_open=self._on_open,
                on_message=self._on_message,
                on_error=self._on_ws_error,
                on_close=self._on_close,
            )
            self._session_start = time.perf_counter()
            self._ws.run_forever(ping_interval=30, ping_timeout=10)
        except Exception as e:
            logger.error("Reconnect failed: %s", e)
            # Will trigger _on_close again which calls _attempt_reconnect

    # ── Audio sending ──────────────────────────────────────────────

    def _flush_audio_buffer(self):
        """Send all buffered audio as WebSocket frames."""
        frames_sent = 0
        with self._audio_lock:
            while self._audio_buffer:
                data = self._audio_buffer.popleft()
                frames_sent += self._send_audio_frame(data)
        if frames_sent:
            logger.debug("Sent %d audio frames", frames_sent)

    def _send_audio_frame(self, pcm_bytes: bytes) -> int:
        """Send one chunk of int16 PCM audio as one or more 40ms frames.

        Returns number of frames sent.
        """
        if not self._ws or not self._is_connected_safe():
            return 0

        frames_sent = 0
        offset = 0
        while offset < len(pcm_bytes):
            chunk = pcm_bytes[offset : offset + FRAME_SIZE_BYTES]
            offset += FRAME_SIZE_BYTES

            if len(chunk) < FRAME_SIZE_BYTES:
                # Pad the last frame with silence
                chunk = chunk + b"\x00" * (FRAME_SIZE_BYTES - len(chunk))

            b64_audio = base64.b64encode(chunk).decode("utf-8")

            if self._first_frame_in_session:
                # IAT first frame: includes common + business params
                frame = json.dumps({
                    "common": {
                        "app_id": self._app_id,
                    },
                    "business": {
                        "language": self._language,
                        "domain": "iat",
                        "accent": "mandarin",
                        "ptt": 1,           # enable punctuation
                        "vad_eos": self._vad_eos,  # VAD end-of-sentence silence (ms)
                    },
                    "data": {
                        "status": 0,         # 0 = first frame
                        "format": "audio/L16;rate=16000",
                        "encoding": "raw",
                        "audio": b64_audio,
                    },
                })
                self._first_frame_in_session = False
            else:
                # Continuation frame (status 1)
                frame = json.dumps({
                    "data": {
                        "status": 1,         # 1 = continuing
                        "format": "audio/L16;rate=16000",
                        "encoding": "raw",
                        "audio": b64_audio,
                    },
                })

            try:
                self._ws.send(frame)
                frames_sent += 1
            except Exception as e:
                logger.error("WebSocket send failed: %s", e)
                self._set_connected(False)
                return frames_sent

        return frames_sent

    def _send_last_frame(self):
        """Send the end-of-session frame (status=2)."""
        if not self._ws or not self._is_connected_safe():
            return

        silence = base64.b64encode(b"\x00" * FRAME_SIZE_BYTES).decode("utf-8")
        frame = json.dumps({
            "data": {
                "status": 2,         # 2 = end of session
                "format": "audio/L16;rate=16000",
                "encoding": "raw",
                "audio": silence,
            },
        })
        try:
            self._ws.send(frame)
            logger.debug("Sent end-of-session frame")
        except Exception as e:
            logger.debug("Failed to send last frame (already closed?): %s", e)

    # ── Session management ─────────────────────────────────────────

    def _check_session_expiry(self):
        """Check if the current session is nearing the 5-minute limit.

        Called periodically. Returns True if a reconnect was initiated.
        """
        if not self._is_connected_safe():
            return False

        elapsed = time.perf_counter() - self._session_start
        if elapsed > SESSION_MAX_SECONDS:
            logger.info(
                "Session age %.0fs exceeds %ds limit — initiating reconnect",
                elapsed, SESSION_MAX_SECONDS,
            )
            # Send end frame, then reconnect
            self._send_last_frame()
            self._first_frame_in_session = True
            if self._ws:
                try:
                    self._ws.close()
                except Exception:
                    pass
                self._ws = None
            self._set_connected(False)
            self._attempt_reconnect()
            return True
        return False

    # ── Properties ─────────────────────────────────────────────────

    @property
    def buffer_duration(self) -> float:
        """Approximate buffered audio duration in seconds."""
        with self._audio_lock:
            total_bytes = sum(len(b) for b in self._audio_buffer)
        return total_bytes / (SAMPLE_RATE * 2)  # 2 bytes per sample

    @property
    def is_connected(self) -> bool:
        return self._is_connected_safe()

    @property
    def current_partial(self) -> str:
        """Current intermediate (unfinalized) recognition text."""
        with self._partial_lock:
            return self._partial_text

"""Main application window.

Top toolbar → action buttons → live text → status bar.
Also manages the subtitle overlay and system tray.
"""

import logging
import subprocess

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QSystemTrayIcon, QMenu, QMessageBox,
    QApplication, QLabel, QFrame,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon, QAction, QKeySequence, QShortcut, QPixmap, QPainter, QColor, QFont

from .control_panel import ControlPanel
from .subtitle_overlay import SubtitleOverlay
from .settings_dialog import SettingsDialog
from .workers import PipelineWorker, StatusPollingWorker
from .styles import get_main_stylesheet, get_theme, make_card

from ..pipeline.orchestrator import PipelineState
from ..audio.capture import AudioSource
from ..correction.segment_store import Segment
from ..correction.merger import CorrectionEvent
from ..config import config

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Main application window for AI-SIA."""

    def __init__(self):
        super().__init__()

        self.setWindowTitle("AI 同声传译助手")
        self.setMinimumSize(700, 480)
        self.resize(780, 550)

        self._is_dark = config.get("gui.theme", "dark") == "dark"
        self._pipeline_worker: PipelineWorker = None
        self._status_poller: StatusPollingWorker = None
        self._overlay: SubtitleOverlay = None
        self._overlay_visible = True
        self._current_en = ""
        self._current_zh = ""
        self.tray_icon = None        # set in _setup_tray if a tray is available
        self._tearing_down = False   # re-entrancy guard for worker teardown

        self._setup_ui()
        self._setup_shortcuts()
        self._setup_tray()
        self._detect_devices()
        self._apply_theme()

    # ── Layout ────────────────────────────────────────────────

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # ═══════════════════════════════════════════════════
        # SECTION 0 — Toolbar (top)
        # ═══════════════════════════════════════════════════
        self.control_panel = ControlPanel()
        self._connect_control_signals()
        root.addWidget(self.control_panel)

        t = get_theme(self._is_dark)

        # ═══════════════════════════════════════════════════
        # SECTION 1 — Live subtitle card (EN → ZH)
        # ═══════════════════════════════════════════════════
        self.en_label = QLabel("")
        self.en_label.setWordWrap(True)
        self.en_label.setStyleSheet(f"""
            QLabel {{
                color: {t['text_secondary']};
                font-size: 18px;
                font-style: italic;
                border: none;
                background: transparent;
            }}
        """)
        self.en_label.setMinimumHeight(30)

        self.zh_label = QLabel("点击 ▶ 开始翻译...")
        self.zh_label.setWordWrap(True)
        self.zh_label.setStyleSheet(f"""
            QLabel {{
                color: {t['text_primary']};
                font-size: 24px;
                font-weight: bold;
                border: none;
                background: transparent;
            }}
        """)
        self.zh_label.setMinimumHeight(40)

        subtitle_card = make_card(self._is_dark)
        subtitle_cv = QVBoxLayout(subtitle_card)
        subtitle_cv.setContentsMargins(18, 14, 18, 14)
        subtitle_cv.setSpacing(6)
        subtitle_cv.addWidget(self.en_label)
        subtitle_cv.addWidget(self.zh_label)
        subtitle_cv.addStretch(1)
        root.addWidget(subtitle_card, 1)

    def _connect_control_signals(self):
        cp = self.control_panel
        cp.start_clicked.connect(self._on_start)
        cp.stop_clicked.connect(self._on_stop)
        cp.pause_clicked.connect(self._on_pause)
        cp.resume_clicked.connect(self._on_resume)
        cp.settings_clicked.connect(self._on_settings)
        cp.tts_toggled.connect(self._on_tts_toggle)
        cp.correction_toggled.connect(self._on_correction_toggle)
        cp.low_latency_toggled.connect(self._on_low_latency_toggle)
        # Reflect the persisted low-latency setting on the button at startup.
        cp.low_latency_btn.setChecked(
            str(config.get("asr.low_latency_mode", True)).lower() == "true"
        )
        cp.source_changed.connect(self._on_source_change)
        cp.input_device_changed.connect(self._on_input_device_changed)
        cp.output_device_changed.connect(self._on_output_device_changed)
        cp.quit_clicked.connect(self._quit_app)

    # ── Shortcuts ─────────────────────────────────────────────

    def _setup_shortcuts(self):
        toggle_overlay = QShortcut(
            QKeySequence(config.get("gui.hotkeys.toggle_overlay", "Ctrl+Shift+H")),
            self,
        )
        toggle_overlay.activated.connect(self._toggle_overlay)

        toggle_tts = QShortcut(
            QKeySequence(config.get("gui.hotkeys.toggle_tts", "Ctrl+Shift+T")),
            self,
        )
        toggle_tts.activated.connect(
            lambda: self._on_tts_toggle(not self.control_panel.tts_btn.isChecked())
        )

        pause_resume = QShortcut(
            QKeySequence(config.get("gui.hotkeys.pause_resume", "Ctrl+Shift+P")),
            self,
        )
        pause_resume.activated.connect(self._on_pause)

        toggle_low_latency = QShortcut(
            QKeySequence(config.get("gui.hotkeys.toggle_low_latency", "Ctrl+Shift+L")),
            self,
        )
        toggle_low_latency.activated.connect(
            lambda: self._on_low_latency_toggle(
                not self.control_panel.low_latency_btn.isChecked()
            )
        )

    # ── System Tray ───────────────────────────────────────────

    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setToolTip("AI 同声传译助手")

        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(get_theme(self._is_dark)["accent"]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(4, 4, 24, 24)
        painter.setPen(QColor("white"))
        painter.setFont(QFont("Arial", 12, QFont.Weight.Bold))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "译")
        painter.end()
        self.tray_icon.setIcon(QIcon(pixmap))

        tray_menu = QMenu()
        show_action = QAction("显示窗口", self)
        show_action.triggered.connect(self.show)
        tray_menu.addAction(show_action)
        overlay_action = QAction("切换字幕", self)
        overlay_action.triggered.connect(self._toggle_overlay)
        tray_menu.addAction(overlay_action)
        tray_menu.addSeparator()
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self._quit_app)
        tray_menu.addAction(quit_action)
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()

    def _apply_theme(self):
        self.setStyleSheet(get_main_stylesheet(self._is_dark))

    # ── Pipeline Lifecycle ────────────────────────────────────

    def _on_start(self, source: AudioSource):
        if not any([
            config.openai_api_key,
            config.anthropic_api_key,
            config.deepseek_api_key,
            config.zhipu_api_key,
        ]):
            QMessageBox.warning(
                self, "需要 API Key",
                "请先在设置中配置 API Key。\nPlease configure an API key in Settings first.",
            )
            self._on_settings()
            return

        self.zh_label.setText("启动中...")

        self._pipeline_worker = PipelineWorker()
        self._pipeline_worker.set_source(source)
        self._pipeline_worker.state_changed.connect(self._on_state_changed)
        self._pipeline_worker.segment_received.connect(self._on_segment_received)
        self._pipeline_worker.partial_en.connect(self._on_partial_en)
        self._pipeline_worker.partial_zh.connect(self._on_partial_zh)
        self._pipeline_worker.correction_applied.connect(self._on_correction)
        self._pipeline_worker.error_occurred.connect(self._on_error)
        self._pipeline_worker.status_update.connect(self._on_status_update)
        self._pipeline_worker.start()

        self._status_poller = StatusPollingWorker(self._pipeline_worker.orchestrator)
        self._status_poller.status_ready.connect(self._on_poll_status)
        self._status_poller.start()

        self._show_overlay()
        self.control_panel.set_state(PipelineState.STARTING)

    def _teardown_workers(self):
        """Stop and JOIN the pipeline + poller QThreads.

        Threads must be fully finished before their QThread objects are
        destroyed, otherwise Qt aborts the process with
        "QThread: Destroyed while thread is still running" (SIGABRT).
        Idempotent and re-entrancy-safe.
        """
        if self._tearing_down:
            return
        self._tearing_down = True
        try:
            # Stop the poller first — it reads from the orchestrator.
            if self._status_poller:
                self._status_poller.stop()
                self._status_poller.wait(2000)
                self._status_poller = None
            if self._pipeline_worker:
                self._pipeline_worker.stop_pipeline()
                self._pipeline_worker.wait(3000)
                self._pipeline_worker = None
        finally:
            self._tearing_down = False

    def _on_stop(self):
        self._teardown_workers()
        if self._overlay:
            self._overlay.hide()
        self.control_panel.set_state(PipelineState.STOPPED)
        self.zh_label.setText("已停止")
        self.en_label.setText("")

    def _on_pause(self):
        if not self._pipeline_worker:
            return
        if self._pipeline_worker.orchestrator.state == PipelineState.PAUSED:
            self._pipeline_worker.resume_pipeline()
        else:
            self._pipeline_worker.pause_pipeline()

    def _on_resume(self):
        if self._pipeline_worker:
            self._pipeline_worker.resume_pipeline()

    def _on_state_changed(self, state_str: str):
        state = PipelineState(state_str)
        # A failed start leaves the poller thread spinning — clean it up so
        # the process can exit without aborting on a still-running QThread.
        if state == PipelineState.ERROR:
            self._teardown_workers()
            self.control_panel.set_state(PipelineState.STOPPED)
            return
        self.control_panel.set_state(state)

    # ── Segments ──────────────────────────────────────────────

    def _on_segment_received(self, segment: Segment):
        self._current_en = segment.en_text
        self._current_zh = segment.zh_text
        self.en_label.setText(segment.en_text)
        self.zh_label.setText(segment.zh_text)
        if self._overlay and self._overlay.isVisible():
            self._overlay.set_texts(segment.en_text, segment.zh_text)

    def _on_partial_en(self, text: str):
        if self._overlay and self._overlay.isVisible():
            self._overlay.set_partial_en(text)
        if text:
            self.control_panel.live_text_edit.setPlainText(text)
            cursor = self.control_panel.live_text_edit.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.control_panel.live_text_edit.setTextCursor(cursor)

    def _on_partial_zh(self, text: str):
        if self._overlay and self._overlay.isVisible():
            self._overlay.set_partial_zh(text)

    def _on_correction(self, event: CorrectionEvent):
        if self._overlay and self._overlay.isVisible():
            self._overlay.flash_correction()
        if event.field == "zh_text":
            self._current_zh = event.new_text
            self.zh_label.setText(event.new_text)
        elif event.field == "en_text":
            self._current_en = event.new_text
            self.en_label.setText(event.new_text)

    # ── Error & Status ────────────────────────────────────────

    def _on_error(self, error_msg: str):
        logger.error("Pipeline error: %s", error_msg)
        self.zh_label.setText(f"错误: {error_msg[:80]}")

    def _on_status_update(self, status: dict):
        level = status.get("audio_level", 0)
        self.control_panel.audio_level_bar.setValue(level)
        self.control_panel.audio_level_label.setText(f"{level}%")
        segments = status.get("segments_processed", 0)
        corrections = status.get("corrections_applied", 0)
        # Show audio diagnostic in stats when level is zero (Windows troubleshooting)
        stats = f"已翻译 {segments} 条 | 已修正 {corrections} 次"
        if level == 0:
            diag = status.get("audio_diagnostic", "")
            chunks = status.get("audio_chunks", 0)
            if chunks > 0:
                # Stream is active but delivering silence — show why
                stats = f"差分0电平(已收{chunks}帧) — {diag}"
            else:
                # Stream hasn't started yet
                stats = f"差分电平0 — {diag}"
        self.control_panel.stats_label.setText(stats)

    def _on_poll_status(self, status: dict):
        self._on_status_update(status)

    # ── Overlay ───────────────────────────────────────────────

    def _show_overlay(self):
        if not self._overlay:
            self._overlay = SubtitleOverlay(
                is_dark=self._is_dark,
                opacity=config.get("gui.overlay_opacity", 0.85),
                font_size=config.get("gui.overlay_font_size", 18),
                position=config.get("gui.overlay_position", "bottom"),
            )
            self._overlay.closed.connect(self._on_overlay_closed)
        self._overlay.show()
        self._overlay_visible = True
        self.control_panel.overlay_btn.setChecked(True)

    def _toggle_overlay(self):
        if not self._overlay or not self._overlay.isVisible():
            self._show_overlay()
        else:
            self._overlay.hide()
            self._overlay_visible = False
            self.control_panel.overlay_btn.setChecked(False)

    def _on_overlay_closed(self):
        self._overlay_visible = False
        self.control_panel.overlay_btn.setChecked(False)

    # ── Toggles ───────────────────────────────────────────────

    def _on_settings(self):
        dialog = SettingsDialog(self)
        dialog.exec()

    def _on_tts_toggle(self, enabled: bool):
        if self._pipeline_worker:
            self._pipeline_worker.toggle_tts()
        self.control_panel.tts_btn.setChecked(enabled)

    def _on_correction_toggle(self, enabled: bool):
        if self._pipeline_worker:
            self._pipeline_worker.toggle_correction()
        self.control_panel.correction_btn.setChecked(enabled)

    def _on_low_latency_toggle(self, enabled: bool):
        """Toggle low-latency endpointing: live on a running pipeline + persisted."""
        self.control_panel.low_latency_btn.setChecked(enabled)
        # Apply live to a running pipeline (Whisper takes effect immediately).
        if self._pipeline_worker:
            self._pipeline_worker.set_low_latency(enabled)
        # Persist so it survives restart and is picked up at next pipeline start.
        config._config.setdefault("asr", {})["low_latency_mode"] = enabled
        self._persist_low_latency(enabled)
        label = "低延迟模式：开（说一句翻一句）" if enabled else "低延迟模式：关（更稳更准）"
        self.control_panel.status_label.setText(label)

    def _persist_low_latency(self, enabled: bool):
        """Write asr.low_latency_mode to the user config file."""
        import yaml
        from pathlib import Path
        user_path = Path.home() / ".ai_sia_config.yaml"
        data = {}
        if user_path.exists():
            try:
                with open(user_path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
            except Exception:
                pass
        data.setdefault("asr", {})["low_latency_mode"] = enabled
        try:
            with open(user_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(data, f, allow_unicode=True, default_flow_style=False)
        except Exception as e:
            logger.warning("Could not persist low-latency setting: %s", e)

    def _on_source_change(self, source: AudioSource):
        if self._pipeline_worker:
            self._pipeline_worker.set_source(source)

    # ── Device switching ──────────────────────────────────────

    def _on_input_device_changed(self, device_index: int):
        if self._pipeline_worker and self._pipeline_worker.orchestrator.audio_capture:
            self._pipeline_worker.orchestrator.audio_capture.set_device(device_index)
        self._save_device_prefs()

    def _on_output_device_changed(self, device_index: int):
        self._set_system_default_speaker(device_index)
        self._save_device_prefs()

    def _detect_devices(self):
        self.control_panel.refresh_devices()
        input_idx = config.get("audio.input_device_index", None)
        output_idx = config.get("audio.output_device_index", None)
        if input_idx is not None:
            idx = self.control_panel.mic_combo.findData(int(input_idx))
            if idx >= 0:
                self.control_panel.mic_combo.setCurrentIndex(idx)
        if output_idx is not None:
            idx = self.control_panel.speaker_combo.findData(int(output_idx))
            if idx >= 0:
                self.control_panel.speaker_combo.setCurrentIndex(idx)

    def _save_device_prefs(self):
        import yaml
        from pathlib import Path
        mic = self.control_panel.selected_input_device()
        spk = self.control_panel.selected_output_device()
        user_path = Path.home() / ".ai_sia_config.yaml"
        data = {}
        if user_path.exists():
            try:
                with open(user_path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
            except Exception:
                pass
        if "audio" not in data:
            data["audio"] = {}
        data["audio"]["input_device_index"] = mic
        data["audio"]["output_device_index"] = spk
        try:
            with open(user_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(data, f, allow_unicode=True, default_flow_style=False)
        except Exception as e:
            logger.warning("Could not persist device prefs: %s", e)

    @staticmethod
    def _set_system_default_speaker(device_index: int):
        import os
        if os.name != "nt":
            return
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 f"Write-Host 'Speaker switch requested for index {device_index}'"],
                capture_output=True, timeout=10, check=False,
            )
        except Exception:
            pass

    # ── Tray ──────────────────────────────────────────────────

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            if self.isVisible():
                self.hide()
            else:
                self.show()
                self.raise_()

    def closeEvent(self, event):
        if self.tray_icon and self.tray_icon.isVisible():
            self.hide()
            self.tray_icon.showMessage(
                "AI 同声传译助手",
                "应用已最小化到系统托盘。",
                QSystemTrayIcon.MessageIcon.Information,
                2000,
            )
            event.ignore()
        else:
            self._quit_app()
            event.accept()

    def _quit_app(self):
        # Join worker threads BEFORE the window/app is destroyed, or Qt aborts
        # with "QThread: Destroyed while thread is still running".
        self._teardown_workers()
        if self._overlay:
            self._overlay.close()
        if self.tray_icon:
            self.tray_icon.hide()
        QApplication.quit()

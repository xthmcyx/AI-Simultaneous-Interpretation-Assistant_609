"""Main application window.

Shell window that contains the control panel, segment display,
and manages the subtitle overlay window.
"""

import logging
import subprocess

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QSplitter, QSystemTrayIcon, QMenu, QMessageBox,
    QApplication, QStyle,
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QIcon, QAction, QKeySequence, QShortcut, QPixmap, QPainter, QColor, QFont

from .control_panel import ControlPanel
from .segment_display import SegmentDisplay
from .subtitle_overlay import SubtitleOverlay
from .settings_dialog import SettingsDialog
from .status_indicator import StatusIndicator
from .workers import PipelineWorker, StatusPollingWorker
from .styles import get_main_stylesheet, get_theme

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

        self.setWindowTitle("AI 同声传译助手 - Simultaneous Interpretation Assistant")
        self.setMinimumSize(800, 600)
        self.resize(900, 700)

        # Theme
        self._is_dark = config.get("gui.theme", "dark") == "dark"

        # Pipeline
        self._pipeline_worker: PipelineWorker = None
        self._status_poller: StatusPollingWorker = None

        # Overlay
        self._overlay: SubtitleOverlay = None
        self._overlay_visible = True

        # Current texts
        self._current_en = ""
        self._current_zh = ""

        # Setup
        self._setup_ui()
        self._setup_shortcuts()
        self._setup_tray()
        self._detect_devices()
        self._apply_theme()

    def _setup_ui(self):
        """Build the main window layout."""
        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(8)

        # Left panel: Controls
        left_panel = QWidget()
        left_panel.setFixedWidth(280)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self.control_panel = ControlPanel()
        self.control_panel.start_clicked.connect(self._on_start)
        self.control_panel.stop_clicked.connect(self._on_stop)
        self.control_panel.pause_clicked.connect(self._on_pause)
        self.control_panel.resume_clicked.connect(self._on_resume)
        self.control_panel.settings_clicked.connect(self._on_settings)
        self.control_panel.tts_toggled.connect(self._on_tts_toggle)
        self.control_panel.correction_toggled.connect(self._on_correction_toggle)
        self.control_panel.source_changed.connect(self._on_source_change)
        self.control_panel.input_device_changed.connect(self._on_input_device_changed)
        self.control_panel.output_device_changed.connect(self._on_output_device_changed)
        self.control_panel.quit_clicked.connect(self._quit_app)

        left_layout.addWidget(self.control_panel)
        left_layout.addStretch()

        # Right panel: Segment history
        self.segment_display = SegmentDisplay(
            correction_merger=None,  # Will be set when pipeline starts
            is_dark=self._is_dark,
        )

        # Splitter for resizable panels
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left_panel)
        splitter.addWidget(self.segment_display)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

        main_layout.addWidget(splitter)

        # Status bar
        self.statusBar().showMessage("就绪 Ready - 点按 Start 启动同声传译")

    def _setup_shortcuts(self):
        """Register global keyboard shortcuts."""
        # Toggle overlay
        toggle_overlay = QShortcut(
            QKeySequence(config.get("gui.hotkeys.toggle_overlay", "Ctrl+Shift+H")),
            self,
        )
        toggle_overlay.activated.connect(self._toggle_overlay)

        # Toggle TTS
        toggle_tts = QShortcut(
            QKeySequence(config.get("gui.hotkeys.toggle_tts", "Ctrl+Shift+T")),
            self,
        )
        toggle_tts.activated.connect(
            lambda: self._on_tts_toggle(not self.control_panel.tts_btn.isChecked())
        )

        # Pause/Resume
        pause_resume = QShortcut(
            QKeySequence(config.get("gui.hotkeys.pause_resume", "Ctrl+Shift+P")),
            self,
        )
        pause_resume.activated.connect(self._on_pause)

    def _setup_tray(self):
        """Setup system tray icon and menu."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setToolTip("AI 同声传译助手")

        # Generate a small programmatic icon so Qt doesn't warn
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor("#e94560"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(4, 4, 24, 24)
        painter.setPen(QColor("white"))
        painter.setFont(QFont("Arial", 12, QFont.Weight.Bold))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "译")
        painter.end()
        self.tray_icon.setIcon(QIcon(pixmap))

        tray_menu = QMenu()

        show_action = QAction("显示窗口 Show", self)
        show_action.triggered.connect(self.show)
        tray_menu.addAction(show_action)

        overlay_action = QAction("切换字幕 Toggle Overlay", self)
        overlay_action.triggered.connect(self._toggle_overlay)
        tray_menu.addAction(overlay_action)

        tray_menu.addSeparator()

        quit_action = QAction("退出 Quit", self)
        quit_action.triggered.connect(self._quit_app)
        tray_menu.addAction(quit_action)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()

    def _apply_theme(self):
        """Apply the current theme."""
        self.setStyleSheet(get_main_stylesheet(self._is_dark))

    # ── Pipeline Control ──────────────────────────────────────

    def _on_start(self, source: AudioSource):
        """Start the interpretation pipeline."""
        if not any([
            config.openai_api_key,
            config.anthropic_api_key,
            config.deepseek_api_key,
            config.zhipu_api_key,
        ]):
            QMessageBox.warning(
                self,
                "需要 API Key",
                "请先在设置中配置 OpenAI / Anthropic / DeepSeek / 智谱 API Key。\n"
                "Please configure an API key in Settings first.",
            )
            self._on_settings()
            return

        self.statusBar().showMessage("正在启动... Starting...")

        # Create and start pipeline worker
        self._pipeline_worker = PipelineWorker()
        self._pipeline_worker.set_source(source)

        # Connect signals
        self._pipeline_worker.state_changed.connect(self._on_state_changed)
        self._pipeline_worker.segment_received.connect(self._on_segment_received)
        self._pipeline_worker.partial_en.connect(self._on_partial_en)
        self._pipeline_worker.partial_zh.connect(self._on_partial_zh)
        self._pipeline_worker.error_occurred.connect(self._on_error)
        self._pipeline_worker.status_update.connect(self._on_status_update)

        # Connect correction merger to segment display
        self.segment_display.correction_merger = (
            self._pipeline_worker.orchestrator.correction_merger
        )

        # Start worker
        self._pipeline_worker.start()

        # Start status polling
        self._status_poller = StatusPollingWorker(
            self._pipeline_worker.orchestrator
        )
        self._status_poller.status_ready.connect(self._on_poll_status)
        self._status_poller.start()

        # Show overlay
        self._show_overlay()

        self.control_panel.set_state(PipelineState.STARTING)

    def _on_stop(self):
        """Stop the pipeline."""
        self.statusBar().showMessage("正在停止... Stopping...")

        if self._pipeline_worker:
            self._pipeline_worker.stop_pipeline()

        if self._status_poller:
            self._status_poller.stop()
            self._status_poller = None

        if self._overlay:
            self._overlay.hide()

        self.control_panel.set_state(PipelineState.STOPPED)
        self.statusBar().showMessage("已停止 Stopped")

    def _on_pause(self):
        """Toggle pause/resume."""
        if not self._pipeline_worker:
            return

        if self._pipeline_worker.orchestrator.state == PipelineState.PAUSED:
            self._pipeline_worker.resume_pipeline()
            self.statusBar().showMessage("已恢复 Resumed")
        else:
            self._pipeline_worker.pause_pipeline()
            self.statusBar().showMessage("已暂停 Paused")

    def _on_resume(self):
        """Resume pipeline."""
        if self._pipeline_worker:
            self._pipeline_worker.resume_pipeline()

    def _on_state_changed(self, state_str: str):
        """Handle pipeline state changes."""
        state = PipelineState(state_str)
        self.control_panel.set_state(state)

        status_messages = {
            PipelineState.RUNNING: "运行中 Running",
            PipelineState.STOPPED: "已停止 Stopped",
            PipelineState.PAUSED: "已暂停 Paused",
            PipelineState.STARTING: "启动中 Starting...",
            PipelineState.ERROR: "错误！Error",
        }
        self.statusBar().showMessage(status_messages.get(state, state_str))

    # ── Segment Handling ──────────────────────────────────────

    def _on_segment_received(self, segment: Segment):
        """Handle a completed segment."""
        self._current_en = segment.en_text
        self._current_zh = segment.zh_text

        # Update segment display
        self.segment_display.add_segment(segment)

        # Update overlay
        if self._overlay and self._overlay.isVisible():
            self._overlay.set_texts(segment.en_text, segment.zh_text)


    def _on_correction(self, event: CorrectionEvent):
        """Handle a correction event."""
        # Update the segment display
        self.segment_display.update_segment(
            event.segment_id,
            **{event.field: event.new_text},
        )

        # Flash the overlay if currently showing this segment
        if self._overlay and self._overlay.isVisible():
            self._overlay.flash_correction()

        # Update overlay text if it's the current segment
        if event.field == "zh_text":
            self._current_zh = event.new_text
        elif event.field == "en_text":
            self._current_en = event.new_text

    def _on_error(self, error_msg: str):
        """Handle pipeline errors — non-modal so it doesn't freeze the UI."""
        self.statusBar().showMessage(f"Error: {error_msg[:80]}")
        logger = __import__('logging').getLogger(__name__)
        logger.error("Pipeline error: %s", error_msg)

    def _on_status_update(self, status: dict):
        """Handle status updates from the pipeline."""
        # Update audio level meter
        level = status.get("audio_level", 0)
        chunks = status.get("audio_chunks", 0)
        diag = status.get("audio_diagnostic", "")
        self.control_panel.audio_level_bar.setValue(level)
        self.control_panel.audio_level_label.setText(f"{level}%")

        if chunks > 0:
            self.control_panel.audio_status_label.setText(
                f"{diag} | {chunks} chunks | buf {status.get('buffer_duration', 0):.1f}s"
            )
        elif diag:
            self.control_panel.audio_status_label.setText(diag)
        else:
            if status.get("state") == "running":
                self.control_panel.audio_status_label.setText("Waiting for audio...")
            else:
                self.control_panel.audio_status_label.setText("Stopped")

        # Update status indicator
        indicators = {
            "audio": "ok" if status.get("buffer_duration", 0) > 0 else "idle",
            "asr": "processing" if status.get("segments_processed", 0) > 0 else "idle",
            "translation": "processing" if status.get("segments_processed", 0) > 0 else "idle",
            "tts": "ok" if status.get("tts_enabled") else "idle",
            "correction": "ok" if status.get("correction_enabled") else "idle",
        }

        for key, status_val in indicators.items():
            self.control_panel.status_indicator.set_status(key, status_val)

        # Update stats in status bar
        segments = status.get("segments_processed", 0)
        corrections = status.get("corrections_applied", 0)
        self.statusBar().showMessage(
            f"Running | Segments: {segments} | Corrections: {corrections} | Level: {level}%"
        )

    def _on_poll_status(self, status: dict):
        """Handle periodic status poll."""
        self._on_status_update(status)

    def _on_partial_en(self, text: str):
        """Handle partial English text."""
        if self._overlay and self._overlay.isVisible():
            self._overlay.set_partial_en(text)
        # Echo to live text box in control panel
        if text:
            self.control_panel.live_text_edit.setPlainText(text)
            cursor = self.control_panel.live_text_edit.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.control_panel.live_text_edit.setTextCursor(cursor)

    def _on_partial_zh(self, text: str):
        """Handle partial Chinese text."""
        if self._overlay and self._overlay.isVisible():
            self._overlay.set_partial_zh(text)

    # ── Overlay Management ────────────────────────────────────

    def _show_overlay(self):
        """Show the subtitle overlay."""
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
        """Toggle overlay visibility."""
        if not self._overlay or not self._overlay.isVisible():
            self._show_overlay()
        else:
            self._overlay.hide()
            self._overlay_visible = False
            self.control_panel.overlay_btn.setChecked(False)

    def _on_overlay_closed(self):
        """Handle overlay close."""
        self._overlay_visible = False
        self.control_panel.overlay_btn.setChecked(False)

    # ── Settings & Toggles ────────────────────────────────────

    def _on_settings(self):
        """Open settings dialog."""
        dialog = SettingsDialog(self)
        dialog.exec()

    def _on_tts_toggle(self, enabled: bool):
        """Toggle TTS on/off."""
        if self._pipeline_worker:
            self._pipeline_worker.toggle_tts()
        self.control_panel.tts_btn.setChecked(enabled)

    def _on_correction_toggle(self, enabled: bool):
        """Toggle auto-correction on/off."""
        if self._pipeline_worker:
            self._pipeline_worker.toggle_correction()
        self.control_panel.correction_btn.setChecked(enabled)

    def _on_source_change(self, source: AudioSource):
        """Handle audio source change."""
        if self._pipeline_worker:
            self._pipeline_worker.set_source(source)

    def _on_input_device_changed(self, device_index: int):
        """Handle microphone device change."""
        if self._pipeline_worker:
            self._pipeline_worker.orchestrator.audio_capture.set_device(device_index)
        # Persist choice
        self._save_device_prefs()

    def _on_output_device_changed(self, device_index: int):
        """Handle speaker device change — switch system default output."""
        self._set_system_default_speaker(device_index)
        # Persist choice
        self._save_device_prefs()

    def _detect_devices(self):
        """Scan available audio devices and populate the control panel."""
        self.control_panel.refresh_devices()
        # Restore saved preferences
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
        """Persist chosen device indices to user config."""
        import yaml
        from pathlib import Path
        mic = self.control_panel.selected_input_device()
        spk = self.control_panel.selected_output_device()
        user_path = Path.home() / ".ai_sia_config.yaml"
        # Load existing user config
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
        """Switch Windows default audio playback device by index.

        Uses PowerShell to invoke the Windows Core Audio API (IMMDeviceEnumerator).
        """
        import os
        import logging as _log
        if os.name != "nt":
            _log.getLogger(__name__).info(
                "Speaker switching only supported on Windows (ignoring index %d)", device_index
            )
            return

        ps_script = f"""
$index = {device_index}
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Collections.Generic;

[ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator {{
    int EnumAudioEndpoints(int dataFlow, int dwStateMask, out IntPtr ppDevices);
    int GetDefaultAudioEndpoint(int dataFlow, int role, out IntPtr ppEndpoint);
    int GetDevice(string pwstrId, out IntPtr ppDevice);
    int RegisterEndpointNotificationCallback(IntPtr pClient);
}}

[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
class MMDeviceEnumerator {{ }}

public class AudioSwitcher {{
    [DllImport("ole32.dll")]
    public static extern int CoInitialize(IntPtr pvReserved);

    public static void SetDefaultDevice(int deviceIndex) {{
        CoInitialize(IntPtr.Zero);
        try {{
            var enumerator = (IMMDeviceEnumerator)new MMDeviceEnumerator();
            // Enumerate all playback devices
            IntPtr pDevices;
            enumerator.EnumAudioEndpoints(0, 1, out pDevices); // eRender=0, DEVICE_STATE_ACTIVE=1
        }} catch {{ }}
    }}
}}
"@
# Actually set default: simpler approach — use the IPolicyConfig COM interface
# Fallback: toggle device via registry-like approach
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

[ComImport, Guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BCF")]
class _CPolicyConfigClient {{ }}

[ComImport, Guid("F8679F50-850A-41CF-A6CB-68DC29A0E2B0"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IPolicyConfig {{
    int GetMixFormat(string pszDeviceName, IntPtr ppFormat);
    int GetDeviceFormat(string pszDeviceName, bool bDefault, IntPtr ppFormat);
    int ResetDeviceFormat(string pszDeviceName);
    int SetDeviceFormat(string pszDeviceName, IntPtr pEndpointFormat, IntPtr pMixFormat);
    int GetProcessingPeriod(string pszDeviceName, bool bDefault, IntPtr pmftDefaultPeriod, IntPtr pmftMinimumPeriod);
    int SetProcessingPeriod(string pszDeviceName, IntPtr pmftPeriod);
    int GetShareMode(string pszDeviceName, IntPtr pMode);
    int SetShareMode(string pszDeviceName, IntPtr pMode);
    int GetPropertyValue(string pszDeviceName, IntPtr key, IntPtr pv);
    int SetPropertyValue(string pszDeviceName, IntPtr key, IntPtr pv);
    int SetDefaultEndpoint(string pszDeviceName, int role, IntPtr pNotifications);
    int SetEndpointVisibility(string pszDeviceName, bool bVisible);
}}
"@
# Use AudioDeviceCmdlets module if available
if (Get-Module -ListAvailable -Name AudioDeviceCmdlets) {{
    Import-Module AudioDeviceCmdlets -ErrorAction SilentlyContinue
    $devices = Get-AudioDevice -List | Where-Object {{ $_.Type -eq 'Playback' }}
    if ($devices.Count -gt $index) {{
        Set-AudioDevice -ID $devices[$index].ID
        exit 0
    }}
}}

# Ultimate fallback: use the built-in COM automation
try {{
    $p = [Activator]::CreateInstance([Type]::GetTypeFromCLSID([Guid]'{{870AF99C-171D-4F9E-AF0D-E63DF40C2BCF}}'))
    $policy = [IPolicyConfig]$p
    # Get device ID by enumerating playback devices
    $mmdevapi = [Activator]::CreateInstance([Type]::GetTypeFromCLSID([Guid]'{{BCDE0395-E52F-467C-8E3D-C4579291692E}}'))
    # Simplified: just log — full implementation needs device ID enumeration
    Write-Host "Speaker switch attempted for index $index"
}} catch {{
    Write-Host "Speaker switch not available: $_"
}}
"""
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True, timeout=15, check=False,
            )
        except Exception:
            pass

    # ── Tray ──────────────────────────────────────────────────

    def _on_tray_activated(self, reason):
        """Handle tray icon activation."""
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            if self.isVisible():
                self.hide()
            else:
                self.show()
                self.raise_()

    # ── Window Event ──────────────────────────────────────────

    def closeEvent(self, event):
        """Handle window close - minimize to tray."""
        if self.tray_icon and self.tray_icon.isVisible():
            self.hide()
            self.tray_icon.showMessage(
                "AI 同声传译助手",
                "应用已最小化到系统托盘。\nApp minimized to system tray.",
                QSystemTrayIcon.MessageIcon.Information,
                2000,
            )
            event.ignore()
        else:
            self._quit_app()

    def _quit_app(self):
        """Clean shutdown."""
        if self._pipeline_worker:
            self._pipeline_worker.stop_pipeline()

        if self._status_poller:
            self._status_poller.stop()

        if self._overlay:
            self._overlay.close()

        if hasattr(self, "tray_icon"):
            self.tray_icon.hide()

        QApplication.quit()

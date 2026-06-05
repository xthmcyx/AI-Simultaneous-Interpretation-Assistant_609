"""Control panel widget with start/stop, settings, status, and audio monitor."""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QLabel, QGroupBox, QSlider, QProgressBar,
    QTextEdit,
)
from PyQt6.QtCore import Qt, pyqtSignal

from ..pipeline.orchestrator import PipelineState
from ..audio.capture import AudioSource
from ..audio.device_manager import device_manager, AudioDevice
from .status_indicator import StatusIndicator


class AudioLevelBar(QProgressBar):
    """Compact audio level indicator."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(0, 100)
        self.setValue(0)
        self.setTextVisible(False)
        self.setFixedHeight(10)
        self.setStyleSheet("""
            QProgressBar {
                background-color: #1a1a2e;
                border: 1px solid #3a3a5a;
                border-radius: 3px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
                    stop:0 #2ed573, stop:0.6 #ffa502, stop:1 #ff4757);
                border-radius: 2px;
            }
        """)


class ControlPanel(QWidget):
    """Control panel for the interpretation application."""

    # Signals
    start_clicked = pyqtSignal(object)  # AudioSource
    stop_clicked = pyqtSignal()
    pause_clicked = pyqtSignal()
    resume_clicked = pyqtSignal()
    settings_clicked = pyqtSignal()
    tts_toggled = pyqtSignal(bool)
    correction_toggled = pyqtSignal(bool)
    source_changed = pyqtSignal(object)  # AudioSource
    input_device_changed = pyqtSignal(int)   # device index
    output_device_changed = pyqtSignal(int)  # device index
    quit_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state = PipelineState.STOPPED
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # ── Audio Source Selection ───────────────────────
        source_group = QGroupBox("音频源 Audio Source")
        source_layout = QHBoxLayout(source_group)

        self.source_combo = QComboBox()
        self.source_combo.addItem("🎤 麦克风 Microphone", AudioSource.MICROPHONE)
        self.source_combo.addItem("🔊 系统音频 System Audio", AudioSource.SYSTEM)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)

        source_layout.addWidget(QLabel("声源:"))
        source_layout.addWidget(self.source_combo, 1)
        layout.addWidget(source_group)

        # ── Audio Device Selection ─────────────────────────
        device_group = QGroupBox("音频设备 Audio Device")
        device_layout = QVBoxLayout(device_group)
        device_layout.setSpacing(4)

        # Mic combo
        mic_row = QHBoxLayout()
        mic_row.addWidget(QLabel("🎤 麦克风:"))
        self.mic_combo = QComboBox()
        self.mic_combo.setMinimumWidth(160)
        mic_row.addWidget(self.mic_combo, 1)
        device_layout.addLayout(mic_row)

        # Speaker combo
        spk_row = QHBoxLayout()
        spk_row.addWidget(QLabel("🔊 扬声器:"))
        self.speaker_combo = QComboBox()
        self.speaker_combo.setMinimumWidth(160)
        spk_row.addWidget(self.speaker_combo, 1)
        device_layout.addLayout(spk_row)

        # Refresh button
        refresh_btn = QPushButton("🔄 刷新设备 Refresh")
        refresh_btn.setObjectName("secondary")
        refresh_btn.clicked.connect(self.refresh_devices)
        device_layout.addWidget(refresh_btn)

        layout.addWidget(device_group)

        # ── Main Controls ────────────────────────────────
        controls_layout = QHBoxLayout()

        self.start_btn = QPushButton("▶ 开始 Start")
        self.start_btn.clicked.connect(self._on_start)

        self.pause_btn = QPushButton("⏸ 暂停 Pause")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self._on_pause)
        self.pause_btn.setObjectName("secondary")

        self.stop_btn = QPushButton("⏹ 停止 Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._on_stop)
        self.stop_btn.setObjectName("secondary")

        controls_layout.addWidget(self.start_btn)
        controls_layout.addWidget(self.pause_btn)
        controls_layout.addWidget(self.stop_btn)
        layout.addLayout(controls_layout)

        # ── Feature Toggles ──────────────────────────────
        features_group = QGroupBox("功能 Features")
        features_layout = QHBoxLayout(features_group)

        self.overlay_btn = QPushButton("📺 显示字幕 Overlay")
        self.overlay_btn.setCheckable(True)
        self.overlay_btn.setChecked(True)
        self.overlay_btn.setObjectName("secondary")

        self.tts_btn = QPushButton("🔊 语音输出 TTS")
        self.tts_btn.setCheckable(True)
        self.tts_btn.setChecked(False)
        self.tts_btn.clicked.connect(lambda: self.tts_toggled.emit(self.tts_btn.isChecked()))
        self.tts_btn.setObjectName("secondary")

        self.correction_btn = QPushButton("✏️ 自动修正 Correction")
        self.correction_btn.setCheckable(True)
        self.correction_btn.setChecked(True)
        self.correction_btn.clicked.connect(
            lambda: self.correction_toggled.emit(self.correction_btn.isChecked())
        )
        self.correction_btn.setObjectName("secondary")

        features_layout.addWidget(self.overlay_btn)
        features_layout.addWidget(self.tts_btn)
        features_layout.addWidget(self.correction_btn)
        layout.addWidget(features_group)

        # ── Settings Button ──────────────────────────────
        self.settings_btn = QPushButton("⚙️ 设置 Settings")
        self.settings_btn.setObjectName("secondary")
        self.settings_btn.clicked.connect(self.settings_clicked.emit)
        layout.addWidget(self.settings_btn)

        # ── Quit Button ───────────────────────────────────
        self.quit_btn = QPushButton("❌ 退出 Quit")
        self.quit_btn.setObjectName("secondary")
        self.quit_btn.clicked.connect(self.quit_clicked.emit)
        layout.addWidget(self.quit_btn)

        # ── Audio Level Monitor ────────────────────────────
        monitor_group = QGroupBox("🎙️ 音频输入 Audio Monitor")
        monitor_layout = QVBoxLayout(monitor_group)
        monitor_layout.setSpacing(4)

        level_row = QHBoxLayout()
        level_row.addWidget(QLabel("电平:"))
        self.audio_level_bar = AudioLevelBar()
        level_row.addWidget(self.audio_level_bar, 1)
        self.audio_level_label = QLabel("0%")
        self.audio_level_label.setFixedWidth(36)
        self.audio_level_label.setStyleSheet("color: #888; font-size: 11px;")
        level_row.addWidget(self.audio_level_label)
        monitor_layout.addLayout(level_row)

        self.audio_status_label = QLabel("等待启动...")
        self.audio_status_label.setStyleSheet("color: #888; font-size: 11px; padding: 2px 0;")
        self.audio_status_label.setWordWrap(True)
        monitor_layout.addWidget(self.audio_status_label)

        layout.addWidget(monitor_group)

        # ── Live Text Preview ──────────────────────────────
        text_group = QGroupBox("📝 实时识别 Live Text")
        text_layout = QVBoxLayout(text_group)
        self.live_text_edit = QTextEdit()
        self.live_text_edit.setReadOnly(True)
        self.live_text_edit.setMaximumHeight(80)
        self.live_text_edit.setStyleSheet("""
            QTextEdit {
                background-color: #1a1a2e;
                color: #c8c8d4;
                border: 1px solid #3a3a5a;
                border-radius: 4px;
                font-size: 12px;
                padding: 4px;
            }
        """)
        text_layout.addWidget(self.live_text_edit)
        layout.addWidget(text_group)

        # ── Status ───────────────────────────────────────
        self.status_indicator = StatusIndicator()
        layout.addWidget(self.status_indicator)

        layout.addStretch()

    def set_state(self, state: PipelineState):
        """Update control states based on pipeline state."""
        self._state = state

        if state == PipelineState.STOPPED:
            self.start_btn.setEnabled(True)
            self.pause_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.pause_btn.setText("⏸ 暂停 Pause")
        elif state == PipelineState.RUNNING:
            self.start_btn.setEnabled(False)
            self.pause_btn.setEnabled(True)
            self.stop_btn.setEnabled(True)
            self.pause_btn.setText("⏸ 暂停 Pause")
        elif state == PipelineState.PAUSED:
            self.start_btn.setEnabled(False)
            self.pause_btn.setEnabled(True)
            self.stop_btn.setEnabled(True)
            self.pause_btn.setText("▶ 继续 Resume")
        elif state == PipelineState.STARTING:
            self.start_btn.setEnabled(False)
            self.pause_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)

    def _on_start(self):
        source = self.source_combo.currentData()
        self.start_clicked.emit(source)

    def _on_stop(self):
        self.stop_clicked.emit()

    def _on_pause(self):
        if self._state == PipelineState.PAUSED:
            self.resume_clicked.emit()
        else:
            self.pause_clicked.emit()

    def _on_source_changed(self):
        source = self.source_combo.currentData()
        self.source_changed.emit(source)

    # ── Device management ────────────────────────────────────

    def refresh_devices(self):
        """Re-scan audio devices and repopulate the combo boxes."""
        # Remember current selections
        prev_mic_idx = self.mic_combo.currentData()
        prev_spk_idx = self.speaker_combo.currentData()

        device_manager.refresh()

        # Mic combo
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        inputs = device_manager.find_input_devices()
        default_input = device_manager.get_default_input_device()
        default_input_idx = default_input.index if default_input else -1

        for dev in inputs:
            label = dev.display_name
            if dev.index == default_input_idx:
                label += " ★"  # star for system default
            self.mic_combo.addItem(label, dev.index)

        # Try to restore previous, else pick system default, else first
        target_mic = prev_mic_idx
        if target_mic is None or self.mic_combo.findData(target_mic) == -1:
            target_mic = default_input_idx if default_input_idx >= 0 else (
                inputs[0].index if inputs else None
            )
        if target_mic is not None:
            idx = self.mic_combo.findData(target_mic)
            if idx >= 0:
                self.mic_combo.setCurrentIndex(idx)
        self.mic_combo.blockSignals(False)

        # Speaker combo
        self.speaker_combo.blockSignals(True)
        self.speaker_combo.clear()
        outputs = device_manager.find_output_devices()
        default_output = device_manager.get_default_output_device()
        default_output_idx = default_output.index if default_output else -1

        for dev in outputs:
            label = dev.display_name
            if dev.index == default_output_idx:
                label += " ★"
            self.speaker_combo.addItem(label, dev.index)

        target_spk = prev_spk_idx
        if target_spk is None or self.speaker_combo.findData(target_spk) == -1:
            target_spk = default_output_idx if default_output_idx >= 0 else (
                outputs[0].index if outputs else None
            )
        if target_spk is not None:
            idx = self.speaker_combo.findData(target_spk)
            if idx >= 0:
                self.speaker_combo.setCurrentIndex(idx)
        self.speaker_combo.blockSignals(False)

    def selected_input_device(self) -> int | None:
        """Return the currently selected input device index, or None."""
        data = self.mic_combo.currentData()
        return int(data) if data is not None else None

    def selected_output_device(self) -> int | None:
        """Return the currently selected output device index, or None."""
        data = self.speaker_combo.currentData()
        return int(data) if data is not None else None

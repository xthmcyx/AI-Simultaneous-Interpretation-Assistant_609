"""Control panel widget with start/stop, settings, and status."""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QLabel, QGroupBox, QSlider,
)
from PyQt6.QtCore import Qt, pyqtSignal

from ..pipeline.orchestrator import PipelineState
from ..audio.capture import AudioSource
from .status_indicator import StatusIndicator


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

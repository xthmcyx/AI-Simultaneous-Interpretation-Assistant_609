"""Control panel — toolbar + main action area with device selection."""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QLabel, QProgressBar, QTextEdit,
)
from PyQt6.QtCore import Qt, pyqtSignal

from ..pipeline.orchestrator import PipelineState
from ..audio.capture import AudioSource
from ..audio.device_manager import device_manager
from ..config import config
from .styles import get_theme, make_card


class AudioLevelBar(QProgressBar):
    """Compact audio level indicator."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(0, 100)
        self.setValue(0)
        self.setTextVisible(False)
        self.setFixedHeight(6)
        self.setMaximumWidth(120)
        t = get_theme(config.get("gui.theme", "light") == "dark")
        self.setStyleSheet(f"""
            QProgressBar {{
                background-color: {t['bg_tertiary']};
                border: 1px solid {t['border']};
                border-radius: 3px;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
                    stop:0 {t['success']}, stop:0.6 {t['warning']}, stop:1 {t['error']});
                border-radius: 3px;
            }}
        """)


class ControlPanel(QWidget):
    """Control panel — top toolbar area."""

    # Signals
    start_clicked = pyqtSignal(object)   # AudioSource
    stop_clicked = pyqtSignal()
    pause_clicked = pyqtSignal()
    resume_clicked = pyqtSignal()
    settings_clicked = pyqtSignal()
    tts_toggled = pyqtSignal(bool)
    correction_toggled = pyqtSignal(bool)
    low_latency_toggled = pyqtSignal(bool)
    source_changed = pyqtSignal(object)  # AudioSource
    input_device_changed = pyqtSignal(int)
    output_device_changed = pyqtSignal(int)
    quit_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state = PipelineState.STOPPED
        self._is_dark = config.get("gui.theme", "light") == "dark"
        self._t = get_theme(self._is_dark)
        self._setup_ui()

    # ── UI ──────────────────────────────────────────────────

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(10)

        # ═══════════════════════════════════════════════════
        # Card 1 — Toolbar: source · device · settings
        # ═══════════════════════════════════════════════════
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(14, 10, 14, 10)
        toolbar.setSpacing(8)

        # Source
        self.source_combo = QComboBox()
        self.source_combo.addItem("🎤 麦克风", AudioSource.MICROPHONE)
        self.source_combo.addItem("🔊 系统音频", AudioSource.SYSTEM)
        self.source_combo.setObjectName("toolbarCombo")
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)

        # Mic device
        self.mic_combo = QComboBox()
        self.mic_combo.setObjectName("toolbarCombo")
        self.mic_combo.currentIndexChanged.connect(
            lambda: self.input_device_changed.emit(
                self.mic_combo.currentData() or -1
            )
        )

        # Speaker device
        self.speaker_combo = QComboBox()
        self.speaker_combo.setObjectName("toolbarCombo")
        self.speaker_combo.currentIndexChanged.connect(
            lambda: self.output_device_changed.emit(
                self.speaker_combo.currentData() or -1
            )
        )

        refresh_btn = QPushButton("🔄")
        refresh_btn.setObjectName("toolbarBtn")
        refresh_btn.setToolTip("刷新设备列表 Refresh")
        refresh_btn.clicked.connect(self.refresh_devices)

        self.settings_btn = QPushButton("⚙️ 设置")
        self.settings_btn.setObjectName("toolbarBtn")
        self.settings_btn.setToolTip("API Key · 模型 · TTS 设置")
        self.settings_btn.clicked.connect(self.settings_clicked.emit)

        toolbar.addWidget(QLabel("声源"))
        toolbar.addWidget(self.source_combo)
        toolbar.addWidget(QLabel("🎤"))
        toolbar.addWidget(self.mic_combo, 1)
        toolbar.addWidget(QLabel("🔊"))
        toolbar.addWidget(self.speaker_combo, 1)
        toolbar.addWidget(refresh_btn)
        toolbar.addWidget(self.settings_btn)
        toolbar_card = make_card(self._is_dark)
        toolbar_card.setLayout(toolbar)
        layout.addWidget(toolbar_card)

        # ═══════════════════════════════════════════════════
        # Card 2 — Action buttons + feature toggles
        # ═══════════════════════════════════════════════════
        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)

        self.start_btn = QPushButton("▶ 开始翻译")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.clicked.connect(self._on_start)

        self.pause_btn = QPushButton("⏸ 暂停")
        self.pause_btn.setEnabled(False)
        self.pause_btn.setObjectName("secondary")
        self.pause_btn.clicked.connect(self._on_pause)

        self.stop_btn = QPushButton("⏹ 停止")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setObjectName("danger")
        self.stop_btn.clicked.connect(self._on_stop)

        actions_row.addStretch()
        actions_row.addWidget(self.start_btn)
        actions_row.addWidget(self.pause_btn)
        actions_row.addWidget(self.stop_btn)
        actions_row.addStretch()

        # Feature toggles (live below the action buttons, same card)
        toggles_row = QHBoxLayout()
        toggles_row.setSpacing(12)
        toggles_row.addStretch()

        self.overlay_btn = QPushButton("📺")
        self.overlay_btn.setCheckable(True)
        self.overlay_btn.setChecked(True)
        self.overlay_btn.setObjectName("toggleBtn")
        self.overlay_btn.setToolTip("显示/隐藏悬浮字幕")

        self.tts_btn = QPushButton("🔊")
        self.tts_btn.setCheckable(True)
        self.tts_btn.setChecked(False)
        self.tts_btn.setObjectName("toggleBtn")
        self.tts_btn.setToolTip("开启/关闭语音朗读")
        self.tts_btn.clicked.connect(
            lambda: self.tts_toggled.emit(self.tts_btn.isChecked())
        )

        self.correction_btn = QPushButton("✏️")
        self.correction_btn.setCheckable(True)
        self.correction_btn.setChecked(True)
        self.correction_btn.setObjectName("toggleBtn")
        self.correction_btn.setToolTip("自动修正识别/翻译错误")
        self.correction_btn.clicked.connect(
            lambda: self.correction_toggled.emit(self.correction_btn.isChecked())
        )

        self.low_latency_btn = QPushButton("⚡")
        self.low_latency_btn.setCheckable(True)
        self.low_latency_btn.setChecked(True)
        self.low_latency_btn.setObjectName("toggleBtn")
        self.low_latency_btn.setToolTip(
            "低延迟模式：说一句翻一句，停顿更短即出（Ctrl+Shift+L）\n关闭后断句更稳更准但延迟更高"
        )
        self.low_latency_btn.clicked.connect(
            lambda: self.low_latency_toggled.emit(self.low_latency_btn.isChecked())
        )

        self.overlay_label = QLabel("字幕")
        self.overlay_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tts_label = QLabel("语音")
        self.tts_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.correction_label = QLabel("修正")
        self.correction_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.low_latency_label = QLabel("低延迟")
        self.low_latency_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        for btn, lbl in [
            (self.overlay_btn, self.overlay_label),
            (self.tts_btn, self.tts_label),
            (self.correction_btn, self.correction_label),
            (self.low_latency_btn, self.low_latency_label),
        ]:
            vbox = QVBoxLayout()
            vbox.setSpacing(2)
            vbox.addWidget(btn, 0, Qt.AlignmentFlag.AlignCenter)
            vbox.addWidget(lbl)
            toggles_row.addLayout(vbox)

        toggles_row.addStretch()

        actions_card = make_card(self._is_dark)
        actions_cv = QVBoxLayout(actions_card)
        actions_cv.setContentsMargins(14, 14, 14, 14)
        actions_cv.setSpacing(12)
        actions_cv.addLayout(actions_row)
        actions_cv.addLayout(toggles_row)
        layout.addWidget(actions_card)

        # ═══════════════════════════════════════════════════
        # Card 3 — Live recognition preview (transparent inside the card)
        # ═══════════════════════════════════════════════════
        self.live_text_edit = QTextEdit()
        self.live_text_edit.setReadOnly(True)
        self.live_text_edit.setMinimumHeight(50)
        self.live_text_edit.setMaximumHeight(120)
        self.live_text_edit.setStyleSheet(f"""
            QTextEdit {{
                background-color: transparent;
                color: {self._t['text_secondary']};
                border: none;
                font-size: 15px;
            }}
        """)
        live_card = make_card(self._is_dark)
        live_cv = QVBoxLayout(live_card)
        live_cv.setContentsMargins(14, 10, 14, 10)
        live_cv.addWidget(self.live_text_edit)
        layout.addWidget(live_card)

        # ═══════════════════════════════════════════════════
        # Row 5 — Status bar
        # ═══════════════════════════════════════════════════
        status_row = QHBoxLayout()
        status_row.setContentsMargins(10, 0, 10, 2)
        status_row.setSpacing(12)

        self.status_dot = QLabel("⚫")
        self.status_dot.setStyleSheet(f"color: {self._t['text_secondary']}; font-size: 14px;")
        self.status_label = QLabel("就绪")
        self.status_label.setStyleSheet(f"color: {self._t['text_secondary']}; font-size: 12px;")

        self.audio_level_bar = AudioLevelBar()
        self.audio_level_label = QLabel("")
        self.audio_level_label.setStyleSheet(f"color: {self._t['text_secondary']}; font-size: 11px;")

        self.stats_label = QLabel("")
        self.stats_label.setStyleSheet(f"color: {self._t['text_secondary']}; font-size: 11px;")

        status_row.addWidget(self.status_dot)
        status_row.addWidget(self.status_label)
        status_row.addStretch()
        status_row.addWidget(QLabel("电平"))
        status_row.addWidget(self.audio_level_bar)
        status_row.addWidget(self.audio_level_label)
        status_row.addWidget(self.stats_label)
        layout.addLayout(status_row)

    # ── State ──────────────────────────────────────────────

    def set_state(self, state: PipelineState):
        self._state = state

        if state == PipelineState.STOPPED:
            self.start_btn.setEnabled(True)
            self.pause_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.pause_btn.setText("⏸ 暂停")
            self.status_dot.setText("⚫")
            self.status_label.setText("就绪")

        elif state == PipelineState.RUNNING:
            self.start_btn.setEnabled(False)
            self.pause_btn.setEnabled(True)
            self.stop_btn.setEnabled(True)
            self.pause_btn.setText("⏸ 暂停")
            self.status_dot.setText("🟢")
            self.status_label.setText("运行中")

        elif state == PipelineState.PAUSED:
            self.start_btn.setEnabled(False)
            self.pause_btn.setEnabled(True)
            self.stop_btn.setEnabled(True)
            self.pause_btn.setText("▶ 继续")
            self.status_dot.setText("🟡")
            self.status_label.setText("已暂停")

        elif state == PipelineState.STARTING:
            self.start_btn.setEnabled(False)
            self.pause_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)
            self.status_dot.setText("🔵")
            self.status_label.setText("启动中...")

    # ── Signal handlers ────────────────────────────────────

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

    # ── Device management ──────────────────────────────────

    def refresh_devices(self):
        prev_mic_idx = self.mic_combo.currentData()
        prev_spk_idx = self.speaker_combo.currentData()

        device_manager.refresh()

        # Mic
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        inputs = device_manager.find_input_devices()
        default_input = device_manager.get_default_input_device()
        default_in_idx = default_input.index if default_input else -1
        for dev in inputs:
            label = dev.display_name
            if dev.index == default_in_idx:
                label += " ★"
            self.mic_combo.addItem(label, dev.index)
        target = prev_mic_idx
        if target is None or self.mic_combo.findData(target) == -1:
            target = default_in_idx if default_in_idx >= 0 else (inputs[0].index if inputs else None)
        if target is not None:
            idx = self.mic_combo.findData(target)
            if idx >= 0:
                self.mic_combo.setCurrentIndex(idx)
        self.mic_combo.blockSignals(False)

        # Speaker
        self.speaker_combo.blockSignals(True)
        self.speaker_combo.clear()
        outputs = device_manager.find_output_devices()
        default_output = device_manager.get_default_output_device()
        default_out_idx = default_output.index if default_output else -1
        for dev in outputs:
            label = dev.display_name
            if dev.index == default_out_idx:
                label += " ★"
            self.speaker_combo.addItem(label, dev.index)
        target = prev_spk_idx
        if target is None or self.speaker_combo.findData(target) == -1:
            target = default_out_idx if default_out_idx >= 0 else (outputs[0].index if outputs else None)
        if target is not None:
            idx = self.speaker_combo.findData(target)
            if idx >= 0:
                self.speaker_combo.setCurrentIndex(idx)
        self.speaker_combo.blockSignals(False)

    def selected_input_device(self) -> int | None:
        data = self.mic_combo.currentData()
        return int(data) if data is not None else None

    def selected_output_device(self) -> int | None:
        data = self.speaker_combo.currentData()
        return int(data) if data is not None else None

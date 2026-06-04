"""Settings dialog for configuring API keys, model, and preferences."""

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QComboBox, QCheckBox, QPushButton,
    QGroupBox, QLabel, QTabWidget, QWidget, QMessageBox,
)
from PyQt6.QtCore import Qt

from ..config import config


class SettingsDialog(QDialog):
    """Dialog for configuring application settings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置 - Settings")
        self.setMinimumWidth(500)
        self.setMinimumHeight(450)

        self._setup_ui()
        self._load_settings()

    def _setup_ui(self):
        main_layout = QVBoxLayout(self)

        # Tabs
        tabs = QTabWidget()

        # API Tab
        api_tab = self._create_api_tab()
        tabs.addTab(api_tab, "🔑 API 设置")

        # Model Tab
        model_tab = self._create_model_tab()
        tabs.addTab(model_tab, "🤖 模型设置")

        # Audio Tab
        audio_tab = self._create_audio_tab()
        tabs.addTab(audio_tab, "🎤 音频设置")

        # TTS Tab
        tts_tab = self._create_tts_tab()
        tabs.addTab(tts_tab, "🔊 语音设置")

        main_layout.addWidget(tabs)

        # Buttons
        button_layout = QHBoxLayout()

        save_btn = QPushButton("保存 Save")
        save_btn.clicked.connect(self._save_settings)
        cancel_btn = QPushButton("取消 Cancel")
        cancel_btn.setObjectName("secondary")
        cancel_btn.clicked.connect(self.reject)

        button_layout.addStretch()
        button_layout.addWidget(cancel_btn)
        button_layout.addWidget(save_btn)

        main_layout.addLayout(button_layout)

    def _create_api_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        # OpenAI
        openai_group = QGroupBox("OpenAI API")
        openai_form = QFormLayout()

        self.openai_key_input = QLineEdit()
        self.openai_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_key_input.setPlaceholderText("sk-...")
        openai_form.addRow("API Key:", self.openai_key_input)

        self.openai_url_input = QLineEdit()
        self.openai_url_input.setPlaceholderText("https://api.openai.com/v1")
        openai_form.addRow("Base URL:", self.openai_url_input)

        openai_group.setLayout(openai_form)
        layout.addWidget(openai_group)

        # Anthropic
        anthropic_group = QGroupBox("Anthropic API (备选)")
        anthropic_form = QFormLayout()

        self.anthropic_key_input = QLineEdit()
        self.anthropic_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.anthropic_key_input.setPlaceholderText("sk-ant-...")
        anthropic_form.addRow("API Key:", self.anthropic_key_input)

        anthropic_group.setLayout(anthropic_form)
        layout.addWidget(anthropic_group)

        layout.addStretch()
        return tab

    def _create_model_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.translation_engine_combo = QComboBox()
        self.translation_engine_combo.addItems(["openai", "anthropic"])
        layout.addRow("翻译引擎:", self.translation_engine_combo)

        self.model_combo = QComboBox()
        self.model_combo.addItems([
            "gpt-4o-mini",
            "gpt-4o",
            "gpt-4.1-mini",
            "claude-3-haiku-20240307",
            "claude-sonnet-4-20250514",
        ])
        layout.addRow("模型:", self.model_combo)

        self.temperature_combo = QComboBox()
        self.temperature_combo.addItems(["0.1", "0.2", "0.3", "0.5", "0.7"])
        self.temperature_combo.setCurrentText("0.3")
        layout.addRow("翻译温度:", self.temperature_combo)

        return tab

    def _create_audio_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.asr_model_combo = QComboBox()
        self.asr_model_combo.addItems([
            "tiny",
            "base",
            "small",
            "medium",
            "distil-large-v3",
            "turbo",
        ])
        self.asr_model_combo.setCurrentText("distil-large-v3")
        layout.addRow("Whisper 模型:", self.asr_model_combo)

        self.compute_type_combo = QComboBox()
        self.compute_type_combo.addItems(["int8", "float16", "float32"])
        self.compute_type_combo.setCurrentText("int8")
        layout.addRow("计算精度:", self.compute_type_combo)

        self.vad_checkbox = QCheckBox("启用语音活动检测 (VAD)")
        self.vad_checkbox.setChecked(True)
        layout.addRow("", self.vad_checkbox)

        return tab

    def _create_tts_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.tts_enabled_checkbox = QCheckBox("启用语音输出 (TTS)")
        layout.addRow("", self.tts_enabled_checkbox)

        self.tts_voice_combo = QComboBox()
        self.tts_voice_combo.addItems([
            "zh-CN-XiaoxiaoNeural",
            "zh-CN-YunxiNeural",
            "zh-CN-YunjianNeural",
            "zh-CN-XiaoyiNeural",
            "zh-CN-YunyangNeural",
        ])
        layout.addRow("语音:", self.tts_voice_combo)

        self.tts_rate_combo = QComboBox()
        self.tts_rate_combo.addItems([
            "+20%", "+10%", "+5%", "+0%", "-5%", "-10%",
        ])
        self.tts_rate_combo.setCurrentText("+10%")
        layout.addRow("语速:", self.tts_rate_combo)

        return tab

    def _load_settings(self):
        """Load current settings into the form."""
        self.openai_key_input.setText(config.openai_api_key)
        self.openai_url_input.setText(config.openai_base_url)
        self.anthropic_key_input.setText(config.anthropic_api_key)

        self.model_combo.setCurrentText(config.translation_model)
        self.asr_model_combo.setCurrentText(config.asr_model_size)
        self.compute_type_combo.setCurrentText(config.asr_compute_type)

        tts_enabled = str(config.get("tts.enabled", "false")).lower() == "true"
        self.tts_enabled_checkbox.setChecked(tts_enabled)
        self.tts_voice_combo.setCurrentText(config.tts_voice)

    def _save_settings(self):
        """Save settings (in-memory only; persistent storage TBD)."""
        # Save to config object
        config._config["api"] = config._config.get("api", {})
        config._config["api"]["openai"] = {
            "api_key": self.openai_key_input.text(),
            "base_url": self.openai_url_input.text(),
        }
        config._config["api"]["anthropic"] = {
            "api_key": self.anthropic_key_input.text(),
        }

        config._config["translation"] = {
            "engine": self.translation_engine_combo.currentText(),
            "model": self.model_combo.currentText(),
            "temperature": float(self.temperature_combo.currentText()),
        }

        config._config["asr"] = {
            "model_size": self.asr_model_combo.currentText(),
            "compute_type": self.compute_type_combo.currentText(),
            "vad_enabled": self.vad_checkbox.isChecked(),
        }

        config._config["tts"] = {
            "enabled": self.tts_enabled_checkbox.isChecked(),
            "voice": self.tts_voice_combo.currentText(),
            "rate": self.tts_rate_combo.currentText(),
        }

        QMessageBox.information(self, "设置已保存", "Settings saved successfully.\n部分设置需重启后生效。")
        self.accept()

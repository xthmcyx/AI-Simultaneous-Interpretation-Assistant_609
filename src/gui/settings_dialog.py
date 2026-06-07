"""Settings dialog for configuring API keys, model, and preferences."""

import os
import yaml
from pathlib import Path

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QComboBox, QCheckBox, QPushButton,
    QGroupBox, QLabel, QTabWidget, QWidget, QMessageBox,
    QScrollArea,
)
from PyQt6.QtCore import Qt

from ..config import config
from .styles import get_theme

# User config file path (separate from default config so it survives updates)
USER_CONFIG_PATH = Path(os.path.expanduser("~")) / ".ai_sia_config.yaml"


def _form_label(text: str) -> str:
    """Return a colored label string for QFormLayout.

    QSS on QLabel doesn't always propagate inside QFormLayout addRow(),
    so we use a rich-text span to force a readable, theme-aware color.
    """
    t = get_theme(config.get("gui.theme", "light") == "dark")
    return f'<span style="color:{t["text_primary"]};font-weight:bold;">{text}</span>'


class SettingsDialog(QDialog):
    """Dialog for configuring application settings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置 - Settings")
        self.setMinimumWidth(500)
        self.setMinimumHeight(450)

        # Track which tune we're using so labels inside QFormLayout are visible
        self._is_dark = config.get("gui.theme", "dark") == "dark"

        self._setup_ui()
        self._load_settings()

    def _setup_ui(self):
        main_layout = QVBoxLayout(self)

        # ── Theme-aware dialog styling ────────────────────────
        # QSS color inheritance fails for labels inside QFormLayout on some
        # PyQt6 builds, so we set explicit colors from the active theme.
        t = get_theme(self._is_dark)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {t['bg_primary']};
            }}
            QLabel {{
                color: {t['text_primary']};
                font-weight: bold;
            }}
            QGroupBox::title {{
                color: {t['text_primary']};
                font-weight: bold;
            }}
            QLineEdit {{
                color: {t['text_primary']};
                background-color: {t['bg_secondary']};
                border: 1px solid {t['border']};
                border-radius: 10px;
                padding: 8px 12px;
            }}
            QLineEdit:focus {{
                border-color: {t['accent']};
            }}
            QLineEdit::placeholder {{
                color: {t['text_secondary']};
            }}
            QComboBox {{
                color: {t['text_primary']};
                background-color: {t['bg_secondary']};
                border: 1px solid {t['border']};
                border-radius: 10px;
                padding: 6px 12px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {t['bg_secondary']};
                color: {t['text_primary']};
                selection-background-color: {t['accent']};
            }}
            QCheckBox {{
                color: {t['text_primary']};
            }}
            QTabWidget::pane {{
                background-color: {t['bg_primary']};
                border: 1px solid {t['border']};
                border-radius: 12px;
            }}
            QTabBar::tab {{
                background-color: {t['bg_tertiary']};
                color: {t['text_secondary']};
                padding: 8px 16px;
                border: 1px solid {t['border']};
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
                margin-right: 2px;
            }}
            QTabBar::tab:selected {{
                background-color: {t['bg_secondary']};
                color: {t['accent']};
            }}
            QTabBar::tab:hover {{
                color: {t['text_primary']};
            }}
            QGroupBox {{
                color: {t['text_primary']};
                border: 1px solid {t['border']};
                border-radius: 14px;
                margin-top: 12px;
                padding-top: 16px;
            }}
            QScrollArea {{
                border: none;
                background: transparent;
            }}
        """)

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
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        content = QWidget()
        layout = QVBoxLayout(content)

        # OpenAI
        og = QGroupBox("OpenAI")
        of = QFormLayout()
        self.openai_key_input = QLineEdit()
        self.openai_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_key_input.setPlaceholderText("sk-...")
        of.addRow(_form_label("API Key:"), self.openai_key_input)
        self.openai_url_input = QLineEdit()
        self.openai_url_input.setPlaceholderText("https://api.openai.com/v1")
        of.addRow(_form_label("Base URL:"), self.openai_url_input)
        og.setLayout(of)
        layout.addWidget(og)

        # DeepSeek
        dg = QGroupBox("DeepSeek")
        df = QFormLayout()
        self.deepseek_key_input = QLineEdit()
        self.deepseek_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.deepseek_key_input.setPlaceholderText("sk-...")
        df.addRow(_form_label("API Key:"), self.deepseek_key_input)
        self.deepseek_url_input = QLineEdit()
        self.deepseek_url_input.setPlaceholderText("https://api.deepseek.com/v1")
        df.addRow(_form_label("Base URL:"), self.deepseek_url_input)
        dg.setLayout(df)
        layout.addWidget(dg)

        # Zhipu
        zg = QGroupBox("Zhipu (GLM)")
        zf = QFormLayout()
        self.zhipu_key_input = QLineEdit()
        self.zhipu_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.zhipu_key_input.setPlaceholderText("your-api-key...")
        zf.addRow(_form_label("API Key:"), self.zhipu_key_input)
        self.zhipu_url_input = QLineEdit()
        self.zhipu_url_input.setPlaceholderText("https://open.bigmodel.cn/api/paas/v4")
        zf.addRow(_form_label("Base URL:"), self.zhipu_url_input)
        zg.setLayout(zf)
        layout.addWidget(zg)

        # Anthropic
        ag = QGroupBox("Anthropic")
        af = QFormLayout()
        self.anthropic_key_input = QLineEdit()
        self.anthropic_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.anthropic_key_input.setPlaceholderText("sk-ant-...")
        af.addRow(_form_label("API Key:"), self.anthropic_key_input)
        ag.setLayout(af)
        layout.addWidget(ag)

        # iFlytek ASR
        ig = QGroupBox("讯飞 iFlytek ASR")
        ilf = QFormLayout()
        self.iflytek_app_id_input = QLineEdit()
        self.iflytek_app_id_input.setPlaceholderText("Your App ID from console.xfyun.cn")
        ilf.addRow(_form_label("App ID:"), self.iflytek_app_id_input)
        self.iflytek_api_key_input = QLineEdit()
        self.iflytek_api_key_input.setPlaceholderText("Your API Key")
        ilf.addRow(_form_label("API Key:"), self.iflytek_api_key_input)
        self.iflytek_api_secret_input = QLineEdit()
        self.iflytek_api_secret_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.iflytek_api_secret_input.setPlaceholderText("Your API Secret")
        ilf.addRow(_form_label("API Secret:"), self.iflytek_api_secret_input)
        ig.setLayout(ilf)
        layout.addWidget(ig)

        layout.addStretch()
        sc.setWidget(content)

        outer = QVBoxLayout(tab)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(sc)
        return tab

    def _create_model_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.translation_engine_combo = QComboBox()
        self.translation_engine_combo.addItems([
            "openai", "deepseek", "zhipu", "anthropic", "openai_compatible",
        ])
        layout.addRow(_form_label("Engine:"), self.translation_engine_combo)

        self.model_combo = QComboBox()
        self.model_combo.addItems([
            "gpt-4o-mini", "gpt-4o", "gpt-4.1-mini",
            "deepseek-chat", "deepseek-reasoner",
            "glm-4-flash", "glm-4-plus", "glm-4-air",
            "claude-3-haiku-20240307", "claude-sonnet-4-20250514",
        ])
        self.model_combo.setEditable(True)
        layout.addRow(_form_label("Model:"), self.model_combo)

        self.temperature_combo = QComboBox()
        self.temperature_combo.addItems(["0.1", "0.2", "0.3", "0.5", "0.7"])
        self.temperature_combo.setCurrentText("0.3")
        layout.addRow(_form_label("Temperature:"), self.temperature_combo)

        return tab

    def _create_audio_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.asr_engine_combo = QComboBox()
        self.asr_engine_combo.addItems(["iflytek", "sapi", "voice_typing", "whisper"])
        self.asr_engine_combo.setToolTip(
            "iflytek: cloud ASR (high accuracy, needs credentials)\n"
            "sapi: Windows built-in dictation (offline, lower accuracy)\n"
            "voice_typing: Windows Win+H voice typing (high accuracy, dialog-based)\n"
            "whisper: local offline Whisper ASR (no credentials, first run downloads model)"
        )
        layout.addRow(_form_label("ASR Engine:"), self.asr_engine_combo)

        self.asr_language_combo = QComboBox()
        self.asr_language_combo.addItems([
            "en_us", "zh_cn",
        ])
        self.asr_language_combo.setCurrentText("en_us")
        layout.addRow(_form_label("ASR Language:"), self.asr_language_combo)

        # Whisper local model size (only used when ASR Engine = whisper)
        self.whisper_model_combo = QComboBox()
        self.whisper_model_combo.addItems([
            "tiny", "base", "small", "medium", "large-v3",
        ])
        self.whisper_model_combo.setCurrentText("base")
        self.whisper_model_combo.setToolTip(
            "本地 Whisper 模型大小。越大越准但越慢。\n"
            "CPU 上推荐 base；卡顿明显可选 tiny。\n"
            "（仅当 ASR Engine 选 whisper 时生效；切换大小首次运行会下载模型）"
        )
        layout.addRow(_form_label("Whisper Model:"), self.whisper_model_combo)

        # Low-latency mode: shorter pauses end a sentence sooner so translation
        # streams out sentence-by-sentence instead of waiting for a long pause.
        self.low_latency_checkbox = QCheckBox("低延迟模式（说一句翻一句，停顿更短即出）")
        self.low_latency_checkbox.setToolTip(
            "开启：更短的停顿即判定一句结束，逐句快速输出（默认推荐）。\n"
            "关闭：等待更长停顿，断句更稳、更准，但延迟更高。"
        )
        layout.addRow(_form_label("低延迟:"), self.low_latency_checkbox)

        return tab

    def _create_tts_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)

        self.tts_enabled_checkbox = QCheckBox("启用 TTS")
        layout.addRow(_form_label(""), self.tts_enabled_checkbox)

        self.tts_engine_combo = QComboBox()
        self.tts_engine_combo.addItems(["sapi", "edge_tts"])
        self.tts_engine_combo.setToolTip(
            "sapi: Windows 本地语音合成（离线可用，音质一般）\n"
            "edge_tts: Microsoft Edge 在线神经网络语音（高质量，需联网）"
        )
        layout.addRow(_form_label("TTS Engine:"), self.tts_engine_combo)

        self.tts_voice_combo = QComboBox()
        self.tts_voice_combo.setEditable(True)
        self.tts_voice_combo.setToolTip(
            "SAPI 示例: Microsoft Huihui\n"
            "Edge TTS 示例: zh-CN-XiaoxiaoNeural"
        )
        self.tts_voice_combo.addItems([
            "Microsoft Huihui", "Microsoft Zira",
            "zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural",
            "zh-CN-YunjianNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunyangNeural",
        ])
        layout.addRow(_form_label("Voice:"), self.tts_voice_combo)

        return tab

    def _load_settings(self):
        """Load current settings into the form."""
        self.openai_key_input.setText(config.openai_api_key)
        self.openai_url_input.setText(config.openai_base_url)
        self.anthropic_key_input.setText(config.anthropic_api_key)
        self.deepseek_key_input.setText(config.deepseek_api_key)
        self.deepseek_url_input.setText(config.deepseek_base_url)
        self.zhipu_key_input.setText(config.zhipu_api_key)
        self.zhipu_url_input.setText(config.zhipu_base_url)

        self.iflytek_app_id_input.setText(config.iflytek_app_id)
        self.iflytek_api_key_input.setText(config.iflytek_api_key)
        self.iflytek_api_secret_input.setText(config.iflytek_api_secret)

        self.translation_engine_combo.setCurrentText(config.translation_provider)
        self.model_combo.setCurrentText(config.translation_model)
        self.asr_language_combo.setCurrentText(config.asr_language)

        # ASR engine selector
        idx = self.asr_engine_combo.findText(config.asr_engine)
        if idx >= 0:
            self.asr_engine_combo.setCurrentIndex(idx)

        # Whisper model size + low-latency mode
        self.whisper_model_combo.setCurrentText(
            str(config.get("asr.whisper.model_size", "base"))
        )
        low_latency = str(config.get("asr.low_latency_mode", True)).lower() == "true"
        self.low_latency_checkbox.setChecked(low_latency)

        tts_enabled = str(config.get("tts.enabled", "false")).lower() == "true"
        self.tts_enabled_checkbox.setChecked(tts_enabled)

        # TTS engine
        tts_engine = config.get("tts.engine", "sapi")
        idx = self.tts_engine_combo.findText(tts_engine)
        if idx >= 0:
            self.tts_engine_combo.setCurrentIndex(idx)

        self.tts_voice_combo.setEditText(config.tts_voice or "")

    def _save_settings(self):
        """Save settings persistently to ~/.ai_sia_config.yaml."""
        data = {
            "api": {
                "openai": {
                    "api_key": self.openai_key_input.text(),
                    "base_url": self.openai_url_input.text(),
                },
                "anthropic": {
                    "api_key": self.anthropic_key_input.text(),
                },
                "deepseek": {
                    "api_key": self.deepseek_key_input.text(),
                    "base_url": self.deepseek_url_input.text(),
                },
                "zhipu": {
                    "api_key": self.zhipu_key_input.text(),
                    "base_url": self.zhipu_url_input.text(),
                },
            },
            "translation": {
                "engine": self.translation_engine_combo.currentText(),
                "model": self.model_combo.currentText(),
                "temperature": float(self.temperature_combo.currentText()),
            },
            "asr": {
                "engine": self.asr_engine_combo.currentText(),
                "language": self.asr_language_combo.currentText(),
                "low_latency_mode": self.low_latency_checkbox.isChecked(),
                "whisper": {
                    "model_size": self.whisper_model_combo.currentText(),
                },
                "iflytek": {
                    "app_id": self.iflytek_app_id_input.text(),
                    "api_key": self.iflytek_api_key_input.text(),
                    "api_secret": self.iflytek_api_secret_input.text(),
                },
            },
            "tts": {
                "enabled": self.tts_enabled_checkbox.isChecked(),
                "engine": self.tts_engine_combo.currentText(),
                "voice": self.tts_voice_combo.currentText(),
            },
        }

        # Write to disk
        try:
            with open(USER_CONFIG_PATH, "w", encoding="utf-8") as f:
                yaml.safe_dump(data, f, allow_unicode=True, default_flow_style=False)
        except Exception as e:
            QMessageBox.warning(self, "Save Failed", f"Could not write config:\n{e}")
            return

        # Also update in-memory config for immediate use without restart.
        # Merge (not replace) so nested keys we didn't edit here — e.g.
        # asr.iflytek.ws_url, asr.whisper.compute_type — survive.
        from ..config import _merge_dicts
        for section in ("api", "translation", "asr", "tts"):
            existing = config._config.get(section, {})
            if isinstance(existing, dict):
                config._config[section] = _merge_dicts(existing, data[section])
            else:
                config._config[section] = data[section]

        QMessageBox.information(
            self, "Saved",
            "Settings saved.\nChanges take effect on next pipeline start."
        )
        self.accept()

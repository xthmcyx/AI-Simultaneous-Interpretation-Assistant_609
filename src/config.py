"""Application configuration management.

Loads settings from YAML config files and environment variables.
"""

import os
import sys
import yaml
from pathlib import Path
from typing import Any, Optional


def _get_config_dir() -> Path:
    """Return the config directory, works both dev and PyInstaller frozen."""
    if getattr(sys, "frozen", False):
        # Running as PyInstaller bundle — config is in sys._MEIPASS
        return Path(sys._MEIPASS) / "config"
    else:
        # Running from source
        return Path(__file__).parent.parent / "config"


# Default config paths
CONFIG_DIR = _get_config_dir()
DEFAULT_CONFIG_PATH = CONFIG_DIR / "default_config.yaml"
PROMPTS_CONFIG_PATH = CONFIG_DIR / "prompts.yaml"


def _load_yaml(path: Path) -> dict:
    """Load a YAML file, returning empty dict if not found."""
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


def _merge_dicts(base: dict, override: dict) -> dict:
    """Deep merge two dictionaries."""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge_dicts(result[key], value)
        else:
            result[key] = value
    return result


class Config:
    """Application configuration with YAML + env var support."""

    # Path where settings dialog persists user overrides
    USER_CONFIG_PATH = Path(os.path.expanduser("~")) / ".ai_sia_config.yaml"

    def __init__(self, config_path: Optional[Path] = None):
        self._config = _load_yaml(config_path or DEFAULT_CONFIG_PATH)
        self._prompts = _load_yaml(PROMPTS_CONFIG_PATH)

        # Merge persisted user settings (saved via settings dialog)
        user_data = _load_yaml(self.USER_CONFIG_PATH)
        if user_data:
            self._config = _merge_dicts(self._config, user_data)

        self._apply_env_overrides()

    def _apply_env_overrides(self):
        """Override config values from environment variables."""
        env_mappings = {
            "OPENAI_API_KEY": "api.openai.api_key",
            "OPENAI_BASE_URL": "api.openai.base_url",
            "ANTHROPIC_API_KEY": "api.anthropic.api_key",
            "DEEPSEEK_API_KEY": "api.deepseek.api_key",
            "DEEPSEEK_BASE_URL": "api.deepseek.base_url",
            "ZHIPU_API_KEY": "api.zhipu.api_key",
            "ZHIPU_BASE_URL": "api.zhipu.base_url",
            "IFLYTEK_APP_ID": "asr.iflytek.app_id",
            "IFLYTEK_API_KEY": "asr.iflytek.api_key",
            "IFLYTEK_API_SECRET": "asr.iflytek.api_secret",
            "ASR_ENGINE": "asr.engine",
            "ASR_LANGUAGE": "asr.language",
            "AUDIO_SOURCE": "audio.default_source",
            "TTS_VOICE": "tts.voice",
        }
        for env_var, config_path in env_mappings.items():
            value = os.environ.get(env_var)
            if value:
                self._set_nested(config_path, value)

    def _set_nested(self, path: str, value: str):
        """Set a nested config value using dot notation."""
        keys = path.split(".")
        target = self._config
        for key in keys[:-1]:
            if key not in target:
                target[key] = {}
            target = target[key]
        target[keys[-1]] = value

    def get(self, path: str, default: Any = None) -> Any:
        """Get a config value by dot-notation path."""
        keys = path.split(".")
        value = self._config
        for key in keys:
            if isinstance(value, dict):
                value = value.get(key)
            else:
                return default
        return value if value is not None else default

    @property
    def openai_api_key(self) -> str:
        return self.get("api.openai.api_key", "")

    @property
    def openai_base_url(self) -> str:
        return self.get("api.openai.base_url", "https://api.openai.com/v1")

    @property
    def anthropic_api_key(self) -> str:
        return self.get("api.anthropic.api_key", "")

    @property
    def deepseek_api_key(self) -> str:
        return self.get("api.deepseek.api_key", "")

    @property
    def deepseek_base_url(self) -> str:
        return self.get("api.deepseek.base_url", "https://api.deepseek.com/v1")

    @property
    def zhipu_api_key(self) -> str:
        return self.get("api.zhipu.api_key", "")

    @property
    def zhipu_base_url(self) -> str:
        return self.get("api.zhipu.base_url", "https://open.bigmodel.cn/api/paas/v4")

    @property
    def asr_engine(self) -> str:
        """Return the ASR engine type: iflytek."""
        return self.get("asr.engine", "iflytek")

    @property
    def asr_language(self) -> str:
        """Return the ASR source language code (e.g. en_us, zh_cn)."""
        return self.get("asr.language", "en_us")

    @property
    def iflytek_app_id(self) -> str:
        return self.get("asr.iflytek.app_id", "")

    @property
    def iflytek_api_key(self) -> str:
        return self.get("asr.iflytek.api_key", "")

    @property
    def iflytek_api_secret(self) -> str:
        """Return the iFlytek API Secret (used for IAT HMAC-SHA256 auth)."""
        return self.get("asr.iflytek.api_secret", "")

    @property
    def iflytek_ws_url(self) -> str:
        return self.get("asr.iflytek.ws_url", "wss://ws-api.xfyun.cn/v2/iat")

    @property
    def translation_model(self) -> str:
        return self.get("translation.model", "gpt-4o-mini")

    @property
    def translation_provider(self) -> str:
        """Return the translation provider: openai, anthropic, deepseek, zhipu, or openai_compatible."""
        return self.get("translation.engine", "openai")

    @property
    def translation_temperature(self) -> float:
        return float(self.get("translation.temperature", "0.3"))

    @property
    def translation_max_tokens(self) -> int:
        return int(self.get("translation.max_tokens", "200"))

    @property
    def tts_engine_type(self) -> str:
        """Return the TTS engine type: sapi | edge_tts."""
        return self.get("tts.engine", "sapi")

    @property
    def tts_voice(self) -> str:
        return self.get("tts.voice", "")

    @property
    def tts_enabled(self) -> bool:
        return str(self.get("tts.enabled", "true")).lower() == "true"

    def get_prompt(self, name: str, default: str = "") -> str:
        """Get a prompt template by name."""
        return self._prompts.get(name, default)


# Global config instance
config = Config()

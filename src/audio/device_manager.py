"""Audio device enumeration and management."""

import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class AudioDevice:
    """Represents an audio input/output device."""

    index: int
    name: str
    max_input_channels: int
    max_output_channels: int
    default_sample_rate: int
    is_loopback: bool = False

    @property
    def display_name(self) -> str:
        loopback_tag = " [Loopback]" if self.is_loopback else ""
        return f"{self.name}{loopback_tag}"


class DeviceManager:
    """Manages audio device enumeration and selection."""

    def __init__(self):
        self._pyaudio = None
        self._devices: list[AudioDevice] = []

    @property
    def pyaudio(self):
        """Lazy-load PyAudio instance."""
        if self._pyaudio is None:
            import pyaudio

            self._pyaudio = pyaudio.PyAudio()
        return self._pyaudio

    def refresh(self) -> list[AudioDevice]:
        """Re-enumerate all audio devices."""
        self._devices.clear()

        try:
            for i in range(self.pyaudio.get_device_count()):
                info = self.pyaudio.get_device_info_by_index(i)
                device = AudioDevice(
                    index=i,
                    name=info.get("name", "Unknown"),
                    max_input_channels=info.get("maxInputChannels", 0),
                    max_output_channels=info.get("maxOutputChannels", 0),
                    default_sample_rate=int(info.get("defaultSampleRate", 44100)),
                )
                self._devices.append(device)
        except Exception as e:
            logger.error("Failed to enumerate audio devices: %s", e)

        return self._devices

    def find_input_devices(self) -> list[AudioDevice]:
        """Get all devices with input channels."""
        if not self._devices:
            self.refresh()
        return [d for d in self._devices if d.max_input_channels > 0]

    def find_output_devices(self) -> list[AudioDevice]:
        """Get all devices with output channels."""
        if not self._devices:
            self.refresh()
        return [d for d in self._devices if d.max_output_channels > 0]

    def find_loopback_devices(self) -> list[AudioDevice]:
        """Find WASAPI loopback devices (Windows only).

        Loopback devices allow capturing system audio output.
        They typically have 'loopback' in their name or
        are WASAPI host devices with input channels.
        """
        if not self._devices:
            self.refresh()

        loopback_devices = []
        for d in self._devices:
            name_lower = d.name.lower()
            # WASAPI loopback devices usually contain these keywords
            if any(
                keyword in name_lower
                for keyword in ["loopback", "wasapi", "stereo mix", "what u hear"]
            ):
                d.is_loopback = True
                loopback_devices.append(d)

        # If no explicit loopback found, try pyaudiowpatch
        if not loopback_devices:
            try:
                loopback_devices = self._find_wasapi_loopback()
            except ImportError:
                logger.warning(
                    "pyaudiowpatch not available. Install for system audio capture."
                )

        return loopback_devices

    def _find_wasapi_loopback(self) -> list[AudioDevice]:
        """Use pyaudiowpatch to find WASAPI loopback devices."""
        import pyaudiowpatch as pyaudio

        wasapi_info = None
        for i in range(self.pyaudio.get_device_count()):
            info = self.pyaudio.get_device_info_by_index(i)
            if info.get("hostApi") == pyaudio.paWASAPI:
                wasapi_info = info
                break

        if wasapi_info is None:
            return []

        loopback_devices = []
        for i in range(self.pyaudio.get_device_count()):
            info = self.pyaudio.get_device_info_by_index(i)
            if (
                info.get("hostApi") == wasapi_info.get("hostApi")
                and info.get("maxInputChannels", 0) > 0
                and "loopback" in info.get("name", "").lower()
            ):
                device = AudioDevice(
                    index=i,
                    name=info.get("name", "Unknown"),
                    max_input_channels=info.get("maxInputChannels", 0),
                    max_output_channels=info.get("maxOutputChannels", 0),
                    default_sample_rate=int(info.get("defaultSampleRate", 44100)),
                    is_loopback=True,
                )
                loopback_devices.append(device)

        return loopback_devices

    def get_default_input_device(self) -> Optional[AudioDevice]:
        """Get the default input device."""
        try:
            info = self.pyaudio.get_default_input_device_info()
            for d in self._devices:
                if d.index == info.get("index"):
                    return d
        except Exception:
            pass
        inputs = self.find_input_devices()
        return inputs[0] if inputs else None

    def get_default_output_device(self) -> Optional[AudioDevice]:
        """Get the default output device."""
        try:
            info = self.pyaudio.get_default_output_device_info()
            for d in self._devices:
                if d.index == info.get("index"):
                    return d
        except Exception:
            pass
        outputs = self.find_output_devices()
        return outputs[0] if outputs else None

    def cleanup(self):
        """Release PyAudio resources."""
        if self._pyaudio:
            self._pyaudio.terminate()
            self._pyaudio = None


# Global device manager
device_manager = DeviceManager()

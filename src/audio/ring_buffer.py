"""Thread-safe ring buffer for audio samples."""

import threading
import numpy as np
import logging

logger = logging.getLogger(__name__)


class RingBuffer:
    """Thread-safe circular buffer for storing PCM audio samples.

    Designed for single-producer (audio callback) and single-consumer (ASR processor)
    access pattern with minimal lock contention.
    """

    def __init__(self, capacity_seconds: float = 10.0, sample_rate: int = 16000):
        """
        Args:
            capacity_seconds: Buffer capacity in seconds.
            sample_rate: Audio sample rate in Hz.
        """
        self.sample_rate = sample_rate
        self.capacity = int(capacity_seconds * sample_rate)
        # Use a power-of-2 capacity for efficient modulo
        actual_capacity = 1
        while actual_capacity < self.capacity:
            actual_capacity *= 2
        self.capacity = actual_capacity
        self._buffer = np.zeros(self.capacity, dtype=np.float32)
        self._write_pos = 0  # Next position to write
        self._read_pos = 0   # Next position to read
        self._lock = threading.Lock()
        self._data_available = threading.Event()
        self._total_written = 0
        self._total_read = 0

    def write(self, data: np.ndarray):
        """Write audio samples to the buffer.

        Args:
            data: Float32 numpy array of audio samples.
        """
        if len(data) == 0:
            return

        with self._lock:
            remaining = self._capacity_remaining()
            if len(data) > remaining:
                logger.warning(
                    "Ring buffer overflow: discarding %d samples",
                    len(data) - remaining,
                )
                data = data[:remaining]

            # Write data, potentially wrapping around
            write_end = self._write_pos + len(data)
            if write_end <= self.capacity:
                self._buffer[self._write_pos : write_end] = data
            else:
                first_part = self.capacity - self._write_pos
                self._buffer[self._write_pos :] = data[:first_part]
                self._buffer[: write_end - self.capacity] = data[first_part:]

            self._write_pos = write_end % self.capacity
            self._total_written += len(data)

        self._data_available.set()

    def read(self, num_samples: int, timeout: float = 0.5) -> np.ndarray:
        """Read audio samples from the buffer.

        Args:
            num_samples: Maximum number of samples to read.
            timeout: Seconds to wait for data if buffer is empty.

        Returns:
            Float32 numpy array of audio samples (may be shorter than requested).
        """
        available = self.available_samples()
        if available == 0:
            self._data_available.wait(timeout=timeout)
            self._data_available.clear()
            available = self.available_samples()
            if available == 0:
                return np.array([], dtype=np.float32)

        to_read = min(num_samples, available)

        with self._lock:
            read_end = self._read_pos + to_read
            if read_end <= self.capacity:
                result = self._buffer[self._read_pos : read_end].copy()
            else:
                first_part = self.capacity - self._read_pos
                result = np.concatenate(
                    [
                        self._buffer[self._read_pos :].copy(),
                        self._buffer[: read_end - self.capacity].copy(),
                    ]
                )

            self._read_pos = read_end % self.capacity
            self._total_read += to_read

        return result

    def read_all(self) -> np.ndarray:
        """Read all available samples."""
        return self.read(self.available_samples())

    def available_samples(self) -> int:
        """Number of samples available for reading."""
        if self._write_pos >= self._read_pos:
            return self._write_pos - self._read_pos
        else:
            return self.capacity - self._read_pos + self._write_pos

    def _capacity_remaining(self) -> int:
        """Free space in the buffer."""
        return self.capacity - self.available_samples() - 1

    @property
    def available_seconds(self) -> float:
        """Available audio duration in seconds."""
        return self.available_samples() / self.sample_rate

    @property
    def total_processed(self) -> float:
        """Total audio processed in seconds."""
        return self._total_read / self.sample_rate

    def clear(self):
        """Reset the buffer."""
        with self._lock:
            self._write_pos = 0
            self._read_pos = 0
            self._total_written = 0
            self._total_read = 0
            self._data_available.clear()

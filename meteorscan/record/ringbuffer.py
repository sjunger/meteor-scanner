"""Ring buffer for the pre-roll.

The trigger fires only when a ping is already over.  Without a pre-roll
buffer, precisely the beginning gets cut off - that is, the steep edge by
which underdense is told from overdense.
"""
from __future__ import annotations

from collections import deque

import numpy as np


class IqRing:
    """Ring buffer for decimated baseband samples."""

    def __init__(self, sample_rate: float, seconds: float) -> None:
        self.sample_rate = float(sample_rate)
        self.capacity = max(1024, int(round(sample_rate * seconds)))
        self._buf = np.zeros(self.capacity, dtype=np.complex64)
        self._total = 0                 # samples ever written
        self._t0: float | None = None   # time of stream sample 0
        self.resync_after = 0.5

    def push(self, samples: np.ndarray, timestamp: float) -> None:
        n = len(samples)
        if n == 0:
            return
        expected = (None if self._t0 is None
                    else self._t0 + self._total / self.sample_rate)
        if expected is None or abs(timestamp - expected) > self.resync_after:
            self._t0 = timestamp - self._total / self.sample_rate

        if n >= self.capacity:
            self._buf[:] = samples[-self.capacity:]
        else:
            pos = self._total % self.capacity
            end = pos + n
            if end <= self.capacity:
                self._buf[pos:end] = samples
            else:
                split = self.capacity - pos
                self._buf[pos:] = samples[:split]
                self._buf[:end - self.capacity] = samples[split:]
        self._total += n

    def extract(self, t_start: float, t_end: float) -> tuple[np.ndarray, float]:
        """Fetch a section; returns (samples, actual start time)."""
        if self._t0 is None or self._total == 0:
            return np.zeros(0, dtype=np.complex64), t_start
        first = max(0, self._total - self.capacity)
        g0 = int(round((t_start - self._t0) * self.sample_rate))
        g1 = int(round((t_end - self._t0) * self.sample_rate))
        g0 = max(g0, first)
        g1 = min(g1, self._total)
        if g1 <= g0:
            return np.zeros(0, dtype=np.complex64), t_start
        idx = np.arange(g0, g1) % self.capacity
        return self._buf[idx].copy(), self._t0 + g0 / self.sample_rate


class FrameRing:
    """Ring buffer for spectrogram rows."""

    def __init__(self, row_rate: float, seconds: float) -> None:
        self._rows: deque[tuple[float, np.ndarray]] = deque(
            maxlen=max(16, int(round(row_rate * seconds))))

    def push(self, timestamp: float, power_db: np.ndarray) -> None:
        self._rows.append((timestamp, power_db))

    def extract(self, t_start: float, t_end: float) -> tuple[np.ndarray, np.ndarray]:
        picked = [(t, p) for t, p in self._rows if t_start <= t <= t_end]
        if not picked:
            return np.zeros(0), np.zeros((0, 0), dtype=np.float32)
        times = np.array([t for t, _ in picked])
        power = np.stack([p for _, p in picked])
        return times, power

    @property
    def newest(self) -> float | None:
        return self._rows[-1][0] if self._rows else None

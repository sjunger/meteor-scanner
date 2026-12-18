"""Sliding spectrogram with overlap."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class SpectrumFrame:
    """One waterfall row."""
    #: Power in dB, already cropped to the display band.
    power_db: np.ndarray
    #: Unix time (UTC) of the middle of the window.
    timestamp: float
    #: Frequency axis in Hz relative to the wanted signal.
    freqs: np.ndarray


class Spectrograph:
    def __init__(self, sample_rate: float, nfft: int, hop: int,
                 display_bw: float | None = None) -> None:
        if hop > nfft:
            raise ValueError("hop must not be larger than nfft")
        self.sample_rate = float(sample_rate)
        self.nfft = int(nfft)
        self.hop = int(hop)
        self.window = np.hanning(self.nfft).astype(np.float32)
        # Normalization, so that the level stays independent of nfft/window
        self._scale = 1.0 / (np.sum(self.window) + 1e-20)

        full = np.fft.fftshift(np.fft.fftfreq(self.nfft, 1.0 / self.sample_rate))
        if display_bw is None:
            self._sel = slice(None)
        else:
            half = display_bw / 2.0
            idx = np.nonzero(np.abs(full) <= half)[0]
            self._sel = slice(idx[0], idx[-1] + 1)
        self.freqs = full[self._sel]

        self._buf = np.zeros(0, dtype=np.complex64)
        #: Time stamp of the first sample in ``_buf``.
        self._buf_start: float | None = None
        #: Time deviation from which on the internal sample clock is set to
        #: the system time (after dropped blocks).
        self.resync_after = 0.5

    @property
    def bin_width(self) -> float:
        return self.sample_rate / self.nfft

    def feed(self, samples: np.ndarray, timestamp: float) -> list[SpectrumFrame]:
        """Feed in samples, return finished rows.

        ``timestamp`` is the Unix time of the first sample passed.
        """
        expected = (None if self._buf_start is None
                    else self._buf_start + len(self._buf) / self.sample_rate)
        if expected is None or abs(timestamp - expected) > self.resync_after:
            # First start or gap (dropped blocks): set the clock, otherwise
            # the time axis drifts away from UTC.
            self._buf_start = timestamp - len(self._buf) / self.sample_rate
        self._buf = np.concatenate((self._buf, samples))

        frames: list[SpectrumFrame] = []
        pos = 0
        while len(self._buf) - pos >= self.nfft:
            block = self._buf[pos:pos + self.nfft] * self.window
            spec = np.fft.fftshift(np.fft.fft(block))
            mag = np.abs(spec[self._sel]) * self._scale
            power_db = 20.0 * np.log10(mag + 1e-12)
            centre = self._buf_start + (pos + self.nfft / 2.0) / self.sample_rate
            frames.append(SpectrumFrame(power_db.astype(np.float32), centre,
                                        self.freqs))
            pos += self.hop

        if pos:
            self._buf_start += pos / self.sample_rate
            self._buf = self._buf[pos:].copy()
        return frames

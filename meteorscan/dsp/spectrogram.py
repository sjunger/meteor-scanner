"""Gleitendes Spektrogramm mit Ueberlappung."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class SpectrumFrame:
    """Eine Wasserfallzeile."""
    #: Leistung in dB, bereits auf das Anzeigeband beschnitten.
    power_db: np.ndarray
    #: Unix-Zeit (UTC) der Fenstermitte.
    timestamp: float
    #: Frequenzachse in Hz relativ zum Nutzsignal.
    freqs: np.ndarray


class Spectrograph:
    def __init__(self, sample_rate: float, nfft: int, hop: int,
                 display_bw: float | None = None) -> None:
        if hop > nfft:
            raise ValueError("hop darf nicht groesser als nfft sein")
        self.sample_rate = float(sample_rate)
        self.nfft = int(nfft)
        self.hop = int(hop)
        self.window = np.hanning(self.nfft).astype(np.float32)
        # Normierung, damit der Pegel unabhaengig von nfft/Fenster bleibt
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
        #: Zeitstempel des ersten Samples in ``_buf``.
        self._buf_start: float | None = None
        #: Zeitabweichung, ab der die interne Sampleuhr auf die Systemzeit
        #: nachgezogen wird (nach verworfenen Bloecken).
        self.resync_after = 0.5

    @property
    def bin_width(self) -> float:
        return self.sample_rate / self.nfft

    def feed(self, samples: np.ndarray, timestamp: float) -> list[SpectrumFrame]:
        """Samples einspeisen, fertige Zeilen zurueckgeben.

        ``timestamp`` ist die Unix-Zeit des ersten uebergebenen Samples.
        """
        expected = (None if self._buf_start is None
                    else self._buf_start + len(self._buf) / self.sample_rate)
        if expected is None or abs(timestamp - expected) > self.resync_after:
            # Erststart oder Luecke (verworfene Bloecke): Uhr nachfuehren,
            # sonst laeuft die Zeitachse gegenueber UTC weg.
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

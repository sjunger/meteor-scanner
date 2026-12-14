"""Digitaler Downconverter: Frequenzverschiebung + polyphase Dezimation.

Beide Stufen sind zustandsbehaftet und blockgroessen-unabhaengig: die Ausgabe
ist bitgenau identisch zu der eines Durchlaufs ueber den gesamten Datenstrom.
Das ist hier nicht Pedanterie - Filtereinschwinger an Blockgrenzen wuerden im
Wasserfall als periodische Streifen erscheinen und schwache Pings zudecken.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import firwin, upfirdn


class Nco:
    """Phasenkontinuierlicher Mischer (komplexes Drehzeiger-Signal)."""

    def __init__(self, freq: float, sample_rate: float) -> None:
        self.sample_rate = float(sample_rate)
        self._phase = 0.0
        self._step = 0.0
        self.freq = freq

    @property
    def freq(self) -> float:
        return self._freq

    @freq.setter
    def freq(self, value: float) -> None:
        self._freq = float(value)
        self._step = -2.0 * np.pi * self._freq / self.sample_rate

    def mix(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        # Phase in float64 akkumulieren und modulo 2*pi halten, sonst verliert
        # man nach einigen Minuten Laufzeit Nachkommastellen.
        phase = self._phase + self._step * np.arange(n, dtype=np.float64)
        self._phase = float((self._phase + self._step * n) % (2.0 * np.pi))
        lo = np.exp(1j * phase).astype(np.complex64)
        return x * lo


class PolyphaseDecimator:
    """Tiefpass + Dezimation um ``factor`` per Overlap-Save.

    Die Filterlaenge wird als ``taps_per_phase * factor + 1`` gewaehlt.  Damit
    ist ``len(h) - 1`` ein Vielfaches von ``factor``, die Ausgabephase von
    :func:`upfirdn` passt ohne Nachkorrektur, und es reicht, die ersten
    ``taps_per_phase`` Ausgabewerte je Block zu verwerfen.
    """

    def __init__(self, factor: int, taps_per_phase: int = 8,
                 cutoff: float = 0.4) -> None:
        if factor < 1:
            raise ValueError("factor muss >= 1 sein")
        self.factor = int(factor)
        self.taps_per_phase = int(taps_per_phase)
        if self.factor == 1:
            self.taps = np.ones(1, dtype=np.float32)
        else:
            ntaps = self.taps_per_phase * self.factor + 1
            # cutoff bezogen auf die Nyquistfrequenz *nach* der Dezimation
            self.taps = firwin(ntaps, 2.0 * cutoff / self.factor).astype(np.float32)
        self._tail = np.zeros(len(self.taps) - 1, dtype=np.complex64)
        self._pending = np.zeros(0, dtype=np.complex64)

    def process(self, x: np.ndarray) -> np.ndarray:
        if self.factor == 1:
            return np.asarray(x, dtype=np.complex64)

        x = np.asarray(x, dtype=np.complex64)
        if len(self._pending):
            x = np.concatenate((self._pending, x))
        # nur volle Vielfache des Dezimationsfaktors verarbeiten, Rest merken
        usable = (len(x) // self.factor) * self.factor
        self._pending = x[usable:].copy()
        if usable == 0:
            return np.zeros(0, dtype=np.complex64)
        x = x[:usable]

        buf = np.concatenate((self._tail, x))
        # Der Ueberhang muss immer genau len(taps)-1 Samples lang bleiben,
        # auch wenn ein Block kuerzer als das Filter ist - sonst verschiebt
        # sich die Ausgabephase.
        self._tail = buf[-(len(self.taps) - 1):].copy()
        y = upfirdn(self.taps, buf, up=1, down=self.factor)
        k = self.taps_per_phase
        return y[k:k + usable // self.factor].astype(np.complex64)


class Ddc:
    """Mischer + Dezimator als eine Einheit."""

    def __init__(self, sample_rate: float, shift: float, factor: int,
                 taps_per_phase: int = 8) -> None:
        self.nco = Nco(shift, sample_rate)
        self.decim = PolyphaseDecimator(factor, taps_per_phase)
        self.sample_rate_out = sample_rate / factor

    def process(self, x: np.ndarray) -> np.ndarray:
        return self.decim.process(self.nco.mix(x))

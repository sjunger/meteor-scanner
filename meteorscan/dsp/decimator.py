"""Digital down-converter: frequency shift + polyphase decimation.

Both stages are stateful and independent of the block size: the output is
the same as that of one pass over the entire data stream, up to the rounding
of single precision.  This
is not pedantry here - filter transients at block boundaries would show up
in the waterfall as periodic stripes and cover weak pings.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import firwin


class Nco:
    """Phase-continuous mixer (complex rotating phasor)."""

    def __init__(self, freq: float, sample_rate: float) -> None:
        self.sample_rate = float(sample_rate)
        self._phase = 0.0
        self._step = 0.0
        #: One block of the oscillation starting at phase 0.  All blocks have
        #: the same length, so the expensive sine and cosine values are
        #: needed only once; on a Raspberry Pi they would be the largest
        #: single item of the computing time.
        self._table = np.zeros(0, dtype=np.complex64)
        self.freq = freq

    @property
    def freq(self) -> float:
        return self._freq

    @freq.setter
    def freq(self, value: float) -> None:
        self._freq = float(value)
        self._step = -2.0 * np.pi * self._freq / self.sample_rate
        self._table = np.zeros(0, dtype=np.complex64)

    def mix(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        table = self._table
        if len(table) < n:
            table = np.exp(1j * self._step * np.arange(n, dtype=np.float64)
                           ).astype(np.complex64)
            self._table = table
        # Accumulate the phase in float64 and keep it modulo 2*pi, otherwise
        # decimal places get lost after a few minutes of running time.
        start = np.complex64(np.exp(1j * self._phase))
        self._phase = float((self._phase + self._step * n) % (2.0 * np.pi))
        return x * (table[:n] * start)


class PolyphaseDecimator:
    """Low-pass filter + decimation by ``factor`` with overlap-save.

    The filter length is chosen as ``taps_per_phase * factor + 1``.  That
    makes ``len(h) - 1`` a multiple of ``factor``, so that the overlap holds
    exactly ``taps_per_phase`` output steps.

    The convolution is written as a matrix product: the samples form rows of
    ``factor`` values, the filter is cut into ``taps_per_phase`` sections of
    the same length, and each output value is the sum over consecutive rows.
    That gives the same result as ``scipy.signal.upfirdn``, but the work is
    done by the BLAS library.  Measured on the same core under Linux ARM64
    it takes 0.2 instead of 4.1 percent of the computing time - on a
    Raspberry Pi 4 the difference between comfortable and too slow.
    """

    def __init__(self, factor: int, taps_per_phase: int = 8,
                 cutoff: float = 0.4) -> None:
        if factor < 1:
            raise ValueError("factor must be >= 1")
        self.factor = int(factor)
        self.taps_per_phase = int(taps_per_phase)
        if self.factor == 1:
            self.taps = np.ones(1, dtype=np.float32)
        else:
            ntaps = self.taps_per_phase * self.factor + 1
            # cutoff relative to the Nyquist frequency *after* decimation
            self.taps = firwin(ntaps, 2.0 * cutoff / self.factor).astype(np.float32)
            # Columns in pairs, real and imaginary part: the samples are
            # seen as interleaved real numbers, so a real matrix suffices.
            backward = self.taps[::-1]
            sections = np.zeros((2 * self.factor, 2 * self.taps_per_phase),
                                dtype=np.float32)
            for p in range(self.taps_per_phase):
                part = backward[p * self.factor:(p + 1) * self.factor]
                sections[0::2, 2 * p] = part
                sections[1::2, 2 * p + 1] = part
            self._sections = sections
            self._last_tap = backward[-1]
        self._tail = np.zeros(len(self.taps) - 1, dtype=np.complex64)
        self._pending = np.zeros(0, dtype=np.complex64)

    def process(self, x: np.ndarray) -> np.ndarray:
        if self.factor == 1:
            return np.asarray(x, dtype=np.complex64)

        x = np.asarray(x, dtype=np.complex64)
        if len(self._pending):
            x = np.concatenate((self._pending, x))
        # process only full multiples of the decimation factor, keep the
        # rest
        usable = (len(x) // self.factor) * self.factor
        self._pending = x[usable:].copy()
        if usable == 0:
            return np.zeros(0, dtype=np.complex64)
        x = x[:usable]

        buf = np.concatenate((self._tail, x))
        # The overhang must always stay exactly len(taps)-1 samples long,
        # even if a block is shorter than the filter - otherwise the output
        # phase shifts.
        self._tail = buf[-(len(self.taps) - 1):].copy()
        return self._filter(buf, usable // self.factor)

    def _filter(self, buf: np.ndarray, count: int) -> np.ndarray:
        """``count`` output values; ``buf`` starts with the overlap."""
        phases = self.taps_per_phase
        rows = len(buf) // self.factor
        products = (buf.view(np.float32).reshape(rows, 2 * self.factor)
                    @ self._sections).reshape(rows, phases, 2)
        y = products[:count, 0].copy()
        for p in range(1, phases):
            y += products[p:p + count, p]
        out = y.reshape(-1).view(np.complex64)
        # The one tap beyond the last full section: it lies on the first
        # sample of the row after the filter window.
        out += self._last_tap * buf[phases * self.factor::self.factor][:count]
        return out


class Ddc:
    """Mixer + decimator as one unit."""

    def __init__(self, sample_rate: float, shift: float, factor: int,
                 taps_per_phase: int = 8) -> None:
        self.nco = Nco(shift, sample_rate)
        self.decim = PolyphaseDecimator(factor, taps_per_phase)
        self.sample_rate_out = sample_rate / factor

    def process(self, x: np.ndarray) -> np.ndarray:
        return self.decim.process(self.nco.mix(x))

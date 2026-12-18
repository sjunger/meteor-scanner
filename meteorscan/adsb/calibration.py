"""Oszillatorfehler aus Flugzeugechos bestimmen.

Bei 143 MHz sind 1 ppm rund 143 Hz - mehr als das halbe Anzeigefenster.  Ein
unkalibrierter Empfaenger misst den Meteordoppler also systematisch falsch,
und der Traeger wandert waehrend des Warmlaufens sichtbar durchs Bild.

Mit ADS-B gibt es eine Referenz: fuer ein bekanntes Flugzeug laesst sich die
Frequenzverschiebung ausrechnen.  Die Differenz zur gemessenen Frequenz ist
der Fehler des eigenen Oszillators.

    beobachtet = gerechnet - Fehler   =>   Fehler = gerechnet - beobachtet

Geschaetzt wird ueber den Median: einzelne Fehlzuordnungen oder Echos, deren
Spitze nicht auf der Traegerlinie liegt, verschieben ihn nicht.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Sample:
    time: float
    observed: float
    predicted: float
    label: str

    @property
    def error(self) -> float:
        return self.predicted - self.observed


class Calibrator:
    def __init__(self, tune_freq: float, min_samples: int = 15,
                 window: float = 7200.0, max_error_hz: float = 800.0) -> None:
        self.tune_freq = float(tune_freq)
        self.min_samples = int(min_samples)
        self.window = float(window)
        #: Groesserer Versatz waere kein Oszillatorfehler mehr, sondern eine
        #: Fehlzuordnung - solche Punkte fliegen raus.
        self.max_error = float(max_error_hz)
        self.samples: deque[Sample] = deque(maxlen=2000)

    def add(self, when: float, observed: float, predicted: float,
            label: str = "") -> bool:
        if abs(predicted - observed) > self.max_error:
            return False
        self.samples.append(Sample(when, observed, predicted, label))
        self._prune(when)
        return True

    def _prune(self, now: float) -> None:
        cutoff = now - self.window
        while self.samples and self.samples[0].time < cutoff:
            self.samples.popleft()

    @property
    def count(self) -> int:
        return len(self.samples)

    @property
    def ready(self) -> bool:
        return self.count >= self.min_samples

    @property
    def offset_hz(self) -> float | None:
        """Geschaetzter Oszillatorfehler in Hz, oder None."""
        if not self.ready:
            return None
        return float(np.median([s.error for s in self.samples]))

    @property
    def spread_hz(self) -> float | None:
        """Streuung der Einzelwerte (MAD) - Guete der Schaetzung."""
        if not self.ready:
            return None
        errors = np.array([s.error for s in self.samples])
        return float(np.median(np.abs(errors - np.median(errors))))

    @property
    def ppm(self) -> float | None:
        offset = self.offset_hz
        if offset is None:
            return None
        return offset / self.tune_freq * 1e6

    def describe(self) -> str:
        if not self.ready:
            return ((f"Calibration: {self.count} of {self.min_samples} "
                    "aircraft echoes collected"))
        return ((f"Oscillator error {self.offset_hz:+.1f} Hz "
                f"({self.ppm:+.3f} ppm), spread {self.spread_hz:.1f} "
                f"Hz, from {self.count} aircraft echoes"))

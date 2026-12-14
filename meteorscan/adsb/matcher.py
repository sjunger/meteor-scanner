"""Ereignisse gegen bekannte Flugzeuge halten.

Der heuristische Flugzeugfilter im Detektor geht ueber Dauer und Dopplerhub -
er trifft meistens, aber eben nur meistens.  Mit ADS-B laesst sich statt
dessen ausrechnen, welche Frequenzverschiebung ein bekanntes Flugzeug an
diesem Ort und zu dieser Zeit erzeugen *muss*.  Passt sie zum Ereignis, ist
die Sache entschieden.

Geprueft wird nicht nur die Frequenz zum Zeitpunkt der Spitze, sondern der
ganze ueberstrichene Bereich: ein Flugzeug wandert waehrend des Ereignisses
weiter, und dieser Verlauf muss zum beobachteten Dopplerhub passen.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..detect.detector import Event
from .geometry import (Site, bistatic_doppler, bistatic_range, elevation_deg,
                       wavelength)
from .source import Aircraft, AdsbSource


@dataclass
class Match:
    aircraft: Aircraft
    predicted_lo: float
    predicted_hi: float
    #: Abstand zwischen vorhergesagtem und beobachtetem Doppler.
    error_hz: float

    @property
    def label(self) -> str:
        return self.aircraft.label


class AircraftMatcher:
    def __init__(self, source: AdsbSource, tx: Site, rx: Site,
                 signal_freq: float, tolerance_hz: float = 25.0,
                 max_range_km: float = 1200.0,
                 min_elevation_deg: float = -0.5,
                 max_age: float = 60.0) -> None:
        self.source = source
        self.tx = tx
        self.rx = rx
        self.wavelength = wavelength(signal_freq)
        self.tolerance = float(tolerance_hz)
        self.max_range = float(max_range_km) * 1000.0
        self.min_elevation = float(min_elevation_deg)
        #: So weit darf eine Position hoechstens fortgeschrieben werden.  Ein
        #: Flugzeug legt in einer Minute 15 km zurueck - laenger extrapoliert
        #: ist die gerechnete Frequenz wertlos und wuerde falsche Zuordnungen
        #: erzeugen.
        self.max_age = float(max_age)
        self.checked = 0
        self.matched = 0

    def doppler(self, plane: Aircraft, when: float) -> float | None:
        """Vorhergesagte Verschiebung, oder None wenn unerreichbar."""
        if abs(when - plane.timestamp) > self.max_age:
            return None
        position = plane.at(when)
        if bistatic_range(self.tx, self.rx, position) > self.max_range:
            return None
        # Beide Seiten muessen das Flugzeug sehen koennen.  Die Schwelle ist
        # leicht negativ: die Funksicht reicht durch Refraktion ueber den
        # geometrischen Horizont hinaus.
        if (elevation_deg(self.tx, position) < self.min_elevation
                or elevation_deg(self.rx, position) < self.min_elevation):
            return None
        return bistatic_doppler(self.tx, self.rx, position,
                                plane.velocity_ecef(), self.wavelength)

    def match(self, event: Event) -> Match | None:
        planes = self.source.at(event.peak_time)
        if not planes:
            return None
        self.checked += 1
        best: Match | None = None
        for plane in planes:
            start = self.doppler(plane, event.t_start)
            end = self.doppler(plane, event.t_end)
            if start is None or end is None:
                continue
            lo, hi = min(start, end), max(start, end)
            # Ueberlappt der vorhergesagte Verlauf den beobachteten Hub?
            gap = max(lo - self.tolerance - event.f_max,
                      event.f_min - self.tolerance - hi)
            if gap > 0.0:
                continue
            error = min(abs(event.peak_freq - lo), abs(event.peak_freq - hi))
            if lo <= event.peak_freq <= hi:
                error = 0.0
            if best is None or error < best.error_hz:
                best = Match(plane, lo, hi, error)
        if best is not None:
            self.matched += 1
        return best

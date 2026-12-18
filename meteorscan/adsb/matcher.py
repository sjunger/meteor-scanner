"""Compare events with known aircraft.

The heuristic aircraft filter in the detector goes by duration and Doppler
span - it is right most of the time, but only most of the time.  With ADS-B
one can instead calculate which frequency shift a known aircraft *must*
produce at this place and time.  If it matches the event, the matter is
settled.

Not only the frequency at the time of the peak is checked but the whole
range swept: an aircraft moves on during the event, and this course has to
match the observed Doppler span.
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
    #: Distance between predicted and observed Doppler.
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
        #: A position may be projected forward by this much at most.  An
        #: aircraft covers 15 km in a minute - extrapolated any longer, the
        #: calculated frequency is worthless and would produce wrong
        #: matches.
        self.max_age = float(max_age)
        self.checked = 0
        self.matched = 0

    def doppler(self, plane: Aircraft, when: float) -> float | None:
        """Predicted shift, or None if out of reach."""
        if abs(when - plane.timestamp) > self.max_age:
            return None
        position = plane.at(when)
        if bistatic_range(self.tx, self.rx, position) > self.max_range:
            return None
        # Both sides must be able to see the aircraft.  The threshold is
        # slightly negative: through refraction, radio line of sight extends
        # beyond the geometric horizon.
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
            # Does the predicted course overlap the observed span?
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

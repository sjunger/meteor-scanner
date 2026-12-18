"""Which hourly rate a meteor shower should produce at this station.

A single station cannot tell where one meteor came from.  Statistically it
can: a trail reflects the beacon only if it lies like a mirror between
transmitter and receiver, and whether enough trails do so depends on where
the radiant stands in the sky.  Every shower therefore has its own diurnal
curve at every station, and that curve can be compared with the counts.

The model, for one position of the radiant:

* A grid of points 95 km above the ground around both stations.  As many
  meteors pass through each one as the radiant stands high there.
* Along its path each meteor has one point at which the angles to the
  transmitter and the receiver mirror each other.  It counts only if that
  point lies in the height range in which meteors ionize.
* Distant points count less, because the echo gets weaker and weak meteors
  are more numerous than strong ones - the population index says how much.

Left out are the patterns of both antennas: the program does not know them.
The transmitter counts as radiating evenly in all directions.  Absolute
rates do not follow from this, only the shape over time; how strong the
shower was is what the comparison with the counts yields.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

import numpy as np

from ..i18n import tr

R_EARTH_KM = 6371.0

#: Height at which most echoes form, and its spread, in km.
HEIGHT_KM = 95.0
HEIGHT_SPREAD_KM = 5.0

#: Below this elevation, as seen from either station, nothing is counted.
MIN_ELEVATION = 5.0

#: Half the edge of the grid around the midpoint, and its spacing, in km.
GRID_HALF_KM = 1000.0
GRID_STEP_KM = 25.0

#: Steps of the sidereal day in which the curve is computed.
SIDEREAL_STEPS = 96


@dataclass(frozen=True)
class Shower:
    """One annual shower.

    Maximum, radiant, population index and ZHR are those of the IMO Meteor
    Shower Calendar 2026, table 5.  Rise and decay (decades per degree of
    solar longitude) and the drift of the radiant are from Jenniskens 1994,
    Astronomy and Astrophysics 287, 990.  Lyrids and Leonids are missing on
    purpose: that paper lists no slopes for them.
    """
    code: str
    peak: float          # solar longitude of the maximum, J2000, degrees
    ra: float
    dec: float
    drift_ra: float      # degrees per degree of solar longitude
    drift_dec: float
    population: float    # population index r
    zhr: float
    rise: float
    decay: float

    @property
    def name(self) -> str:
        return {"QUA": tr("Quadrantids"), "ETA": tr("Eta Aquariids"),
                "SDA": tr("Southern Delta Aquariids"),
                "PER": tr("Perseids"), "ORI": tr("Orionids"),
                "GEM": tr("Geminids"), "URS": tr("Ursids")}[self.code]

    def activity(self, longitude):
        """Share of the maximum at a solar longitude, 0 to 1."""
        d = (np.asarray(longitude, dtype=float) - self.peak + 180.0) % 360.0 - 180.0
        return 10.0 ** (-np.where(d < 0, self.rise, self.decay) * np.abs(d))


SHOWERS = (
    Shower("QUA", 283.15, 230.0, 49.0, 0.6, -0.3, 2.1, 80.0, 1.8, 1.8),
    Shower("ETA", 45.5, 338.0, -1.0, 0.9, 0.3, 2.4, 50.0, 0.080, 0.080),
    Shower("SDA", 128.0, 340.0, -16.0, 0.8, 0.2, 2.5, 25.0, 0.091, 0.091),
    Shower("PER", 140.0, 48.0, 58.0, 1.3, 0.1, 2.2, 100.0, 0.20, 0.20),
    Shower("ORI", 208.0, 95.0, 16.0, 0.7, 0.1, 2.5, 20.0, 0.12, 0.12),
    Shower("GEM", 262.2, 112.0, 33.0, 1.0, 0.1, 2.6, 150.0, 0.39, 0.72),
    Shower("URS", 270.7, 217.0, 76.0, -0.2, -0.3, 2.8, 10.0, 0.61, 0.61),
)


def _days_j2000(t: np.ndarray) -> np.ndarray:
    return np.asarray(t, dtype=float) / 86400.0 + 2440587.5 - 2451545.0


def solar_longitude(t) -> np.ndarray:
    """Ecliptic longitude of the sun, equinox J2000, for Unix times.

    Low-precision formula of the Astronomical Almanac, good to 0.01
    degrees - a quarter of an hour.  It yields the equinox of date; the
    showers are listed for J2000, hence the precession at the end.
    """
    n = _days_j2000(t)
    g = np.radians(357.528 + 0.9856003 * n)
    return (280.460 + 0.9856474 * n + 1.915 * np.sin(g)
            + 0.020 * np.sin(2.0 * g) - 3.82e-5 * n) % 360.0


def sidereal_angle(t) -> np.ndarray:
    """Greenwich sidereal time in degrees for Unix times."""
    return (280.46061837 + 360.98564736629 * _days_j2000(t)) % 360.0


def _unit(lat: float, lon: float) -> np.ndarray:
    a, b = math.radians(lat), math.radians(lon)
    return np.array([math.cos(a) * math.cos(b), math.cos(a) * math.sin(b),
                     math.sin(a)])


@lru_cache(maxsize=4)
def _grid(tx: tuple[float, float], rx: tuple[float, float]):
    """Grid points: local vertical, directions and distances to both sites."""
    mid = _unit(*tx) + _unit(*rx)
    mid /= np.linalg.norm(mid)
    pole = np.array([0.0, 0.0, 1.0]) if abs(mid[2]) < 0.99 \
        else np.array([1.0, 0.0, 0.0])
    east = np.cross(pole, mid)
    east /= np.linalg.norm(east)
    north = np.cross(mid, east)
    s = np.arange(-GRID_HALF_KM, GRID_HALF_KM + 1.0, GRID_STEP_KM) / R_EARTH_KM
    a, b = (v.ravel()[:, None] for v in np.meshgrid(s, s))
    up = mid + a * east + b * north
    up /= np.linalg.norm(up, axis=1)[:, None]
    points = up * (R_EARTH_KM + HEIGHT_KM)

    seen = np.ones(len(points), dtype=bool)
    to_site, distance = [], []
    for site in (tx, rx):
        vertical = _unit(*site)
        v = vertical * R_EARTH_KM - points
        d = np.linalg.norm(v, axis=1)
        seen &= -(v @ vertical) / d > math.sin(math.radians(MIN_ELEVATION))
        to_site.append(v / d[:, None])
        distance.append(d)
    return (up[seen], [u[seen] for u in to_site], [d[seen] for d in distance])


@lru_cache(maxsize=64)
def diurnal_curve(ra: float, dec: float, population: float,
                  tx: tuple[float, float], rx: tuple[float, float]) -> tuple:
    """Expected rate over the sidereal day, scaled to a maximum of 1.

    ``SIDEREAL_STEPS`` values, starting at Greenwich sidereal time 0.  All
    zeros if the radiant never yields an echo at this station.
    """
    up, (u1, u2), (d1, d2) = _grid(tx, rx)
    # Radar equation for trails: the power falls with d1*d2*(d1+d2), the
    # line density needed for an echo rises with its square root, and the
    # number of meteors above a line density q goes as q^-(s-1).
    mass_index = 1.0 + 2.5 * math.log10(population)
    weight = (d1 * d2 * (d1 + d2)) ** (-(mass_index - 1.0) / 2.0)
    weight /= weight.max()
    out = np.zeros(SIDEREAL_STEPS)
    for i in range(SIDEREAL_STEPS):
        radiant = _unit(dec, ra - i * 360.0 / SIDEREAL_STEPS)
        sin_el = up @ radiant
        c1, c2 = u1 @ radiant, u2 @ radiant
        # First order in the path: where along the trail the sum of both
        # cosines vanishes, and how far above or below the grid that is.
        along = (c1 + c2) / ((1.0 - c1 ** 2) / d1 + (1.0 - c2 ** 2) / d2)
        offset = along * sin_el / HEIGHT_SPREAD_KM
        out[i] = np.sum(weight * np.where(sin_el > 0.03, sin_el, 0.0)
                        * np.exp(-0.5 * offset ** 2))
    top = out.max()
    return tuple(out / top if top > 0 else out)


def expected(shower: Shower, t, tx: tuple[float, float],
             rx: tuple[float, float]) -> np.ndarray:
    """Relative rate at Unix times ``t``: diurnal curve times activity.

    1 would be the best time of day in the hour of the maximum.
    """
    t = np.asarray(t, dtype=float)
    longitude = solar_longitude(t)
    shift = (longitude - shower.peak + 180.0) % 360.0 - 180.0
    # One curve per whole degree - finer is lost in the counts.
    steps = np.round(shift).astype(int)
    theta = sidereal_angle(t)
    grid = np.arange(SIDEREAL_STEPS + 1) * 360.0 / SIDEREAL_STEPS
    out = np.zeros(len(t))
    activity = shower.activity(longitude)
    for k in np.unique(steps[activity > 0.01]):
        curve = diurnal_curve((shower.ra + shower.drift_ra * int(k)) % 360.0,
                              shower.dec + shower.drift_dec * int(k),
                              shower.population, tx, rx)
        pick = steps == k
        out[pick] = np.interp(theta[pick], grid, curve + curve[:1])
    return out * activity


def strongest(t) -> Shower | None:
    """The shower to look for at these times, or ``None``.

    Weighted by ZHR and activity.  It has to reach half its maximum at
    least once - with only the tail of a shower there is nothing to fit.
    """
    longitude = solar_longitude(t)
    best, score = None, 0.0
    for shower in SHOWERS:
        activity = shower.activity(longitude)
        if len(activity) and activity.max() >= 0.5:
            s = shower.zhr * float(activity.max())
            if s > score:
                best, score = shower, s
    return best


@dataclass
class Fit:
    """Counts split into background and shower."""
    shower: Shower
    background: np.ndarray      # meteors per full hour
    stream: np.ndarray          # meteors per full hour
    share: float                # meteors assigned to the shower
    share_error: float          # one standard deviation
    total: int
    #: Gain in log-likelihood over the background alone.
    gain: float
    #: Scatter of the counts around the model; 1 is pure chance.
    scatter: float

    @property
    def clear(self) -> bool:
        """Whether the counts call for the shower at all.

        The gain is divided by the scatter: if the model fits badly, part
        of any gain is only that the curve has one more degree of freedom.
        """
        return self.gain / max(1.0, self.scatter) > 6.0


def _poisson(x: np.ndarray, y: np.ndarray):
    """Maximum likelihood for counts ``y`` as a non-negative mix of ``x``.

    Multiplicative updates: they cannot leave the non-negative range and
    need no optimizer.
    """
    p = np.full(x.shape[1], max(y.mean(), 1e-9) / x.shape[1])
    norm = x.sum(axis=0)
    for _ in range(3000):
        step = p * (x.T @ (y / np.maximum(x @ p, 1e-12))) / norm
        done = np.abs(step - p).max() < 1e-7 * step.max()
        p = step
        if done:
            break
    mu = np.maximum(x @ p, 1e-12)
    return p, mu, float((y * np.log(mu) - mu).sum())


def fit(shower: Shower, t, counts, coverage, used, tx: tuple[float, float],
        rx: tuple[float, float]) -> Fit | None:
    """Split hourly ``counts`` into background and ``shower``.

    Only three strengths are fitted: a constant, the diurnal variation of
    sporadic meteors with its maximum at 6 o'clock local time, and the
    shower.  When the shower peaks and how its day runs is fixed beforehand
    - otherwise every bump in the counts would turn into a shower.
    """
    t = np.asarray(t, dtype=float)
    used = np.asarray(used, dtype=bool)
    local = (t / 3600.0 + rx[1] / 15.0) % 24.0
    base = np.stack([np.ones(len(t)),
                     0.5 + 0.5 * np.cos(2.0 * np.pi * (local - 6.0) / 24.0)],
                    axis=1)
    stream = expected(shower, t, tx, rx)
    y = np.asarray(counts, dtype=float)[used]
    cov = np.asarray(coverage, dtype=float)[used, None]
    if y.sum() <= 0 or not stream[used].any():
        return None
    x = np.column_stack([base, stream])
    xu = x[used] * cov
    p, mu, like = _poisson(xu, y)
    _, _, like0 = _poisson(xu[:, :2], y)
    scatter = float(((y - mu) ** 2 / mu).sum() / max(1, len(y) - 3))
    share = float(p[2] * xu[:, 2].sum())
    info = (xu / mu[:, None]).T @ xu
    var = float(np.linalg.pinv(info)[2, 2]) * max(1.0, scatter)
    return Fit(shower, base @ p[:2], stream * p[2], share,
               math.sqrt(max(0.0, var)) * float(xu[:, 2].sum()),
               int(y.sum()), like - like0, scatter)


def hours(start: datetime, n: int) -> np.ndarray:
    """Unix times of the middle of ``n`` full hours from ``start`` on."""
    return start.timestamp() + 3600.0 * (np.arange(n) + 0.5)

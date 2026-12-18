"""Bistatischer Doppler: Sender in Frankreich, Ziel in der Luft, Empfaenger hier.

Der Sender steht fest, der Empfaenger auch - nur das Flugzeug bewegt sich.
Die Laufstrecke ist die Summe beider Teilstrecken, und ihre zeitliche
Aenderung ergibt die Frequenzverschiebung:

    f_d = -(1/lambda) * d/dt (|P - Tx| + |P - Rx|)
        = -(1/lambda) * (v . u_Tx + v . u_Rx)

Daraus folgt unmittelbar die bekannte Eigenheit bistatischer Anordnungen:
Bewegt sich ein Ziel entlang der Verbindungslinie Sender-Empfaenger, heben
sich beide Anteile auf und der Doppler ist null - unabhaengig davon, wie
schnell es fliegt.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..i18n import language, tr

# WGS84
_A = 6_378_137.0
_F = 1.0 / 298.257223563
_E2 = _F * (2.0 - _F)

C = 299_792_458.0
KNOT = 0.514444          # kn -> m/s
FPM = 0.00508            # ft/min -> m/s
FOOT = 0.3048


@dataclass(frozen=True)
class Site:
    """Ortsfester Punkt: Sender oder Empfaenger."""
    lat: float
    lon: float
    alt: float = 0.0

    @property
    def ecef(self) -> np.ndarray:
        return geodetic_to_ecef(self.lat, self.lon, self.alt)


#: Mittlerer Erdradius fuer die Kurs- und Entfernungsrechnung.
R_EARTH = 6_371_008.8

_COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
            "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


@dataclass(frozen=True)
class Heading:
    """Wohin die Antenne zeigen muss."""
    azimuth: float
    distance_km: float
    #: Hoehenwinkel zum Streupunkt auf halber Strecke.
    elevation: float
    height_km: float

    @property
    def compass(self) -> str:
        point = _COMPASS[int((self.azimuth % 360.0) / 22.5 + 0.5) % 16]
        # German writes east as O (Ost); nothing else differs.
        return point.replace("E", "O") if language() == "de" else point

    def text(self, name: str = "GRAVES") -> str:
        return (tr("{name} {azimuth:.1f} deg ({compass}), "
                   "{distance_km:.0f} km, scattering point {elevation:.0f} "
                   "deg high", name=name, azimuth=self.azimuth,
                   compass=self.compass, distance_km=self.distance_km,
                   elevation=self.elevation))


def bearing_deg(frm: "Site", to: "Site") -> float:
    """Rechtweisender Kurs von ``frm`` nach ``to``, 0 = Nord, im Uhrzeigersinn."""
    lat1, lat2 = math.radians(frm.lat), math.radians(to.lat)
    dlon = math.radians(to.lon - frm.lon)
    y = math.sin(dlon) * math.cos(lat2)
    x = (math.cos(lat1) * math.sin(lat2)
         - math.sin(lat1) * math.cos(lat2) * math.cos(dlon))
    return math.degrees(math.atan2(y, x)) % 360.0


def great_circle_m(frm: "Site", to: "Site") -> float:
    lat1, lat2 = math.radians(frm.lat), math.radians(to.lat)
    dlat = lat2 - lat1
    dlon = math.radians(to.lon - frm.lon)
    a = (math.sin(dlat / 2.0) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2.0) ** 2)
    return 2.0 * R_EARTH * math.asin(min(1.0, math.sqrt(a)))


def scatter_elevation_deg(distance_m: float, height_m: float) -> float:
    """Hoehenwinkel zu einem Punkt auf halber Strecke in ``height_m`` Hoehe.

    Meteorspuren reflektieren in rund 100 km Hoehe, und der nutzbare
    Streupunkt liegt etwa auf der Mitte zwischen Sender und Empfaenger.  Die
    Erdkruemmung darf dabei nicht fehlen: ueber 220 km Bodenstrecke senkt sie
    den Punkt um mehrere Grad.
    """
    theta = (distance_m / 2.0) / R_EARTH        # Zentriwinkel zur Mitte
    r = R_EARTH + height_m
    return math.degrees(math.atan2(r * math.cos(theta) - R_EARTH,
                                   r * math.sin(theta)))


def heading(rx: "Site", tx: "Site", height_km: float = 100.0) -> Heading:
    distance = great_circle_m(rx, tx)
    return Heading(azimuth=bearing_deg(rx, tx),
                   distance_km=distance / 1000.0,
                   elevation=scatter_elevation_deg(distance, height_km * 1000.0),
                   height_km=height_km)


def geodetic_to_ecef(lat: float, lon: float, alt: float) -> np.ndarray:
    phi, lam = math.radians(lat), math.radians(lon)
    sin_phi, cos_phi = math.sin(phi), math.cos(phi)
    n = _A / math.sqrt(1.0 - _E2 * sin_phi * sin_phi)
    return np.array([
        (n + alt) * cos_phi * math.cos(lam),
        (n + alt) * cos_phi * math.sin(lam),
        (n * (1.0 - _E2) + alt) * sin_phi,
    ])


def enu_to_ecef(lat: float, lon: float, east: float, north: float,
                up: float) -> np.ndarray:
    """Lokalen Geschwindigkeitsvektor ins erdfeste System drehen."""
    phi, lam = math.radians(lat), math.radians(lon)
    sin_phi, cos_phi = math.sin(phi), math.cos(phi)
    sin_lam, cos_lam = math.sin(lam), math.cos(lam)
    return np.array([
        -sin_lam * east - sin_phi * cos_lam * north + cos_phi * cos_lam * up,
        cos_lam * east - sin_phi * sin_lam * north + cos_phi * sin_lam * up,
        cos_phi * north + sin_phi * up,
    ])


def elevation_deg(site: Site, target_ecef: np.ndarray) -> float:
    """Hoehenwinkel des Ziels ueber dem Horizont des Standorts."""
    delta = target_ecef - site.ecef
    phi, lam = math.radians(site.lat), math.radians(site.lon)
    sin_phi, cos_phi = math.sin(phi), math.cos(phi)
    sin_lam, cos_lam = math.sin(lam), math.cos(lam)
    up = np.array([cos_phi * cos_lam, cos_phi * sin_lam, sin_phi])
    distance = float(np.linalg.norm(delta))
    if distance == 0.0:
        return 90.0
    return math.degrees(math.asin(float(np.dot(delta, up)) / distance))


def bistatic_doppler(tx: Site, rx: Site, target_ecef: np.ndarray,
                     velocity_ecef: np.ndarray, wavelength: float) -> float:
    """Frequenzverschiebung in Hz, positiv bei kuerzer werdender Strecke."""
    to_target = target_ecef - tx.ecef
    to_receiver = target_ecef - rx.ecef
    n1 = np.linalg.norm(to_target)
    n2 = np.linalg.norm(to_receiver)
    if n1 == 0.0 or n2 == 0.0:
        return 0.0
    rate = float(np.dot(velocity_ecef, to_target / n1)
                 + np.dot(velocity_ecef, to_receiver / n2))
    return -rate / wavelength


def bistatic_range(tx: Site, rx: Site, target_ecef: np.ndarray) -> float:
    return float(np.linalg.norm(target_ecef - tx.ecef)
                 + np.linalg.norm(target_ecef - rx.ecef))


def wavelength(freq_hz: float) -> float:
    return C / freq_hz

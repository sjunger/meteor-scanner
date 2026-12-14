"""Flugzeugpositionen von dump1090/readsb.

Gelesen wird ``aircraft.json`` - entweder ueber HTTP von einem laufenden
dump1090 oder aus einer Datei.  Die Datei-Variante ist nicht nur zum Testen
da: eine mitgeschnittene Aufzeichnung laesst sich damit spaeter erneut gegen
die Ereignisse halten.

Es wird nur die Standardbibliothek benutzt - kein zusaetzliches Paket noetig.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .geometry import FOOT, FPM, KNOT, enu_to_ecef, geodetic_to_ecef


@dataclass
class Aircraft:
    icao: str
    callsign: str
    lat: float
    lon: float
    alt: float             # m ueber MSL
    speed: float           # m/s ueber Grund
    track: float           # Grad
    climb: float           # m/s
    timestamp: float

    @property
    def label(self) -> str:
        return f"{self.callsign or self.icao}".strip()

    def ecef(self) -> np.ndarray:
        return geodetic_to_ecef(self.lat, self.lon, self.alt)

    def velocity_ecef(self) -> np.ndarray:
        angle = np.radians(self.track)
        return enu_to_ecef(self.lat, self.lon,
                           self.speed * float(np.sin(angle)),
                           self.speed * float(np.cos(angle)),
                           self.climb)

    def at(self, when: float) -> np.ndarray:
        """Position zum Zeitpunkt ``when``, geradlinig fortgeschrieben."""
        return self.ecef() + self.velocity_ecef() * (when - self.timestamp)


def _number(entry: dict, *names) -> float | None:
    for name in names:
        value = entry.get(name)
        if isinstance(value, (int, float)):
            return float(value)
    return None


def parse(payload: dict, fallback_time: float | None = None) -> list[Aircraft]:
    """``aircraft.json`` auswerten - dump1090-fa, readsb und tar1090."""
    now = payload.get("now")
    if not isinstance(now, (int, float)):
        now = fallback_time if fallback_time is not None else time.time()
    out: list[Aircraft] = []
    for entry in payload.get("aircraft", []):
        lat = _number(entry, "lat", "latitude")
        lon = _number(entry, "lon", "longitude")
        if lat is None or lon is None:
            continue                      # ohne Position nutzlos
        alt = _number(entry, "alt_geom", "alt_baro", "altitude")
        speed = _number(entry, "gs", "speed", "tas")
        track = _number(entry, "track", "true_heading", "heading")
        climb = _number(entry, "geom_rate", "baro_rate", "vert_rate")
        seen = _number(entry, "seen_pos", "seen") or 0.0
        out.append(Aircraft(
            icao=str(entry.get("hex", "")).strip(),
            callsign=str(entry.get("flight", "")).strip(),
            lat=lat, lon=lon,
            alt=(alt or 0.0) * FOOT,
            speed=(speed or 0.0) * KNOT,
            track=track if track is not None else 0.0,
            climb=(climb or 0.0) * FPM,
            timestamp=float(now) - seen))
    return out


class AdsbSource:
    """Fragt die Positionen im Hintergrund ab und haelt sie vor."""

    def __init__(self, source: str, interval: float = 1.0,
                 history: float = 300.0, timeout: float = 2.0) -> None:
        self.source = source
        self.interval = float(interval)
        self.timeout = float(timeout)
        self.snapshots: deque[tuple[float, list[Aircraft]]] = deque(
            maxlen=max(8, int(history / max(interval, 0.1))))
        self.updates = 0
        self.errors = 0
        self.last_error = ""
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- Lebenszyklus -----------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="adsb",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.poll()
            self._stop.wait(self.interval)

    # -- Abfrage ----------------------------------------------------------
    def fetch(self) -> dict:
        if self.source.startswith(("http://", "https://")):
            with urllib.request.urlopen(self.source, timeout=self.timeout) as fh:
                return json.loads(fh.read().decode("utf-8", "replace"))
        return json.loads(Path(self.source).read_text())

    def poll(self) -> int:
        """Einmal abfragen; gibt die Zahl der Flugzeuge zurueck."""
        try:
            payload = self.fetch()
        except (OSError, urllib.error.URLError, ValueError) as exc:
            with self._lock:
                self.errors += 1
                self.last_error = repr(exc)
            return 0
        planes = parse(payload)
        with self._lock:
            self.snapshots.append((time.time(), planes))
            self.updates += 1
            self.last_error = ""
        return len(planes)

    def at(self, when: float, max_age: float = 30.0) -> list[Aircraft]:
        """Flugzeuge zum gesuchten Zeitpunkt - die zeitlich naechste Abfrage."""
        with self._lock:
            if not self.snapshots:
                return []
            stamp, planes = min(self.snapshots,
                                key=lambda item: abs(item[0] - when))
        if abs(stamp - when) > max_age:
            return []
        return planes

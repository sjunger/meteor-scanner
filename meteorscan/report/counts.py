"""Stundenraten aus der Ereignisdatenbank."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np

#: Was als Meteor zaehlt.  Stoerungen und Flugzeuge bleiben draussen.
METEOR_KINDS = ("underdense", "overdense", "head_echo")


@dataclass
class HourlyCounts:
    """Zaehlungen als Tage x 24 Stunden."""
    days: list[date]
    matrix: np.ndarray           # shape (len(days), 24), int
    kinds: tuple[str, ...]
    #: Anteil je (Tag, Stunde), der aufgezeichnet wurde - 0 bis 1.  Ohne
    #: diese Angabe sieht eine Stunde ohne Empfaenger aus wie eine Stunde
    #: ohne Meteore.
    coverage: np.ndarray = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.coverage is None:
            # Ohne Archiv bleibt nur die Annahme: an Tagen mit Ereignissen
            # wurde beobachtet.  Grob, aber besser als alles als null zu zeigen.
            self.coverage = np.ones((len(self.days), 24), dtype=float)

    @property
    def observed(self) -> np.ndarray:
        return self.coverage > 0.05

    def with_coverage(self, table: dict) -> "HourlyCounts":
        """Abdeckung aus dem Archiv uebernehmen."""
        coverage = np.zeros((len(self.days), 24), dtype=float)
        for i, day in enumerate(self.days):
            for hour in range(24):
                coverage[i, hour] = table.get((day, hour), 0.0)
        return HourlyCounts(self.days, self.matrix, self.kinds, coverage)

    @property
    def total(self) -> int:
        return int(self.matrix.sum())

    def month_slice(self, year: int, month: int) -> "HourlyCounts":
        """Nur die Tage eines Monats, luecklos von 1 bis Monatsende."""
        first = date(year, month, 1)
        last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1))
        days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        matrix = np.zeros((len(days), 24), dtype=int)
        coverage = np.zeros((len(days), 24), dtype=float)
        index = {d: i for i, d in enumerate(self.days)}
        for i, day in enumerate(days):
            if day in index:
                matrix[i] = self.matrix[index[day]]
                coverage[i] = self.coverage[index[day]]
        return HourlyCounts(days, matrix, self.kinds, coverage)

    def months(self) -> list[tuple[int, int]]:
        return sorted({(d.year, d.month) for d in self.days})


def load(db_path: str | Path,
         kinds: tuple[str, ...] = METEOR_KINDS) -> HourlyCounts:
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(path)
    db = sqlite3.connect(path)
    placeholders = ",".join("?" * len(kinds))
    rows = db.execute(
        f"SELECT substr(utc, 1, 10) AS d, CAST(substr(utc, 12, 2) AS INTEGER) AS h,"
        f" COUNT(*) FROM events WHERE kind IN ({placeholders})"
        f" GROUP BY d, h ORDER BY d, h", kinds).fetchall()
    db.close()

    days = sorted({date.fromisoformat(d) for d, _, _ in rows})
    index = {d: i for i, d in enumerate(days)}
    matrix = np.zeros((len(days), 24), dtype=int)
    for day, hour, n in rows:
        matrix[index[date.fromisoformat(day)], hour] = n
    return HourlyCounts(days, matrix, kinds)

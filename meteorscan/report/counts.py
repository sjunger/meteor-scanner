"""Hourly rates from the event database."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np

#: What counts as a meteor.  Interference and aircraft stay out.
METEOR_KINDS = ("underdense", "overdense", "head_echo")

#: Below this share of an hour there is no hourly rate.  Extrapolating it
#: from a few minutes produces outliers.
MIN_COVERAGE = 0.2


@dataclass
class HourlyCounts:
    """Counts as days x 24 hours."""
    days: list[date]
    matrix: np.ndarray           # shape (len(days), 24), int
    kinds: tuple[str, ...]
    #: Share of each (day, hour) that was recorded - 0 to 1.  Without this,
    #: an hour without a receiver looks like an hour without meteors.
    coverage: np.ndarray = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.coverage is None:
            # Without an archive only the assumption remains: on days with
            # events there was observation.  Rough, but better than showing
            # everything as zero.
            self.coverage = np.ones((len(self.days), 24), dtype=float)

    @property
    def observed(self) -> np.ndarray:
        return self.coverage > 0.05

    @property
    def rates(self) -> np.ndarray:
        """Meteors per hour of observation; NaN where too little was seen."""
        out = np.full(self.matrix.shape, np.nan)
        enough = self.coverage >= MIN_COVERAGE
        out[enough] = self.matrix[enough] / self.coverage[enough]
        return out

    def with_coverage(self, table: dict) -> "HourlyCounts":
        """Take over the coverage from the archive.

        Days that were recorded but brought no meteor are added with zeros:
        they were observed and must not look like days without a receiver.
        """
        days = sorted(set(self.days) | {day for day, _ in table})
        index = {d: i for i, d in enumerate(days)}
        matrix = np.zeros((len(days), 24), dtype=int)
        coverage = np.zeros((len(days), 24), dtype=float)
        for day, row in zip(self.days, self.matrix):
            matrix[index[day]] = row
        for (day, hour), share in table.items():
            coverage[index[day], hour] = share
        return HourlyCounts(days, matrix, self.kinds, coverage)

    @property
    def total(self) -> int:
        return int(self.matrix.sum())

    def month_slice(self, year: int, month: int) -> "HourlyCounts":
        """Only the days of one month, without gaps from 1 to the end."""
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

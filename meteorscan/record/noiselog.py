"""Long-term record of the noise floor.

The detector works relatively: it reports how far an event rises above the
noise.  That makes it insensitive to a drifting noise floor - and blind to
it.  If the noise floor rises by 6 dB over weeks, exactly the weakest half
of the meteors falls below the threshold without anything in operation
pointing to it.  The count drops, and one takes it for the sky.

That is why the noise floor is recorded here: one row per minute in the same
database that holds the events.  Measured, a section takes 129 bytes, a year
of continuous operation thus 66 MB - next to 300 GB of spectrogram archive
that is nothing, and unlike the archive it is never deleted.

**What is measured.**  For each row, the median over all frequency bins.  A
meteor occupies one to three of more than eight hundred bins; the median is
untouched by it.  A broadband impulse, on the other hand, raises the whole
band - and thus can be recognized as such instead of distorting the noise
floor.

**Why a trimmed mean and not a median over the minute.**  The archive stores
in steps of 0.5 dB, and on a quiet night the band median of a row takes on
just ten different values.  A median of those would itself sit on the coarse
grid and show steps instead of drift.  The mean over seven hundred rows,
however, resolves 0.02 dB - the noise spreads the values over the steps and
acts like a dither.  It is trimmed (only the middle eighty percent) so that
single impulse rows do not interfere after all.

**What the value is not.**  A level in dBm.  Without calibration against a
known source the figure is in dBFS and comparable only with itself - that
is, exactly as long as gain, FFT length and antenna stay the same.  That is
why the gain is recorded as well; if it changes, the report shows a break
instead of a drift.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..config import NoiseConfig

SCHEMA = """
CREATE TABLE IF NOT EXISTS noise (
    utc      TEXT    PRIMARY KEY,
    t        REAL    NOT NULL,
    rows     INTEGER NOT NULL,
    floor_db REAL    NOT NULL,
    quiet_db REAL    NOT NULL,
    loud_db  REAL    NOT NULL,
    impulses REAL    NOT NULL,
    line_db  REAL    NOT NULL,
    line_hz  REAL    NOT NULL,
    bins     INTEGER NOT NULL,
    gain     REAL
);
"""

#: Columns that did not exist in earlier versions.  A database from an older
#: version should keep working and not have to be created anew - the series
#: is precisely what cannot be repeated.
MIGRATIONS = {"bins": "INTEGER NOT NULL DEFAULT 0"}


@dataclass
class NoiseSample:
    """A section of time, summarized."""
    t: float
    rows: int
    #: Trimmed mean of the band medians - the actual noise floor.
    floor_db: float
    #: 10th and 90th percentile of the same values.  Their distance is a
    #: measure of the restlessness: with a quiet antenna they were 0.05 dB
    #: apart, with a disturbed one 0.9 dB.
    quiet_db: float
    loud_db: float
    #: Broadband impulses per minute.
    impulses: float
    #: Largest excess of a single bin over the noise floor, in dB - an
    #: interference line or a continuous carrier in the band.
    line_db: float
    #: Where this excess is, in Hz relative to the wanted signal.
    line_hz: float
    #: Number of frequency bins.  It is part of the series because otherwise
    #: there is no telling how often a single bin may hold the largest
    #: excess purely by chance - and without that expectation any statement
    #: about interference lines is a guess.
    bins: int = 0

    @property
    def spread_db(self) -> float:
        return self.loud_db - self.quiet_db

    @property
    def utc(self) -> str:
        return datetime.fromtimestamp(self.t, tz=timezone.utc).isoformat()

    def as_row(self, gain: float | None) -> tuple:
        return (self.utc, self.t, self.rows, self.floor_db, self.quiet_db,
                self.loud_db, self.impulses, self.line_db, self.line_hz,
                self.bins, gain)


def summarise(duration: float, band: np.ndarray, profile: np.ndarray,
              freqs: np.ndarray, bucket: float,
              impulse_db: float = 2.0) -> NoiseSample:
    """Turn band medians and bin profile into one data point.

    Separate from the class, so that the same calculation applies to live
    operation and to reading the archive afterwards - otherwise the two
    sources could not be kept in the same series.
    """
    lo, hi = np.percentile(band, [10.0, 90.0])
    middle = band[(band >= lo) & (band <= hi)]
    floor = float(middle.mean()) if len(middle) else float(band.mean())
    # Impulses against exactly this trimmed mean, not against the median:
    # within one minute the noise floor drifts by hundredths, so the
    # threshold is steady enough.
    impulses = float(np.count_nonzero(band > floor + impulse_db))
    if len(profile):
        prof = np.quantile(np.asarray(profile), 0.25, axis=0)
        over = prof - np.median(prof)
        k = int(np.argmax(over))
        line_db, line_hz = float(over[k]), float(freqs[k])
    else:
        line_db, line_hz = 0.0, 0.0
    return NoiseSample(t=float(bucket), rows=int(len(band)), floor_db=floor,
                       quiet_db=float(lo), loud_db=float(hi),
                       impulses=impulses * 60.0 / max(duration, 1e-9),
                       line_db=line_db, line_hz=line_hz, bins=len(freqs))


class NoiseLog:
    """Collects rows and writes one data point per interval."""

    def __init__(self, db_path: str | Path, freqs: np.ndarray,
                 row_rate: float, cfg: NoiseConfig | None = None,
                 gain: float | None = None) -> None:
        self.cfg = cfg or NoiseConfig()
        self.path = Path(db_path)
        self.freqs = np.asarray(freqs, dtype=np.float64)
        self.row_rate = float(row_rate)
        self.gain = gain
        self.written = 0
        #: Every n-th row goes into the bin profile - one per second is
        #: enough to find an interference line, and it keeps the memory
        #: small.
        self._every = max(1, int(round(self.row_rate)))
        self._bucket: float | None = None
        self._band: list[float] = []
        self._profile: list[np.ndarray] = []
        self._seen = 0
        self._db: sqlite3.Connection | None = None
        self.last: NoiseSample | None = None

    # -- Intake ------------------------------------------------------------
    def push(self, frame) -> NoiseSample | None:
        """Take in a waterfall row; returns the finished point."""
        return self.feed(frame.timestamp, frame.power_db)

    def feed(self, timestamp: float, power_db: np.ndarray) -> NoiseSample | None:
        bucket = np.floor(timestamp / self.cfg.interval) * self.cfg.interval
        done = None
        if self._bucket is None:
            self._bucket = float(bucket)
        elif bucket != self._bucket:
            done = self.flush()
            self._bucket = float(bucket)
        self._band.append(float(np.median(power_db)))
        if self._seen % self._every == 0:
            self._profile.append(np.asarray(power_db, dtype=np.float32))
        self._seen += 1
        return done

    def flush(self) -> NoiseSample | None:
        """Close the section in progress and write it out."""
        if self._bucket is None or not self._band:
            return None
        band = np.asarray(self._band, dtype=np.float64)
        sample = summarise(len(band) / self.row_rate, band,
                           np.asarray(self._profile) if self._profile
                           else np.empty((0, len(self.freqs)), dtype=np.float32),
                           self.freqs, self._bucket, self.cfg.impulse_db)
        self._band.clear()
        self._profile.clear()
        self._seen = 0
        # Incomplete sections - start, end, dropouts - would put an
        # uncertain value from few rows into the series.  The number of rows
        # is in the table, but not writing it at all is more honest than a
        # number that does not show how shaky it is.
        if sample.rows < self.cfg.min_rows * self.row_rate:
            return None
        self._store(sample)
        self.last = sample
        return sample

    def close(self) -> None:
        self.flush()
        if self._db is not None:
            self._db.close()
            self._db = None

    # -- Database ----------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # The recorder writes to the same file; both do so rarely, but
            # the timeout prevents a "database is locked" when a minute
            # falls exactly on an event.
            self._db = sqlite3.connect(self.path, timeout=10.0,
                                       check_same_thread=False)
            self._db.executescript(SCHEMA)
            have = {row[1] for row in
                    self._db.execute("PRAGMA table_info(noise)")}
            for column, spec in MIGRATIONS.items():
                if column not in have:
                    self._db.execute(
                        f"ALTER TABLE noise ADD COLUMN {column} {spec}")
            self._db.commit()
        return self._db

    def _store(self, sample: NoiseSample) -> None:
        db = self._connect()
        # Replace instead of insert: the time grid is fixed, so a later run
        # over the same archive hits exactly the same rows and overwrites
        # them instead of doubling the series.
        db.execute("INSERT OR REPLACE INTO noise (utc, t, rows, floor_db,"
                   " quiet_db, loud_db, impulses, line_db, line_hz, bins,"
                   " gain) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   sample.as_row(self.gain))
        db.commit()
        self.written += 1

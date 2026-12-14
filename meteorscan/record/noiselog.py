"""Langzeitaufzeichnung des Noise Floor.

Der Detektor arbeitet relativ: er meldet, wie weit ein Ereignis ueber dem
Rauschen liegt.  Damit ist er gegen einen driftenden Noise Floor
unempfindlich - und blind dafuer.  Steigt der Noise Floor ueber Wochen um
6 dB, faellt genau die Haelfte der schwaechsten Meteore unter die Schwelle,
ohne dass irgendetwas im Betrieb darauf hinweist.  Die Zaehlrate sinkt, und
man haelt es fuer den Himmel.

Hier wird der Noise Floor deshalb mitgeschrieben: eine Zeile je Minute in
dieselbe Datenbank, in der auch die Ereignisse stehen.  Gemessen kostet ein
Abschnitt 129 Byte, ein Jahr Dauerbetrieb also 66 MB - gegenueber 300 GB
Spektrogramm-Archiv ist das nichts, und anders als das Archiv wird es nie
geloescht.

**Was gemessen wird.**  Je Zeile der Median ueber alle Frequenzbins.  Ein
Meteor belegt ein bis drei von ueber achthundert Bins; der Median bleibt von
ihm unberuehrt.  Ein Breitbandimpuls hebt dagegen das ganze Band - und wird
so als solcher erkennbar, statt den Noise Floor zu verfaelschen.

**Warum ein getrimmtes Mittel und kein Median ueber die Minute.**  Das Archiv
speichert in Schritten von 0.5 dB, und der Bandmedian einer Zeile nimmt an
einer ruhigen Nacht ganze zehn verschiedene Werte an.  Ein Median darueber
laege also selbst auf dem groben Raster und zeigte Treppen statt Drift.  Das
Mittel ueber siebenhundert Zeilen loest dagegen 0.02 dB auf - das Rauschen
verteilt die Werte ueber die Stufen und wirkt wie ein Dither.  Getrimmt wird
es (nur das mittlere Achtzigstel), damit einzelne Impulszeilen nicht doch
noch hineinregieren.

**Was der Wert nicht ist.**  Ein Pegel in dBm.  Ohne Kalibrierung gegen eine
bekannte Quelle ist die Angabe in dBFS und nur mit sich selbst vergleichbar -
also genau so lange, wie Verstaerkung, FFT-Laenge und Antenne gleich bleiben.
Die Verstaerkung wird darum mitgeschrieben; aendert sie sich, zeigt der
Bericht einen Bruch an statt einer Drift.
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

#: Spalten, die es in frueheren Fassungen noch nicht gab.  Eine Datenbank aus
#: einer aelteren Version soll weiterlaufen und nicht neu angelegt werden
#: muessen - die Reihe ist ja gerade das, was man nicht wiederholen kann.
MIGRATIONS = {"bins": "INTEGER NOT NULL DEFAULT 0"}


@dataclass
class NoiseSample:
    """Ein Zeitabschnitt, zusammengefasst."""
    t: float
    rows: int
    #: Getrimmtes Mittel der Bandmediane - der eigentliche Noise Floor.
    floor_db: float
    #: 10. und 90. Perzentil derselben Werte.  Ihr Abstand ist ein Mass fuer
    #: die Unruhe: an einer stillen Antenne lagen 0.05 dB dazwischen, an
    #: einer gestoerten 0.9 dB.
    quiet_db: float
    loud_db: float
    #: Breitbandimpulse je Minute.
    impulses: float
    #: Staerkste Ueberhoehung eines einzelnen Bins ueber den Noise Floor,
    #: in dB - eine Stoerlinie oder ein Dauertraeger im Band.
    line_db: float
    #: Wo diese Ueberhoehung sitzt, in Hz relativ zum Nutzsignal.
    line_hz: float
    #: Zahl der Frequenzbins.  Steht mit in der Reihe, weil sich sonst nicht
    #: sagen laesst, wie oft ein einzelner Bin rein zufaellig die staerkste
    #: Ueberhoehung stellen darf - und ohne diese Erwartung ist jede Aussage
    #: ueber Stoerlinien geraten.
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
    """Aus Bandmedianen und Binprofil einen Datenpunkt machen.

    Getrennt von der Klasse, damit dieselbe Rechnung fuer den laufenden
    Betrieb und fuer das nachtraegliche Auslesen des Archivs gilt - sonst
    liessen sich die beiden Quellen nicht in derselben Reihe fuehren.
    """
    lo, hi = np.percentile(band, [10.0, 90.0])
    middle = band[(band >= lo) & (band <= hi)]
    floor = float(middle.mean()) if len(middle) else float(band.mean())
    # Impulse gegen genau dieses getrimmte Mittel, nicht gegen den Median:
    # innerhalb einer Minute driftet der Noise Floor um Hundertstel, die
    # Schwelle steht also fest genug.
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
    """Sammelt Zeilen und schreibt je Intervall einen Datenpunkt."""

    def __init__(self, db_path: str | Path, freqs: np.ndarray,
                 row_rate: float, cfg: NoiseConfig | None = None,
                 gain: float | None = None) -> None:
        self.cfg = cfg or NoiseConfig()
        self.path = Path(db_path)
        self.freqs = np.asarray(freqs, dtype=np.float64)
        self.row_rate = float(row_rate)
        self.gain = gain
        self.written = 0
        #: Jede n-te Zeile geht ins Binprofil - eine je Sekunde genuegt, um
        #: eine Stoerlinie zu finden, und haelt den Speicher klein.
        self._every = max(1, int(round(self.row_rate)))
        self._bucket: float | None = None
        self._band: list[float] = []
        self._profile: list[np.ndarray] = []
        self._seen = 0
        self._db: sqlite3.Connection | None = None
        self.last: NoiseSample | None = None

    # -- Aufnahme ---------------------------------------------------------
    def push(self, frame) -> NoiseSample | None:
        """Eine Wasserfallzeile aufnehmen; gibt den fertigen Punkt zurueck."""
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
        """Den angefangenen Abschnitt abschliessen und wegschreiben."""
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
        # Angebrochene Abschnitte - Start, Ende, Aussetzer - wuerden mit
        # wenigen Zeilen einen unsicheren Wert in die Reihe stellen.  Die
        # Zeilenzahl steht in der Tabelle, aber gar nicht erst schreiben ist
        # ehrlicher als eine Zahl, der man nicht ansieht, dass sie wackelt.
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

    # -- Datenbank --------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Der Rekorder schreibt in dieselbe Datei; beide tun das selten,
            # aber die Wartezeit verhindert ein "database is locked", wenn
            # eine Minute genau auf ein Ereignis faellt.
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
        # Ersetzen statt einfuegen: das Zeitraster ist fest, also trifft ein
        # spaeterer Lauf ueber dasselbe Archiv genau dieselben Zeilen und
        # ueberschreibt sie, statt die Reihe zu verdoppeln.
        db.execute("INSERT OR REPLACE INTO noise (utc, t, rows, floor_db,"
                   " quiet_db, loud_db, impulses, line_db, line_hz, bins,"
                   " gain) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   sample.as_row(self.gain))
        db.commit()
        self.written += 1

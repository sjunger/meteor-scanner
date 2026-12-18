"""Ereignisse auf die Platte schreiben: PNG, WAV, IQ, JSON, SQLite."""
from __future__ import annotations

import json
import queue
from collections import deque
import sqlite3
import threading
import wave
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..config import RecordConfig
from ..detect.detector import Event
from ..dsp.spectrogram import SpectrumFrame
from ..i18n import tr
from .ringbuffer import FrameRing, IqRing

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    utc           TEXT    NOT NULL,
    t_start       REAL    NOT NULL,
    duration      REAL    NOT NULL,
    kind          TEXT    NOT NULL,
    peak_snr_db   REAL    NOT NULL,
    peak_freq     REAL    NOT NULL,
    f_min         REAL    NOT NULL,
    f_max         REAL    NOT NULL,
    doppler_slope REAL    NOT NULL,
    bandwidth_hz  REAL    NOT NULL,
    n_frames      INTEGER NOT NULL,
    path          TEXT    NOT NULL,
    beacon        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_utc ON events(utc);
CREATE INDEX IF NOT EXISTS events_kind ON events(kind);
-- Was der Recorder nicht aufzeichnet, nur als Kennzahlen: ohne diese
-- Tabelle weiss niemand, wie viel aussortiert wurde und wann.
CREATE TABLE IF NOT EXISTS verworfen (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    utc           TEXT    NOT NULL,
    t_start       REAL    NOT NULL,
    duration      REAL    NOT NULL,
    kind          TEXT    NOT NULL,
    peak_snr_db   REAL    NOT NULL,
    peak_freq     REAL    NOT NULL,
    f_min         REAL    NOT NULL,
    f_max         REAL    NOT NULL,
    doppler_slope REAL    NOT NULL,
    bandwidth_hz  REAL    NOT NULL,
    n_frames      INTEGER NOT NULL,
    grund         TEXT    NOT NULL,
    aircraft      TEXT    NOT NULL DEFAULT '',
    beacon        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS verworfen_utc ON verworfen(utc);
"""

#: Hoechstens so viele verworfene Ereignisse warten auf den Schreib-Thread.
#: Ein klemmender Stoertraeger kann Hunderte in der Minute liefern; dann
#: gehen die aeltesten verloren statt des Speichers.
REJECTED_BACKLOG = 5000

#: Spalten, die es in frueheren Fassungen noch nicht gab.  Eine vorhandene
#: Datenbank soll weiterlaufen: die Ereignisse einer Nacht lassen sich nicht
#: nachtraeglich noch einmal aufnehmen.
#:
#: ``beacon`` haelt fest, *worauf* gehoert wurde.  Ohne die Spalte sind zwei
#: Baken in einer Datei nicht auseinanderzuhalten - ``peak_freq`` ist eine
#: Ablage von der jeweiligen Mittenfrequenz, und -324 Hz heisst dann in der
#: einen Zeile 143,0497 MHz und in der naechsten 49,9697 MHz.  Alte Zeilen
#: bekommen den leeren Text: unbekannt ist ehrlicher als geraten.
MIGRATIONS = {"beacon": "TEXT NOT NULL DEFAULT ''"}


class Recorder:
    def __init__(self, cfg: RecordConfig, sample_rate: float,
                 freqs: np.ndarray, row_rate: float,
                 meta: dict | None = None) -> None:
        self.cfg = cfg
        self.freqs = np.asarray(freqs, dtype=np.float64)
        self.sample_rate = float(sample_rate)
        self.row_rate = float(row_rate)
        self.meta = meta or {}
        #: Name der Bake, wie er zu jedem Ereignis in die Datenbank kommt.
        self.beacon = str(self.meta.get("beacon", "") or "")
        self.root = Path(cfg.directory)
        self.written = 0
        self.skipped = 0
        self.dropped = 0
        self.errors: list[str] = []

        span = cfg.pre_roll + cfg.post_roll + 5.0
        self.iq = IqRing(sample_rate, max(cfg.iq_ring, span))
        self.frames = FrameRing(row_rate, max(cfg.iq_ring, span))
        self._pending: list[tuple[float, Event]] = []
        # Verworfenes in einem eigenen Puffer, nicht in der Warteschlange
        # der Dateien: eine Flut von Stoertraegern darf keinem Meteor den
        # Platz nehmen.  deque.append ist threadsicher.
        self._rejected: deque = deque(maxlen=REJECTED_BACKLOG)
        self.rejected_logged = 0
        self._db: sqlite3.Connection | None = None
        # Dateien werden in einem eigenen Thread geschrieben.  Ein PNG kostet
        # ueber hundert Millisekunden - im DSP-Thread erledigt reisst das
        # Loecher in den Datenstrom.
        self._jobs: queue.Queue = queue.Queue(maxsize=32)
        self._writer: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._writer is not None:
            return
        # Die Datenbank gleich beim Start oeffnen, nicht erst beim ersten
        # Ereignis.  Sonst haengt eine Schemaaenderung daran, dass ein
        # Meteor kommt - in einer ruhigen Nacht Stunden spaeter, und wer
        # nachsieht, findet die alte Fassung vor und glaubt, es habe nicht
        # gewirkt.  Gemessen: nach einem Neustart vergingen sechs Minuten
        # ohne ein einziges Ereignis.
        self._ensure_db()
        self._stop.clear()
        self._writer = threading.Thread(target=self._writer_loop,
                                        name="recorder", daemon=True)
        self._writer.start()

    # -- Datenzufuhr ------------------------------------------------------
    def push_iq(self, samples: np.ndarray, timestamp: float) -> None:
        self.iq.push(samples, timestamp)

    def push_frame(self, frame: SpectrumFrame) -> None:
        self.frames.push(frame.timestamp, frame.power_db)

    def submit(self, event: Event) -> bool:
        """Ereignis vormerken.  Geschrieben wird erst nach dem Nachlauf."""
        if not self.cfg.enabled:
            return False
        if event.peak_snr_db < self.cfg.min_snr or event.kind in self.cfg.skip_kinds:
            self.skipped += 1
            if self.cfg.log_skipped:
                grund = "klasse" if event.kind in self.cfg.skip_kinds else "snr"
                self._rejected.append((event, grund))
            return False
        self._pending.append((event.t_end + self.cfg.post_roll, event))
        return True

    def tick(self, now: float, force: bool = False) -> list[Path]:
        """Faellige Ereignisse schreiben.

        ``force`` schreibt auch solche, deren Nachlauf noch laeuft - beim
        Beenden kommt kein Nachlauf mehr, und ein verkuerzter Ausschnitt ist
        besser als gar keiner.
        """
        ready = [(due, ev) for due, ev in self._pending if force or due <= now]
        if not ready:
            return []
        self._pending = [(d, e) for d, e in self._pending if not (force or d <= now)]
        return [p for p in (self._write(ev) for _, ev in ready) if p is not None]

    def close(self) -> list[Path]:
        newest = self.frames.newest
        out = self.tick(newest, force=True) if newest is not None else []
        if self._writer is not None:
            self._jobs.join()           # angefangene Dateien fertig schreiben
            self._stop.set()
            self._writer.join(timeout=10.0)
            self._writer = None
        self._flush_rejected()
        if self._db is not None:
            self._db.close()
            self._db = None
        return out

    # -- Schreib-Thread ---------------------------------------------------
    def _writer_loop(self) -> None:
        while not self._stop.is_set() or not self._jobs.empty():
            self._flush_rejected()
            try:
                job = self._jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._write_files(**job)
                self.written += 1
            except Exception as exc:            # pragma: no cover
                self.errors.append(repr(exc))
            finally:
                self._jobs.task_done()

    # -- Schreiben --------------------------------------------------------
    def _write(self, event: Event) -> Path | None:
        """Daten aus den Ringpuffern holen und den Schreibauftrag abgeben.

        Das Kopieren passiert hier - der Ringpuffer wird ja weiter gefuellt -,
        die Dateien schreibt der Writer-Thread.
        """
        stamp = datetime.fromtimestamp(event.t_start, tz=timezone.utc)
        folder = (self.root / stamp.strftime("%Y-%m-%d") /
                  (stamp.strftime("%H%M%S") + f"_{stamp.microsecond//1000:03d}"))

        t0 = event.t_start - self.cfg.pre_roll
        t1 = event.t_end + self.cfg.post_roll
        times, power = self.frames.extract(t0, t1)
        samples, iq_t0 = self.iq.extract(t0, t1)

        job = {"event": event, "folder": folder, "stamp": stamp,
               "times": times, "power": power, "samples": samples,
               "iq_t0": iq_t0}
        try:
            self._jobs.put_nowait(job)
        except queue.Full:
            self.dropped += 1
            return None
        return folder

    def _write_files(self, event: Event, folder: Path, stamp: datetime,
                     times: np.ndarray, power: np.ndarray,
                     samples: np.ndarray, iq_t0: float) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        payload = {"utc": stamp.isoformat(), **event.as_dict(), **self.meta}

        if self.cfg.save_png and len(times):
            self._write_png(folder / "spectro.png", times, power, event)

        if len(samples):
            payload["iq_t0"] = iq_t0
            payload["iq_samples"] = int(len(samples))
            if self.cfg.save_wav:
                self._write_wav(folder / "audio.wav", samples)
            if self.cfg.save_iq:
                np.savez_compressed(folder / "iq.npz", iq=samples,
                                    sample_rate=self.sample_rate, t0=iq_t0)

        (folder / "meta.json").write_text(json.dumps(payload, indent=2))
        np.savez_compressed(folder / "trace.npz",
                            trace=np.array(event.trace, dtype=np.float64))
        self._record_db(event, stamp, folder)

    def _write_png(self, path: Path, times: np.ndarray, power: np.ndarray,
                   event: Event) -> None:
        """Wasserfallausschnitt plus die beiden Schnitte durch das Ereignis.

        Der Ausschnitt allein taugt bei schwachen Ereignissen nicht: 13 dB
        ueber dem Rauschen sind nur wenige dB ueber dem staerksten
        Rauschausreisser derselben Zeile, und keine Farbskala macht daraus
        einen sichtbaren Fleck.  Darum stehen daneben die beiden Schnitte, in
        denen sich das Ereignis gegen die Schwellen ablesen laesst - wo nichts
        ist, sieht man dann auch, dass nichts ist.
        """
        import matplotlib
        matplotlib.use("Agg")            # rein dateibasiert, kein Display noetig
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap

        from ..ui import colormaps

        cmap = ListedColormap(colormaps.lut("viridis") / 255.0)
        # Noise Floor je Bin aus dem Ausschnitt selbst - so verschwindet die
        # Schraeglage des Bandes und uebrig bleibt der reine Stoerabstand.
        q = 0.25
        floor = (np.quantile(power, q, axis=0)
                 - 10.0 * np.log10(-np.log(1.0 - q)))
        snr = power - floor
        rel = times - event.t_start
        extent = [float(self.freqs[0]), float(self.freqs[-1]),
                  float(rel[-1]), float(rel[0])]

        peak_bin = int(np.abs(self.freqs - event.peak_freq).argmin())
        peak_row = int(np.abs(times - event.peak_time).argmin())

        fig = plt.figure(figsize=(11.0, 6.6), dpi=110)
        grid = fig.add_gridspec(2, 2, width_ratios=(3, 1.5),
                                height_ratios=(3, 1.2), hspace=0.28,
                                wspace=0.22)
        ax = fig.add_subplot(grid[0, 0])
        # Skala an das Ereignis anpassen statt an einen festen Hub: sonst
        # liegt ein schwaches Ereignis im unteren Drittel der Farbtabelle.
        top = max(10.0, float(event.peak_snr_db))
        ax.imshow(snr, aspect="auto", extent=extent, origin="upper",
                  cmap=cmap, vmin=-2.0, vmax=top, interpolation="nearest")
        ax.set_xlim(float(self.freqs[0]), float(self.freqs[-1]))
        ax.axhline(0.0, color="w", lw=0.8, ls="--", alpha=0.5)
        ax.axhline(event.duration, color="w", lw=0.8, ls="--", alpha=0.5)
        # Das Ereignis selbst markieren, nicht nur seine Zeitgrenzen
        ax.plot([event.peak_freq], [event.peak_time - event.t_start],
                marker="o", ms=13, mfc="none", mec="#ff3b30", mew=1.4)
        ax.set_ylabel(tr("Time relative to the start of the event [s]"))
        centre = self.meta.get("signal_freq")
        ax.set_xlabel(tr("Offset from {x:.4f} MHz [Hz]", x=centre/1e6) if centre
                      else tr("Offset [Hz]"))

        # Schnitt in der Zeit: der Spitzenbin ueber den ganzen Ausschnitt
        at = fig.add_subplot(grid[0, 1])
        at.plot(snr[:, peak_bin], rel, color="#1f77b4", lw=0.9)
        at.axhline(0.0, color="k", lw=0.8, ls="--", alpha=0.4)
        at.axhline(event.duration, color="k", lw=0.8, ls="--", alpha=0.4)
        at.set_ylim(extent[2], extent[3])
        at.set_xlabel("SNR [dB]")
        at.set_title(f"Bin {event.peak_freq:+.1f} Hz", fontsize=8)
        at.grid(alpha=0.25)

        # Schnitt in der Frequenz: das ganze Band im Augenblick der Spitze
        af = fig.add_subplot(grid[1, :])
        af.plot(self.freqs, snr[peak_row], color="#7f7f7f", lw=0.7,
                label=tr("Spectrum at the moment of the peak"))
        af.plot([event.peak_freq], [snr[peak_row, peak_bin]], "o",
                ms=7, mfc="none", mec="#ff3b30", mew=1.4)
        rest = np.delete(snr[peak_row], slice(max(0, peak_bin - 3), peak_bin + 4))
        af.axhline(float(rest.max()), color="#d62728", lw=0.8, ls=":",
                   label=tr("strongest noise outlier of this row "
                            "({rest:.1f} dB)", rest=rest.max()))
        af.set_xlim(float(self.freqs[0]), float(self.freqs[-1]))
        af.set_xlabel(tr("Offset [Hz]"))
        af.set_ylabel("SNR [dB]")
        af.grid(alpha=0.25)
        af.legend(fontsize=7, loc="upper right", framealpha=0.8)

        stamp = datetime.fromtimestamp(event.t_start, tz=timezone.utc)
        fig.suptitle(f"{stamp.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} UTC   "
                     f"{event.kind}   {event.peak_snr_db:.1f} dB SNR   "
                     f"{event.duration*1000:.0f} ms   "
                     f"{event.doppler_slope:+.0f} Hz/s", fontsize=9)
        fig.savefig(path, bbox_inches="tight")
        plt.close(fig)

    def _write_wav(self, path: Path, samples: np.ndarray) -> None:
        """Basisband auf einen hoerbaren Ton legen (wie ein SSB-Empfaenger)."""
        from scipy.signal import firwin, lfilter

        cut = min(1500.0, self.sample_rate / 2.0 * 0.8)
        taps = firwin(127, cut / (self.sample_rate / 2.0))
        filtered = lfilter(taps, 1.0, samples)
        t = np.arange(len(filtered)) / self.sample_rate
        audio = np.real(filtered * np.exp(2j * np.pi * self.cfg.audio_tone * t))

        peak = float(np.max(np.abs(audio))) or 1.0
        pcm = np.clip(audio / peak * 0.7, -1.0, 1.0)
        with wave.open(str(path), "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(int(round(self.sample_rate)))
            fh.writeframes((pcm * 32767).astype("<i2").tobytes())

    def _check_beacon(self) -> None:
        """Melden, wenn in dieser Datei schon eine andere Bake steht.

        Anders als beim Archiv ist das kein Datenverlust - die Spalte haelt
        beide auseinander, und die Datei bleibt brauchbar.  Aber der
        Tagesbericht wuerde beide Baken in einer Zaehlung zusammenwerfen,
        und das soll niemand erst im Diagramm bemerken.
        """
        if self._db is None:
            return
        fremd = [b for (b,) in self._db.execute(
            "SELECT DISTINCT beacon FROM events WHERE beacon <> ''")
            if b != self.beacon]
        if fremd:
            print((f"[events] {self.root / 'events.db'} already contains "
                  f"events from {', '.join(sorted(fremd))}, now "
                  f"{self.beacon or '(unnamed)'} is being written. "
                  "The column keeps the two apart, but the daily "
                  "report counts them together - better use a separate "
                  "[record] directory per instance."), flush=True)

    def _ensure_db(self) -> None:
        """Datenbank oeffnen, Schema anlegen, fehlende Spalten nachziehen."""
        if self._db is not None:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.root / "events.db",
                                   check_same_thread=False)
        self._db.executescript(SCHEMA)
        have = {row[1] for row in
                self._db.execute("PRAGMA table_info(events)")}
        for column, spec in MIGRATIONS.items():
            if column not in have:
                self._db.execute(
                    f"ALTER TABLE events ADD COLUMN {column} {spec}")
        self._db.commit()
        self._check_beacon()

    def _flush_rejected(self) -> None:
        """Verworfenes gesammelt eintragen - eine Transaktion je Durchlauf.

        Laeuft im Schreib-Thread wie ``_record_db``: dieselbe Verbindung
        wird so nie von zwei Threads zugleich benutzt.  Ein Fehler hier
        darf die Aufzeichnung der Meteore nicht anhalten.
        """
        if not self._rejected:
            return
        rows = []
        while self._rejected:
            try:
                event, grund = self._rejected.popleft()
            except IndexError:
                break
            stamp = datetime.fromtimestamp(event.t_start, tz=timezone.utc)
            rows.append((stamp.isoformat(), event.t_start, event.duration,
                         event.kind, event.peak_snr_db, event.peak_freq,
                         event.f_min, event.f_max, event.doppler_slope,
                         event.bandwidth_hz, event.n_frames, grund,
                         event.aircraft or "", self.beacon))
        try:
            self._ensure_db()
            self._db.executemany(
                "INSERT INTO verworfen (utc, t_start, duration, kind,"
                " peak_snr_db, peak_freq, f_min, f_max, doppler_slope,"
                " bandwidth_hz, n_frames, grund, aircraft, beacon)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            self._db.commit()
            self.rejected_logged += len(rows)
        except Exception as exc:                # pragma: no cover
            self.errors.append(repr(exc))

    def _record_db(self, event: Event, stamp: datetime, folder: Path) -> None:
        self._ensure_db()
        self._db.execute(
            "INSERT INTO events (utc, t_start, duration, kind, peak_snr_db,"
            " peak_freq, f_min, f_max, doppler_slope, bandwidth_hz, n_frames,"
            " path, beacon) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (stamp.isoformat(), event.t_start, event.duration, event.kind,
             event.peak_snr_db, event.peak_freq, event.f_min, event.f_max,
             event.doppler_slope, event.bandwidth_hz, event.n_frames,
             str(folder), self.beacon))
        self._db.commit()

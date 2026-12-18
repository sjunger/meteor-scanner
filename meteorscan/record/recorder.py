"""Write events to disk: PNG, WAV, IQ, JSON, SQLite."""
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
-- What the recorder does not record, as key figures only: without this
-- table nobody knows how much was rejected, and when.
CREATE TABLE IF NOT EXISTS rejected (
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
    reason        TEXT    NOT NULL,
    aircraft      TEXT    NOT NULL DEFAULT '',
    beacon        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS rejected_utc ON rejected(utc);
"""

#: At most this many rejected events wait for the writer thread.  A stuck
#: interfering carrier can deliver hundreds per minute; then the oldest are
#: lost instead of the memory.
REJECTED_BACKLOG = 5000

#: Columns that did not exist in earlier versions.  An existing database
#: should keep working: the events of a night cannot be recorded a second
#: time afterwards.
#:
#: ``beacon`` records *what* was being listened to.  Without the column, two
#: beacons in one file cannot be told apart - ``peak_freq`` is an offset
#: from the respective center frequency, and -324 Hz then means 143.0497 MHz
#: in one row and 49.9697 MHz in the next.  Old rows get the empty text:
#: unknown is more honest than guessed.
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
        #: Name of the beacon as it goes into the database with every event.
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
        # Rejected events in a buffer of their own, not in the queue of the
        # files: a flood of interfering carriers must not take the place of
        # any meteor.  deque.append is thread-safe.
        self._rejected: deque = deque(maxlen=REJECTED_BACKLOG)
        self.rejected_logged = 0
        self._db: sqlite3.Connection | None = None
        # Files are written in a thread of their own.  A PNG costs more than
        # a hundred milliseconds - done in the DSP thread, that tears holes
        # into the data stream.
        self._jobs: queue.Queue = queue.Queue(maxsize=32)
        self._writer: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._writer is not None:
            return
        # Open the database right at the start, not only with the first
        # event.  Otherwise a schema change depends on a meteor coming along
        # - hours later on a quiet night, and whoever checks finds the old
        # version and believes it had no effect.  Measured: after a restart,
        # six minutes passed without a single event.
        self._ensure_db()
        self._stop.clear()
        self._writer = threading.Thread(target=self._writer_loop,
                                        name="recorder", daemon=True)
        self._writer.start()

    # -- Data input --------------------------------------------------------
    def push_iq(self, samples: np.ndarray, timestamp: float) -> None:
        self.iq.push(samples, timestamp)

    def push_frame(self, frame: SpectrumFrame) -> None:
        self.frames.push(frame.timestamp, frame.power_db)

    def submit(self, event: Event) -> bool:
        """Queue an event.  It is written only after the post-roll."""
        if not self.cfg.enabled:
            return False
        if event.peak_snr_db < self.cfg.min_snr or event.kind in self.cfg.skip_kinds:
            self.skipped += 1
            if self.cfg.log_skipped:
                reason = "class" if event.kind in self.cfg.skip_kinds else "snr"
                self._rejected.append((event, reason))
            return False
        self._pending.append((event.t_end + self.cfg.post_roll, event))
        return True

    def tick(self, now: float, force: bool = False) -> list[Path]:
        """Write events that are due.

        ``force`` also writes those whose post-roll is still running - on
        exit no post-roll is coming any more, and a shortened clip is better
        than none at all.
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
            self._jobs.join()           # finish writing files in progress
            self._stop.set()
            self._writer.join(timeout=10.0)
            self._writer = None
        self._flush_rejected()
        if self._db is not None:
            self._db.close()
            self._db = None
        return out

    # -- Writer thread -----------------------------------------------------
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

    # -- Writing -----------------------------------------------------------
    def _write(self, event: Event) -> Path | None:
        """Fetch data from the ring buffers and hand over the write job.

        The copying happens here - the ring buffer keeps being filled, after
        all -, the files are written by the writer thread.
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

        (folder / "meta.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8")
        np.savez_compressed(folder / "trace.npz",
                            trace=np.array(event.trace, dtype=np.float64))
        self._record_db(event, stamp, folder)

    def _write_png(self, path: Path, times: np.ndarray, power: np.ndarray,
                   event: Event) -> None:
        """Waterfall section plus the two cuts through the event.

        The section alone is no good for weak events: 13 dB above the noise
        is only a few dB above the strongest noise outlier of the same row,
        and no color scale turns that into a visible spot.  That is why the
        two cuts are next to it, in which the event can be read against the
        thresholds - where there is nothing, one then also sees that there
        is nothing.
        """
        import matplotlib
        matplotlib.use("Agg")            # purely file-based, no display needed
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap

        from ..ui import colormaps

        cmap = ListedColormap(colormaps.lut("viridis") / 255.0)
        # Noise floor per bin from the section itself - this removes the
        # tilt of the band and leaves the pure signal-to-noise ratio.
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
        # Fit the scale to the event instead of a fixed range: otherwise a
        # weak event lies in the lower third of the color table.
        top = max(10.0, float(event.peak_snr_db))
        ax.imshow(snr, aspect="auto", extent=extent, origin="upper",
                  cmap=cmap, vmin=-2.0, vmax=top, interpolation="nearest")
        ax.set_xlim(float(self.freqs[0]), float(self.freqs[-1]))
        ax.axhline(0.0, color="w", lw=0.8, ls="--", alpha=0.5)
        ax.axhline(event.duration, color="w", lw=0.8, ls="--", alpha=0.5)
        # Mark the event itself, not only its time limits
        ax.plot([event.peak_freq], [event.peak_time - event.t_start],
                marker="o", ms=13, mfc="none", mec="#ff3b30", mew=1.4)
        ax.set_ylabel(tr("Time relative to the start of the event [s]"))
        centre = self.meta.get("signal_freq")
        ax.set_xlabel(tr("Offset from {x:.4f} MHz [Hz]", x=centre/1e6) if centre
                      else tr("Offset [Hz]"))

        # Cut in time: the peak bin over the whole section
        at = fig.add_subplot(grid[0, 1])
        at.plot(snr[:, peak_bin], rel, color="#1f77b4", lw=0.9)
        at.axhline(0.0, color="k", lw=0.8, ls="--", alpha=0.4)
        at.axhline(event.duration, color="k", lw=0.8, ls="--", alpha=0.4)
        at.set_ylim(extent[2], extent[3])
        at.set_xlabel("SNR [dB]")
        at.set_title(f"Bin {event.peak_freq:+.1f} Hz", fontsize=8)
        at.grid(alpha=0.25)

        # Cut in frequency: the whole band at the moment of the peak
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
        """Shift the baseband to an audible tone (like an SSB receiver)."""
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
        """Report if this file already contains a different beacon.

        Unlike with the archive this is no data loss - the column keeps the
        two apart, and the file stays usable.  But the daily report would
        lump both beacons together in one count, and nobody should notice
        that only in the chart.
        """
        if self._db is None:
            return
        foreign = [b for (b,) in self._db.execute(
            "SELECT DISTINCT beacon FROM events WHERE beacon <> ''")
            if b != self.beacon]
        if foreign:
            print((f"[events] {self.root / 'events.db'} already contains "
                  f"events from {', '.join(sorted(foreign))}, now "
                  f"{self.beacon or '(unnamed)'} is being written. "
                  "The column keeps the two apart, but the daily "
                  "report counts them together - better use a separate "
                  "[record] directory per instance."), flush=True)

    def _ensure_db(self) -> None:
        """Open the database, create the schema, add missing columns."""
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
        """Enter rejected events in bulk - one transaction per pass.

        Runs in the writer thread like ``_record_db``: that way the same
        connection is never used by two threads at once.  An error here must
        not stop the recording of meteors.
        """
        if not self._rejected:
            return
        rows = []
        while self._rejected:
            try:
                event, reason = self._rejected.popleft()
            except IndexError:
                break
            stamp = datetime.fromtimestamp(event.t_start, tz=timezone.utc)
            rows.append((stamp.isoformat(), event.t_start, event.duration,
                         event.kind, event.peak_snr_db, event.peak_freq,
                         event.f_min, event.f_max, event.doppler_slope,
                         event.bandwidth_hz, event.n_frames, reason,
                         event.aircraft or "", self.beacon))
        try:
            self._ensure_db()
            self._db.executemany(
                "INSERT INTO rejected (utc, t_start, duration, kind,"
                " peak_snr_db, peak_freq, f_min, f_max, doppler_slope,"
                " bandwidth_hz, n_frames, reason, aircraft, beacon)"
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

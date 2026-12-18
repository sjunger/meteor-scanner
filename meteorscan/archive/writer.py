"""Continuous spectrogram archive, one file per hour.

Writing happens in a thread of its own.  On an SD card a flush can
occasionally take tens of milliseconds - done in the DSP thread, those would
be lost samples.
"""
from __future__ import annotations

import queue
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..dsp.spectrogram import SpectrumFrame
from .format import (DEFAULT_OFFSET_DB, encode, incompatible,
                     read_sidecar, record_dtype, sidecar_path,
                     write_sidecar)


class ArchiveConflict(RuntimeError):
    """The existing file contains something else than what is coming.

    Not a write error: a full disk sorts itself out after five attempts,
    this never would.  It is therefore reported at once and the archive is
    switched off, instead of counting up to the error limit.
    """

    def __init__(self, path, conflicts) -> None:
        self.path = path
        self.conflicts = conflicts
        details = ", ".join(f"{f}: found {a}, now {b}"
                          for f, a, b in conflicts)
        super().__init__(
            (f"{path} belongs to a different recording ({details}). Is a "
            "second scanner writing to the same archive directory? "
            "Every instance needs its own."))


class ArchiveWriter:
    def __init__(self, directory: str | Path, freqs: np.ndarray,
                 row_rate: float, meta: dict | None = None,
                 flush_rows: int = 128,
                 offset_db: float = DEFAULT_OFFSET_DB) -> None:
        self.root = Path(directory)
        self.freqs = np.asarray(freqs, dtype=np.float64)
        self.row_rate = float(row_rate)
        self.meta = meta or {}
        self.flush_rows = flush_rows
        self.dtype = record_dtype(len(self.freqs))

        self._fh = None
        self._hour: str | None = None
        self._offset_db = float(offset_db)
        self._buf: list[np.ndarray] = []
        self.rows = 0
        self.bytes = 0
        self.dropped = 0
        #: Values outside the representable range.  clipped_high is real
        #: data loss and must not occur.
        self.clipped_low = 0
        self.clipped_high = 0
        #: Write errors (full disk, permission problems, ...).
        self.errors = 0
        self.last_error = ""
        #: After repeated errors the archive is given up - the scanner keeps
        #: running.  A lost recording is annoying, silently losing the whole
        #: night would be worse.
        self.disabled = False
        self.max_errors = 5
        self._queue: queue.Queue = queue.Queue(maxsize=1024)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="archive",
                                        daemon=True)
        self._thread.start()

    def push(self, frame: SpectrumFrame) -> None:
        """Queue a row for writing - never blocks."""
        if self.disabled:
            self.dropped += 1
            return
        try:
            self._queue.put_nowait((frame.timestamp, frame.power_db.copy()))
        except queue.Full:
            self.dropped += 1

    def _loop(self) -> None:
        while not self._stop.is_set() or not self._queue.empty():
            try:
                timestamp, power_db = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if self.disabled:
                self.dropped += 1
                continue
            try:
                self._append(timestamp, power_db)
            except ArchiveConflict as exc:
                # Do not count this one: it will not get better at the sixth
                # attempt.  Switch off at once, report loudly, keep running.
                self.errors += 1
                self.last_error = repr(exc)
                self.disabled = True
                self._buf.clear()
                self._close_file()
                print(f"[archive] disabled: {exc}", flush=True)
            except Exception as exc:
                # The thread must not die from this: otherwise the scanner
                # seems to run on normally and nobody notices that nothing
                # is being recorded any more.
                self.errors += 1
                self.last_error = repr(exc)
                self._buf.clear()
                try:
                    if self._fh is not None:
                        self._fh.close()
                except Exception:
                    pass
                self._fh = None
                self._hour = None
                if self.errors >= self.max_errors:
                    self.disabled = True
                    print((f"[archive] disabled after {self.errors} "
                          f"errors: {self.last_error}"), flush=True)

    def _append(self, timestamp: float, power_db: np.ndarray) -> None:
        frame = SpectrumFrame(power_db, timestamp, self.freqs)
        stamp = datetime.fromtimestamp(frame.timestamp, tz=timezone.utc)
        hour = stamp.strftime("%Y-%m-%d/%H")
        if hour != self._hour:
            self._open(hour)

        record = np.empty(1, dtype=self.dtype)
        record["t"][0] = frame.timestamp
        values, low, high = encode(frame.power_db, self._offset_db)
        record["p"][0] = values
        self.clipped_low += low
        self.clipped_high += high
        self._buf.append(record)
        if len(self._buf) >= self.flush_rows:
            self._flush()

    def _open(self, hour: str) -> None:
        self._close_file()
        path = self.root / f"{hour}.bin"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._guard(path)
        self._fh = open(path, "ab")
        self._hour = hour
        write_sidecar(path, self.freqs, self.row_rate, self._offset_db,
                      self.meta)

    def _guard(self, path: Path) -> None:
        """Do not write into a file that contains something else.

        Pointing two scanners at the same archive directory is noticed
        nowhere else: the rows end up alternating in the same file, and the
        sidecar file belongs to whoever writes last.  Measured, this gave a
        structurally valid file with 398 instead of 198 rows, half of which
        had been recorded on a frequency that is not stated in it.  An error
        that is found only during evaluation - if at all.
        """
        if not path.exists() or not sidecar_path(path).exists():
            return
        try:
            old = read_sidecar(path)
        except (OSError, ValueError):
            # An unreadable sidecar file is a different problem; hiding it
            # here would be wrong, and so would handling it here.
            return
        new = {"bins": int(len(self.freqs)),
               "freq_lo": float(self.freqs[0]),
               "freq_hi": float(self.freqs[-1]),
               "row_rate": float(self.row_rate),
               "offset_db": float(self._offset_db),
               **self.meta}
        conflicts = incompatible(old, new)
        if conflicts:
            raise ArchiveConflict(path, conflicts)

    def _flush(self) -> None:
        if not self._buf or self._fh is None:
            return
        block = np.concatenate(self._buf)
        self._fh.write(block.tobytes())
        self._fh.flush()
        # Count only now - earlier, the statistics would contain a row that
        # never reached the disk.
        self.rows += len(block)
        self.bytes += block.nbytes
        self._buf.clear()

    def _close_file(self) -> None:
        """Only close the hourly file - runs in the writer thread."""
        self._flush()
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        self._hour = None

    def close(self) -> None:
        """Stop the thread and close the file - to be called from outside."""
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=10.0)
            self._thread = None
        try:
            self._close_file()
        except Exception as exc:
            self.errors += 1
            self.last_error = repr(exc)

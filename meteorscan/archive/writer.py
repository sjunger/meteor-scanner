"""Fortlaufendes Spektrogramm-Archiv, eine Datei je Stunde.

Geschrieben wird in einem eigenen Thread.  Auf einer SD-Karte kann ein Flush
gelegentlich zweistellige Millisekunden dauern - im DSP-Thread erledigt waeren
das verlorene Samples.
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
    """Die vorhandene Datei enthaelt etwas anderes als das, was kommt.

    Kein Schreibfehler: eine volle Platte gibt sich nach fuenf Versuchen,
    das hier gaebe sich nie.  Es wird darum sofort gemeldet und das Archiv
    abgeschaltet, statt bis zur Fehlergrenze zu zaehlen.
    """

    def __init__(self, path, schief) -> None:
        self.path = path
        self.schief = schief
        teile = ", ".join(f"{f}: vorhanden {a}, jetzt {b}"
                          for f, a, b in schief)
        super().__init__(
            f"{path} gehoert zu einer anderen Aufnahme ({teile}). "
            "Laeuft ein zweiter Scanner auf dasselbe Archivverzeichnis? "
            "Jede Instanz braucht ein eigenes.")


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
        #: Werte ausserhalb des darstellbaren Bereichs.  clipped_high ist
        #: echter Datenverlust und darf nicht vorkommen.
        self.clipped_low = 0
        self.clipped_high = 0
        #: Schreibfehler (volle Platte, Rechteprobleme, ...).
        self.errors = 0
        self.last_error = ""
        #: Nach wiederholten Fehlern wird das Archiv aufgegeben - der Scanner
        #: laeuft weiter.  Eine verlorene Aufzeichnung ist aergerlich, ein
        #: stiller Totalausfall der Nacht waere schlimmer.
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
        """Zeile zum Schreiben vormerken - blockiert nie."""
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
                # Nicht mitzaehlen: das wird beim sechsten Versuch nicht
                # besser.  Sofort abschalten, laut melden, weiterlaufen.
                self.errors += 1
                self.last_error = repr(exc)
                self.disabled = True
                self._buf.clear()
                self._close_file()
                print(f"[archiv] abgeschaltet: {exc}", flush=True)
            except Exception as exc:
                # Der Thread darf hieran nicht sterben: sonst laeuft der
                # Scanner scheinbar normal weiter und niemand merkt, dass
                # nichts mehr aufgezeichnet wird.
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
                    print(f"[archiv] nach {self.errors} Fehlern abgeschaltet: "
                          f"{self.last_error}", flush=True)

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
        """Nicht in eine Datei schreiben, die etwas anderes enthaelt.

        Zwei Scanner auf dasselbe Archivverzeichnis zu richten faellt sonst
        nirgends auf: die Zeilen landen abwechselnd in derselben Datei, und
        den Beipackzettel gewinnt, wer zuletzt schreibt.  Gemessen ergab
        das eine strukturell gueltige Datei mit 398 statt 198 Zeilen, deren
        Haelfte auf einer Frequenz aufgenommen wurde, die nicht darin steht.
        Ein Fehler, den man erst bei der Auswertung findet - wenn ueberhaupt.
        """
        if not path.exists() or not sidecar_path(path).exists():
            return
        try:
            alt = read_sidecar(path)
        except (OSError, ValueError):
            # Ein unlesbarer Beipackzettel ist ein anderes Problem; ihn hier
            # zu verschweigen waere falsch, ihn hier zu behandeln auch.
            return
        neu = {"bins": int(len(self.freqs)),
               "freq_lo": float(self.freqs[0]),
               "freq_hi": float(self.freqs[-1]),
               "row_rate": float(self.row_rate),
               "offset_db": float(self._offset_db),
               **self.meta}
        schief = incompatible(alt, neu)
        if schief:
            raise ArchiveConflict(path, schief)

    def _flush(self) -> None:
        if not self._buf or self._fh is None:
            return
        block = np.concatenate(self._buf)
        self._fh.write(block.tobytes())
        self._fh.flush()
        # Erst jetzt zaehlen - vorher stuende in der Statistik eine Zeile,
        # die die Platte nie erreicht hat.
        self.rows += len(block)
        self.bytes += block.nbytes
        self._buf.clear()

    def _close_file(self) -> None:
        """Nur die Stundendatei schliessen - laeuft im Schreib-Thread."""
        self._flush()
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        self._hour = None

    def close(self) -> None:
        """Thread beenden und Datei schliessen - von aussen aufzurufen."""
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=10.0)
            self._thread = None
        try:
            self._close_file()
        except Exception as exc:
            self.errors += 1
            self.last_error = repr(exc)

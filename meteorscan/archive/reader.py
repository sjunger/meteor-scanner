"""Archiv wieder einlesen - fuer die Neuauswertung ganzer Naechte."""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

import numpy as np

from ..dsp.spectrogram import SpectrumFrame
from .format import decode, read_sidecar, record_dtype


class ArchiveReader:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.meta = read_sidecar(self.path)
        self.bins = int(self.meta["bins"])
        self.row_rate = float(self.meta["row_rate"])
        self.offset_db = float(self.meta["offset_db"])
        self.dtype = record_dtype(self.bins)
        self.freqs = np.linspace(self.meta["freq_lo"], self.meta["freq_hi"],
                                 self.bins)
        # Zeilenzahl aus der Dateigroesse - so ist auch eine abgebrochene
        # Aufzeichnung vollstaendig lesbar.
        self.rows = self.path.stat().st_size // self.dtype.itemsize

    @property
    def duration(self) -> float:
        return self.rows / self.row_rate

    def frames(self, chunk: int = 512) -> Iterator[SpectrumFrame]:
        data = np.memmap(self.path, dtype=self.dtype, mode="r",
                         shape=(self.rows,))
        for start in range(0, self.rows, chunk):
            block = data[start:start + chunk]
            power = decode(np.asarray(block["p"]), self.offset_db)
            times = np.asarray(block["t"])
            for i in range(len(block)):
                yield SpectrumFrame(power[i], float(times[i]), self.freqs)

    def spectrogram(self) -> tuple[np.ndarray, np.ndarray]:
        """Ganze Datei als (Zeitstempel, Leistungsmatrix)."""
        data = np.memmap(self.path, dtype=self.dtype, mode="r",
                         shape=(self.rows,))
        return (np.array(data["t"]),
                decode(np.asarray(data["p"]), self.offset_db))

    def times(self) -> np.ndarray:
        """Nur die Zeitstempel - ohne die Leistungswerte zu entpacken.

        Wer wissen will, ob eine Datei einen Zeitpunkt abdeckt, muss dafuer
        nicht 35 MB dekodieren.
        """
        data = np.memmap(self.path, dtype=self.dtype, mode="r",
                         shape=(self.rows,))
        return np.array(data["t"])

    def slice(self, t0: float, t1: float) -> tuple[np.ndarray, np.ndarray]:
        """Ausschnitt zwischen zwei Zeitpunkten.

        Entpackt wird nur, was gebraucht wird.  Fuer ein zugeschnittenes
        Fenster von vier Sekunden sind das 47 Zeilen statt 42188 - gemessen
        1186 ms gegen 25 ms.
        """
        data = np.memmap(self.path, dtype=self.dtype, mode="r",
                         shape=(self.rows,))
        times = np.asarray(data["t"])
        hit = np.flatnonzero((times >= t0) & (times <= t1))
        if not len(hit):
            empty = np.zeros((0, self.bins), dtype=np.float32)
            return np.zeros(0), empty
        block = data[hit[0]:hit[-1] + 1]
        return (np.array(block["t"]),
                decode(np.asarray(block["p"]), self.offset_db))


def find_archives(target: str | Path) -> list[Path]:
    """Eine Datei, ein Tagesverzeichnis oder ein ganzes Archiv annehmen."""
    path = Path(target)
    if path.is_file():
        return [path]
    return sorted(path.rglob("*.bin"))

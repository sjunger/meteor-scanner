"""Gemeinsame Schnittstelle aller IQ-Quellen."""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Protocol

import numpy as np


class Sink(Protocol):
    def __call__(self, samples: np.ndarray, timestamp: float) -> None: ...


class Source(ABC):
    """Liefert komplexe Basisbandsamples in Bloecken an einen Sink.

    Der Sink wird aus dem Quellen-Thread heraus aufgerufen und darf niemals
    blockieren - sonst gehen Samples verloren.
    """

    name: str = "source"

    def __init__(self, sample_rate: float) -> None:
        self.sample_rate = float(sample_rate)
        self._sink: Sink | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        #: Beim letzten Stoppen nicht sauber beendet.
        self.stuck = False

    def start(self, sink: Sink) -> None:
        if self._thread is not None:
            raise RuntimeError("source is already running")
        self._sink = sink
        self._stop.clear()
        self._thread = threading.Thread(target=self._guarded_run,
                                        name=f"src-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=3.0)
            # Auch wenn der Thread haengt, wird die Quelle freigegeben - sonst
            # laesst sie sich nach einem Aussetzer nie wieder starten.  Der
            # Thread ist ein Daemon und stirbt spaetestens mit dem Prozess.
            self.stuck = thread.is_alive()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def emit(self, samples: np.ndarray, timestamp: float) -> None:
        if self._sink is not None:
            self._sink(samples, timestamp)

    def _guarded_run(self) -> None:
        try:
            self._run()
        except Exception:  # pragma: no cover - im GUI-Betrieb sichtbar machen
            import traceback
            traceback.print_exc()

    @abstractmethod
    def _run(self) -> None:
        """Samples erzeugen/lesen und per :meth:`emit` weitergeben."""

    def describe(self) -> str:
        return f"{self.name} @ {self.sample_rate/1e3:.1f} kS/s"

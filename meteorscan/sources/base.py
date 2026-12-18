"""Common interface of all IQ sources."""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Protocol

import numpy as np


class Sink(Protocol):
    def __call__(self, samples: np.ndarray, timestamp: float) -> None: ...


class Source(ABC):
    """Delivers complex baseband samples in blocks to a sink.

    The sink is called from within the source thread and must never block -
    otherwise samples are lost.
    """

    name: str = "source"

    def __init__(self, sample_rate: float) -> None:
        self.sample_rate = float(sample_rate)
        self._sink: Sink | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        #: Did not end cleanly at the last stop.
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
            # Even if the thread hangs, the source is released - otherwise
            # it could never be started again after a dropout.  The thread
            # is a daemon and dies with the process at the latest.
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
        except Exception:  # pragma: no cover - make it visible in GUI operation
            import traceback
            traceback.print_exc()

    @abstractmethod
    def _run(self) -> None:
        """Generate/read samples and pass them on via :meth:`emit`."""

    def describe(self) -> str:
        return f"{self.name} @ {self.sample_rate/1e3:.1f} kS/s"

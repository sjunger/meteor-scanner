"""Observation coverage from the spectrogram archive.

Without this, an hour without a receiver cannot be told from an hour without
meteors - and precisely that produces wrong activity curves.  The event list
is no good for it: it only knows when something happened, not when there was
observation.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

from ..archive.format import read_sidecar, record_dtype
from ..archive.reader import find_archives


def from_archive(target: str | Path) -> dict[tuple[date, int], float]:
    """Share of each (day, hour) that was actually recorded."""
    seconds: dict[tuple[date, int], float] = {}
    for path in find_archives(target):
        meta = read_sidecar(path)
        dtype = record_dtype(int(meta["bins"]))
        rows = path.stat().st_size // dtype.itemsize
        if rows == 0:
            continue
        row_rate = float(meta["row_rate"])
        data = np.memmap(path, dtype=dtype, mode="r", shape=(rows,))
        times = np.asarray(data["t"], dtype=np.float64)
        # The archive holds a time stamp per row - gaps thus count correctly
        # as not observed instead of filling the hour.
        hours = (times // 3600).astype(np.int64)
        for hour_index, count in zip(*np.unique(hours, return_counts=True)):
            stamp = datetime.fromtimestamp(int(hour_index) * 3600,
                                           tz=timezone.utc)
            key = (stamp.date(), stamp.hour)
            seconds[key] = seconds.get(key, 0.0) + float(count) / row_rate
    return {key: min(value / 3600.0, 1.0) for key, value in seconds.items()}

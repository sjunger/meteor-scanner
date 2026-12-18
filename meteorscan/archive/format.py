"""File format of the spectrogram archive.

A row in the archive is a float64 time stamp followed by one uint8 per
frequency bin.  The time stamp per row costs about one percent of space and
makes the archive immune to gaps - with only a start time and the row rate,
every dropped block would shift the entire time axis after it.

The quantization to 0.5 dB does no harm: the noise floor varies from row to
row by a multiple of that.  A day of continuous operation thus takes about
840 MB instead of 3.4 GB in float32 - and can be evaluated again at any time
with better detector parameters.

The number of rows is nowhere in the metadata; it follows from the file
size.  That way an archive survives even a hard abort.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

MAGIC = "meteorscan-archive-1"
STEP_DB = 0.5

#: Fixed reference level instead of an estimate from the first rows.
#:
#: The first draft derived it from the first row - the least reliable one of
#: all: right after tuning, an RTL-SDR delivers nonsense at first.  In one
#: measurement run the reference ended up 120 dB too low, and 0.73 percent
#: of the values were clipped at the top, that is, destroyed.  With a fixed
#: reference the range goes from -160 dB to -32.5 dB; the noise floor of an
#: RTL-SDR is at about -90 dB, a strong signal at -40 dB.  As a side effect,
#: archives become directly comparable across sessions.
DEFAULT_OFFSET_DB = -160.0


def record_dtype(bins: int) -> np.dtype:
    return np.dtype([("t", "<f8"), ("p", "u1", (bins,))])


def sidecar_path(path: Path) -> Path:
    return path.with_suffix(".json")


def write_sidecar(path: Path, freqs: np.ndarray, row_rate: float,
                  offset_db: float, meta: dict) -> None:
    payload = {
        "magic": MAGIC,
        "bins": int(len(freqs)),
        "freq_lo": float(freqs[0]),
        "freq_hi": float(freqs[-1]),
        "row_rate": float(row_rate),
        "offset_db": float(offset_db),
        "step_db": STEP_DB,
        **meta,
    }
    sidecar_path(path).write_text(json.dumps(payload, indent=2),
                                  encoding="utf-8")


#: Parameters that must not change within a file.
#:
#: ``bins`` determines the row length - a change makes the file unreadable
#: from there on.  The others do not change the shape, but the meaning:
#: ``signal_freq`` defines what every frequency offset refers to, and
#: ``offset_db`` and ``step_db`` what a stored number means in dB.  If the
#: same file holds two different answers, it is not half right but entirely
#: wrong.
IDENTITY = ("bins", "freq_lo", "freq_hi", "row_rate", "offset_db",
            "step_db", "signal_freq")


def incompatible(old: dict, new: dict) -> list[tuple[str, object, object]]:
    """Which parameters of an existing file do not match the new ones.

    Only what the *existing* file contains is compared: older archives do
    not know ``signal_freq`` yet, and what is missing there cannot be
    refuted.
    """
    conflicts = []
    for field_name in IDENTITY:
        if field_name not in old:
            continue
        a, b = old[field_name], new.get(field_name)
        if b is None:
            continue
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(a))):
                continue
        elif a == b:
            continue
        conflicts.append((field_name, a, b))
    return conflicts


def read_sidecar(path: Path) -> dict:
    data = json.loads(sidecar_path(path).read_text(encoding="utf-8"))
    if data.get("magic") != MAGIC:
        raise ValueError(f"{path}: not a meteorscan archive")
    return data


def encode(power_db: np.ndarray, offset_db: float) -> tuple[np.ndarray, int, int]:
    """Quantize; also returns how much was clipped at the bottom/top."""
    steps = np.round((power_db - offset_db) / STEP_DB)
    low = int(np.count_nonzero(steps < 0))
    high = int(np.count_nonzero(steps > 255))
    return np.clip(steps, 0, 255).astype(np.uint8), low, high


def decode(raw: np.ndarray, offset_db: float) -> np.ndarray:
    return (raw.astype(np.float32) * STEP_DB + offset_db).astype(np.float32)

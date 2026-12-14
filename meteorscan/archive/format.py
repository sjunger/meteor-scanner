"""Dateiformat des Spektrogramm-Archivs.

Eine Zeile im Archiv ist ein float64-Zeitstempel gefolgt von einem uint8 je
Frequenzbin.  Der Zeitstempel je Zeile kostet rund ein Prozent Platz und macht
das Archiv gegen Luecken immun - haette man nur eine Startzeit und die
Zeilenrate, wuerde jeder verworfene Block die gesamte spaetere Zeitachse
verschieben.

Die Quantisierung auf 0.5 dB ist unkritisch: der Noise Floor schwankt von Zeile
zu Zeile um ein Vielfaches davon.  Ein Tag Dauerbetrieb kostet so rund 840 MB
statt 3.4 GB in float32 - und laesst sich jederzeit mit besseren
Detektorparametern neu auswerten.

Die Zeilenzahl steht nirgends in den Metadaten; sie ergibt sich aus der
Dateigroesse.  Damit ueberlebt ein Archiv auch einen harten Abbruch.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

MAGIC = "meteorscan-archive-1"
STEP_DB = 0.5

#: Fester Bezugspegel statt einer Schaetzung aus den ersten Zeilen.
#:
#: Der erste Entwurf leitete ihn aus der ersten Zeile ab - ausgerechnet der
#: unzuverlaessigsten: direkt nach dem Tunen liefert ein RTL-SDR erst einmal
#: Unsinn.  In einem Messlauf landete der Bezug dadurch 120 dB zu tief, und
#: 0.73 Prozent der Werte liefen oben in die Begrenzung, wurden also
#: zerstoert.  Mit festem Bezug reicht der Bereich von -160 dB bis -32.5 dB;
#: der Noise Floor eines RTL-SDR liegt bei etwa -90 dB, ein starkes Signal bei
#: -40 dB.  Nebenbei werden Archive dadurch ueber Sitzungen hinweg direkt
#: vergleichbar.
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
    sidecar_path(path).write_text(json.dumps(payload, indent=2))


#: Kennwerte, die innerhalb einer Datei nicht wechseln duerfen.
#:
#: ``bins`` bestimmt die Zeilenlaenge - ein Wechsel macht die Datei ab dort
#: unlesbar.  Die uebrigen wechseln nicht die Form, aber die Bedeutung:
#: ``signal_freq`` legt fest, worauf sich jede Frequenzablage bezieht, und
#: ``offset_db`` bzw. ``step_db``, was ein gespeicherter Zahlenwert in dB
#: heisst.  Stehen zwei verschiedene Antworten in derselben Datei, ist sie
#: nicht halb richtig, sondern ganz falsch.
IDENTITY = ("bins", "freq_lo", "freq_hi", "row_rate", "offset_db",
            "step_db", "signal_freq")


def incompatible(alt: dict, neu: dict) -> list[tuple[str, object, object]]:
    """Welche Kennwerte einer vorhandenen Datei nicht zu den neuen passen.

    Verglichen wird nur, was in der *vorhandenen* Datei steht: aeltere
    Archive kennen ``signal_freq`` noch nicht, und was dort fehlt, laesst
    sich nicht widerlegen.
    """
    schief = []
    for feld in IDENTITY:
        if feld not in alt:
            continue
        a, b = alt[feld], neu.get(feld)
        if b is None:
            continue
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(a))):
                continue
        elif a == b:
            continue
        schief.append((feld, a, b))
    return schief


def read_sidecar(path: Path) -> dict:
    data = json.loads(sidecar_path(path).read_text())
    if data.get("magic") != MAGIC:
        raise ValueError(f"{path}: kein Meteor-Scanner-Archiv")
    return data


def encode(power_db: np.ndarray, offset_db: float) -> tuple[np.ndarray, int, int]:
    """Quantisieren; gibt zusaetzlich zurueck, wie viel unten/oben anschlug."""
    steps = np.round((power_db - offset_db) / STEP_DB)
    low = int(np.count_nonzero(steps < 0))
    high = int(np.count_nonzero(steps > 255))
    return np.clip(steps, 0, 255).astype(np.uint8), low, high


def decode(raw: np.ndarray, offset_db: float) -> np.ndarray:
    return (raw.astype(np.float32) * STEP_DB + offset_db).astype(np.float32)

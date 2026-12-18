"""Farbtabellen ohne matplotlib-Abhaengigkeit.

Die Verlaeufe sind ueber wenige Stuetzstellen definiert und werden auf 256
Eintraege interpoliert - das reicht fuer einen Wasserfall voellig aus und
vermeidet Abhaengigkeiten, die je nach pyqtgraph-Installation fehlen.
"""
from __future__ import annotations

import numpy as np

_ANCHORS: dict[str, list[tuple[int, int, int]]] = {
    # dunkelblau -> gruen -> gelb, sehr gleichmaessige Helligkeit
    "viridis": [(68, 1, 84), (72, 40, 120), (62, 74, 137), (49, 104, 142),
                (38, 130, 142), (31, 158, 137), (53, 183, 121),
                (109, 205, 89), (180, 222, 44), (253, 231, 37)],
    # schwarz -> violett -> orange -> hell, hoher Kontrast fuer schwache Pings
    "inferno": [(0, 0, 4), (22, 11, 57), (66, 10, 104), (106, 23, 110),
                (147, 38, 103), (188, 55, 84), (221, 81, 58),
                (243, 120, 25), (252, 165, 10), (252, 255, 164)],
    # klassischer SDR-Look
    "sdr": [(0, 0, 0), (0, 0, 90), (0, 40, 160), (0, 130, 200),
            (0, 200, 160), (120, 230, 60), (240, 220, 0),
            (255, 130, 0), (255, 40, 0), (255, 255, 255)],
    # graustufen, gut zum Beurteilen von Rauschstruktur
    "gray": [(0, 0, 0), (255, 255, 255)],
}

NAMES = tuple(_ANCHORS)

#: Other spellings, the German one from before the translation.
ALIASES = {"grau": "gray", "grey": "gray"}


def lut(name: str, size: int = 256) -> np.ndarray:
    name = ALIASES.get(name, name)
    anchors = np.array(_ANCHORS.get(name, _ANCHORS["viridis"]), dtype=np.float32)
    src = np.linspace(0.0, 1.0, len(anchors))
    dst = np.linspace(0.0, 1.0, size)
    out = np.empty((size, 3), dtype=np.float32)
    for channel in range(3):
        out[:, channel] = np.interp(dst, src, anchors[:, channel])
    return out.astype(np.ubyte)

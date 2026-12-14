"""Oberflaeche - Qt wird erst geladen, wenn sie wirklich gebraucht wird.

Frueher standen hier gewoehnliche Importe.  Das hatte eine Nebenwirkung, die
man erst auf einem kleinen Rechner merkt: ``from ..ui import colormaps`` im
Recorder laedt zuerst dieses Paket, dieses Paket lud das Hauptfenster, und
das Hauptfenster lud pyqtgraph samt PyQt6.  Damit brauchte auch ein
kopfloser Lauf, ein Tagesbericht und selbst ``--make-icon`` die gesamte
Qt-Schicht - auf einem Raspberry Pi ohne installiertes PyQt6 waere
``--headless`` schlicht mit einem ImportError abgebrochen.

Mit ``__getattr__`` (PEP 562) bleibt ``from meteorscan.ui import MainWindow``
unveraendert moeglich, aber Qt kommt erst beim Zugriff.
"""
from __future__ import annotations

__all__ = ["MainWindow", "WaterfallView"]


def __getattr__(name: str):
    if name == "MainWindow":
        from .mainwindow import MainWindow
        return MainWindow
    if name == "WaterfallView":
        from .waterfall import WaterfallView
        return WaterfallView
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

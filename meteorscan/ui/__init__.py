"""Interface - Qt is loaded only when it is really needed.

There used to be ordinary imports here.  That had a side effect one notices
only on a small computer: ``from ..ui import colormaps`` in the recorder
first loads this package, this package loaded the main window, and the main
window loaded pyqtgraph along with PyQt6.  So even a headless run, a daily
report and ``--make-icon`` needed the entire Qt layer - on a Raspberry Pi
without PyQt6 installed, ``--headless`` would simply have aborted with an
ImportError.

With ``__getattr__`` (PEP 562) ``from meteorscan.ui import MainWindow``
remains possible unchanged, but Qt comes only on access.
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

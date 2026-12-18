"""Wasserfallanzeige mit Frequenz- und Zeitachse."""
from __future__ import annotations

import time
from datetime import datetime, timezone

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore

from ..dsp.spectrogram import SpectrumFrame
from ..i18n import tr
from . import colormaps

pg.setConfigOption("imageAxisOrder", "row-major")
pg.setConfigOption("antialias", False)

KIND_COLORS = {
    "underdense": "#ffffff",
    "overdense": "#ffd166",
    "head_echo": "#4cc9f0",
    "aircraft": "#8d99ae",
    "carrier": "#8d99ae",
    "noise": "#c77dff",
}


class UtcAxis(pg.AxisItem):
    """Zeitachse: Koordinate ist das Alter in Sekunden, Beschriftung UTC."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.now = time.time()

    def tickStrings(self, values, scale, spacing):  # noqa: N802 (Qt-Stil)
        out = []
        fmt = "%H:%M:%S" if spacing < 60 else "%H:%M"
        for age in values:
            stamp = datetime.fromtimestamp(self.now - age, tz=timezone.utc)
            out.append(stamp.strftime(fmt))
        return out


class WaterfallView(pg.GraphicsLayoutWidget):
    """Spektrum oben, Wasserfall darunter - gemeinsame Frequenzachse."""

    def __init__(self, freqs: np.ndarray, row_rate: float,
                 history: float = 120.0, colormap: str = "viridis") -> None:
        super().__init__()
        self.freqs = np.asarray(freqs, dtype=np.float64)
        self.row_rate = float(row_rate)
        self.setBackground("#101014")

        self._rows = max(16, int(round(history * self.row_rate)))
        self._cols = len(self.freqs)
        self._buf = np.full((self._rows, self._cols), -140.0, dtype=np.float32)
        self._newest_ts = time.time()
        self._levels = (-120.0, -60.0)
        self.paused = False

        # -- Spektrum (aktuelle Zeile) ------------------------------------
        self.spectrum_plot = self.addPlot(row=0, col=0)
        self.spectrum_plot.setMenuEnabled(False)
        self.spectrum_plot.showGrid(x=True, y=True, alpha=0.25)
        self.spectrum_plot.setLabel("left", tr("Level"), units="dB")
        self.spectrum_plot.getAxis("bottom").setStyle(showValues=False)
        self.spectrum_plot.setMaximumHeight(140)
        self.spectrum_curve = self.spectrum_plot.plot(
            self.freqs, np.zeros(self._cols), pen=pg.mkPen("#66d9a0", width=1))
        self._peak_hold = np.full(self._cols, -200.0, dtype=np.float32)
        self.peak_curve = self.spectrum_plot.plot(
            self.freqs, self._peak_hold, pen=pg.mkPen("#e0b040", width=1,
                                                      style=QtCore.Qt.PenStyle.DotLine))

        # -- Wasserfall ---------------------------------------------------
        self.time_axis = UtcAxis(orientation="left")
        self.wf_plot = self.addPlot(row=1, col=0,
                                    axisItems={"left": self.time_axis})
        self.wf_plot.setMenuEnabled(False)
        self.wf_plot.setLabel("bottom", tr("Offset from the carrier"), units="Hz")
        self.wf_plot.setLabel("left", tr("Time (UTC)"))
        self.wf_plot.getViewBox().invertY(True)   # neueste Zeile oben
        self.wf_plot.setXLink(self.spectrum_plot)

        self.image = pg.ImageItem(axisOrder="row-major")
        self.image.setLookupTable(colormaps.lut(colormap))
        self.wf_plot.addItem(self.image)

        # Marker der erkannten Ereignisse - Farbe nach Art
        self.event_markers = pg.ScatterPlotItem(pxMode=True, brush=None)
        self.wf_plot.addItem(self.event_markers)

        self.carrier_line = pg.InfiniteLine(
            pos=0.0, angle=90, pen=pg.mkPen("#ffffff40", width=1))
        self.wf_plot.addItem(self.carrier_line)
        self.spectrum_plot.addItem(pg.InfiniteLine(
            pos=0.0, angle=90, pen=pg.mkPen("#ffffff40", width=1)))

        self._apply_geometry()
        self.wf_plot.setLimits(xMin=self.freqs[0], xMax=self.freqs[-1],
                               yMin=0.0, yMax=self._rows / self.row_rate)
        self.wf_plot.setXRange(self.freqs[0], self.freqs[-1], padding=0)
        self.wf_plot.setYRange(0.0, self._rows / self.row_rate, padding=0)

        # -- Cursor -------------------------------------------------------
        self.readout = pg.TextItem(color="#c8c8d0", anchor=(0, 1))
        self.wf_plot.addItem(self.readout)
        self.scene().sigMouseMoved.connect(self._on_mouse)

    # -- Geometrie / Skalierung ------------------------------------------
    def _apply_geometry(self) -> None:
        """Bilddaten setzen und in Frequenz/Zeit-Koordinaten einpassen.

        Reihenfolge ist wichtig: ``setRect`` rechnet die Transformation aus der
        Bildgroesse aus und bleibt wirkungslos, solange das ImageItem noch
        keine Daten hat.
        """
        self.image.setImage(self._buf, levels=self._levels, autoLevels=False)
        span = float(self.freqs[-1] - self.freqs[0])
        height = self._rows / self.row_rate
        self.image.setRect(QtCore.QRectF(float(self.freqs[0]), 0.0, span, height))

    @property
    def history(self) -> float:
        return self._rows / self.row_rate

    def set_history(self, seconds: float) -> None:
        rows = max(16, int(round(seconds * self.row_rate)))
        if rows == self._rows:
            return
        buf = np.full((rows, self._cols), -140.0, dtype=np.float32)
        keep = min(rows, self._rows)
        buf[:keep] = self._buf[:keep]
        self._buf, self._rows = buf, rows
        self._apply_geometry()
        self.wf_plot.setLimits(yMin=0.0, yMax=self.history)
        self.wf_plot.setYRange(0.0, self.history, padding=0)

    def set_colormap(self, name: str) -> None:
        self.image.setLookupTable(colormaps.lut(name))

    def set_levels(self, low: float, high: float) -> None:
        if high - low < 1.0:
            high = low + 1.0
        self._levels = (float(low), float(high))
        self.image.setLevels(self._levels)
        self.spectrum_plot.setYRange(low - 5.0, high + 5.0, padding=0)

    def reset_peak_hold(self) -> None:
        self._peak_hold[:] = -200.0

    # -- Daten ------------------------------------------------------------
    def add_frames(self, frames: list[SpectrumFrame]) -> None:
        if not frames or self.paused:
            return
        rows = np.stack([f.power_db for f in frames])
        n = len(rows)
        if n >= self._rows:
            self._buf[:] = rows[-self._rows:][::-1]
        else:
            self._buf[n:] = self._buf[:-n]
            self._buf[:n] = rows[::-1]      # neueste Zeile nach oben
        self._newest_ts = frames[-1].timestamp

        self.time_axis.now = self._newest_ts
        self.time_axis.picture = None       # Neuzeichnen der Beschriftung
        self.time_axis.update()

        self.image.setImage(self._buf, levels=self._levels, autoLevels=False)
        latest = rows[-1]
        self.spectrum_curve.setData(self.freqs, latest)
        np.maximum(self._peak_hold, latest, out=self._peak_hold)
        self.peak_curve.setData(self.freqs, self._peak_hold)

    def set_events(self, events) -> None:
        """Erkannte Ereignisse im Wasserfall markieren."""
        if self.paused:
            return
        spots = []
        for ev in events:
            age = self._newest_ts - ev.peak_time
            if not 0.0 <= age <= self.history:
                continue
            colour = KIND_COLORS.get(ev.kind, "#ffffff")
            spots.append({
                "pos": (ev.peak_freq, age),
                "size": float(np.clip(9.0 + ev.peak_snr_db / 4.0, 9.0, 26.0)),
                "pen": pg.mkPen(colour, width=1.5),
                "brush": None,
                "symbol": "o",
            })
        self.event_markers.setData(spots)

    # -- Cursor -----------------------------------------------------------
    def _on_mouse(self, pos) -> None:
        vb = self.wf_plot.getViewBox()
        if not self.wf_plot.sceneBoundingRect().contains(pos):
            self.readout.setText("")
            return
        point = vb.mapSceneToView(pos)
        freq, age = float(point.x()), float(point.y())
        col = int(np.searchsorted(self.freqs, freq))
        row = int(round(age * self.row_rate))
        if not (0 <= col < self._cols and 0 <= row < self._rows):
            self.readout.setText("")
            return
        stamp = datetime.fromtimestamp(self._newest_ts - age, tz=timezone.utc)
        self.readout.setText(
            f"{freq:+.1f} Hz  {stamp.strftime('%H:%M:%S.%f')[:-3]} UTC  "
            f"{self._buf[row, col]:.1f} dB")
        self.readout.setPos(self.freqs[0], age)

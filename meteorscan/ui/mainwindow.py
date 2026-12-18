"""Main window: toolbar, waterfall, status line."""
from __future__ import annotations

from datetime import datetime, timezone

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from ..config import Config
from ..dsp.pipeline import Pipeline
from ..i18n import tr
from . import colormaps, statusline
from .waterfall import WaterfallView

HISTORY_CHOICES = (30, 60, 120, 300, 600)


class StatusLabel(QtWidgets.QLabel):
    """Status line that never runs into the widgets on its right.

    ``QStatusBar.showMessage`` simply draws its text across the whole bar,
    also underneath the antenna direction.  A label in the layout gets only
    the space that is really free, and fills it with what matters most.
    """

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[tuple[int, str]] = []
        # Do not let the text decide how narrow the window may become.
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Preferred)

    def set_parts(self, parts: list[tuple[int, str]]) -> None:
        self._parts = parts
        self._refit()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt style)
        super().resizeEvent(event)
        self._refit()

    def _refit(self) -> None:
        metrics = QtGui.QFontMetricsF(self.font())
        width = self.contentsRect().width()
        text = statusline.fit(self._parts, width, metrics.horizontalAdvance)
        self.setText(metrics.elidedText(
            text, QtCore.Qt.TextElideMode.ElideRight, width))
        # Nothing is lost: the tooltip has everything.
        self.setToolTip("\n".join(t for _, t in self._parts))


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, pipeline: Pipeline, cfg: Config) -> None:
        super().__init__()
        self.pipeline = pipeline
        self.cfg = cfg
        self._auto_levels = cfg.ui.auto_levels

        self.setWindowTitle(
            f"Meteor-Scanner - {cfg.radio.signal_freq/1e6:.4f} MHz")
        self.resize(1280, 860)

        self.view = WaterfallView(pipeline.freqs, pipeline.sample_rate / cfg.dsp.hop,
                                  history=cfg.ui.history, colormap=cfg.ui.colormap)
        self.view.wf_plot.setLabel(
            "bottom", tr("Offset from {x:.4f} MHz",
                         x=cfg.radio.signal_freq/1e6), units="Hz")

        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(6, 6, 6, 0)
        layout.setSpacing(6)
        layout.addWidget(self._build_controls())
        layout.addWidget(self.view, stretch=1)
        self.setCentralWidget(central)

        self.status = self.statusBar()
        self.status_label = StatusLabel()
        self.status_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.addWidget(self.status_label, 1)
        self.status_label.set_parts([(0, pipeline.describe())])
        # The direction to the transmitter does not change - so it does not
        # belong in the message rebuilt every half second but fixed at the
        # edge.
        if cfg.station.lat is not None and cfg.station.lon is not None:
            from ..adsb.geometry import Site, heading
            h = heading(Site(cfg.station.lat, cfg.station.lon,
                             cfg.station.alt or 0.0),
                        Site(cfg.adsb.tx_lat, cfg.adsb.tx_lon, cfg.adsb.tx_alt))
            label = QtWidgets.QLabel(
                tr("Antenna to {h}",
                   h=h.text(cfg.station.beacon or tr("transmitter"))))
            label.setToolTip(
                tr("True bearing from the station {lat:.3f} / {lon:.3f} to "
                   "the transmitter.  The elevation applies to a "
                   "scattering point halfway at {height_km:.0f} km "
                   "altitude - that is where meteor trails reflect.",
                   lat=cfg.station.lat, lon=cfg.station.lon,
                   height_km=h.height_km))
            self.status.addPermanentWidget(label)

        self._set_levels_from_ui()
        # What was counted before the window is no longer news.
        self._events_seen = pipeline.get_stats().events_total

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(40)                      # redraw at 25 Hz
        self.status_timer = QtCore.QTimer(self)
        self.status_timer.timeout.connect(self._update_status)
        self.status_timer.start(500)

    # -- Toolbar -----------------------------------------------------------
    def _build_controls(self) -> QtWidgets.QWidget:
        bar = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)

        self.pause_btn = QtWidgets.QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._on_pause)
        row.addWidget(self.pause_btn)

        row.addSpacing(12)
        self.auto_box = QtWidgets.QCheckBox(tr("Auto level"))
        self.auto_box.setChecked(self._auto_levels)
        self.auto_box.toggled.connect(self._on_auto)
        row.addWidget(self.auto_box)

        row.addWidget(QtWidgets.QLabel(tr("bottom")))
        self.low_spin = QtWidgets.QDoubleSpinBox()
        self.low_spin.setRange(-40.0, 60.0)
        self.low_spin.setValue(self.cfg.ui.level_low)
        self.low_spin.setSuffix(" dB")
        self.low_spin.valueChanged.connect(self._set_levels_from_ui)
        row.addWidget(self.low_spin)

        row.addWidget(QtWidgets.QLabel(tr("top")))
        self.high_spin = QtWidgets.QDoubleSpinBox()
        self.high_spin.setRange(-20.0, 120.0)
        self.high_spin.setValue(self.cfg.ui.level_high)
        self.high_spin.setSuffix(" dB")
        self.high_spin.valueChanged.connect(self._set_levels_from_ui)
        row.addWidget(self.high_spin)
        for spin in (self.low_spin, self.high_spin):
            spin.setToolTip(tr("Level relative to the estimated noise floor"))

        row.addSpacing(12)
        row.addWidget(QtWidgets.QLabel(tr("Colors")))
        self.cmap_box = QtWidgets.QComboBox()
        self.cmap_box.addItems(colormaps.NAMES)
        self.cmap_box.setCurrentText(colormaps.ALIASES.get(
            self.cfg.ui.colormap, self.cfg.ui.colormap))
        self.cmap_box.currentTextChanged.connect(self.view.set_colormap)
        row.addWidget(self.cmap_box)

        row.addWidget(QtWidgets.QLabel(tr("Time depth")))
        self.hist_box = QtWidgets.QComboBox()
        self.hist_box.addItems([f"{s} s" for s in HISTORY_CHOICES])
        closest = min(HISTORY_CHOICES, key=lambda s: abs(s - self.cfg.ui.history))
        self.hist_box.setCurrentText(f"{closest} s")
        self.hist_box.currentTextChanged.connect(
            lambda text: self.view.set_history(float(text.split()[0])))
        row.addWidget(self.hist_box)

        self.peak_btn = QtWidgets.QPushButton(tr("Clear peak hold"))
        self.peak_btn.clicked.connect(self.view.reset_peak_hold)
        row.addWidget(self.peak_btn)

        row.addStretch(1)
        row.addWidget(self._build_alarm())
        return bar

    def _build_alarm(self) -> QtWidgets.QWidget:
        """The bell - alert sound on an event, on or off.

        It is at the far right, set apart from the display controls: the
        other buttons change what one *sees*, this one does not.
        """
        from .alarm import Alarm, bell_icon

        self.alarm = Alarm(self.cfg.ui.alarm)
        self._bell_on = bell_icon(True)
        self._bell_off = bell_icon(False)

        self.alarm_btn = QtWidgets.QToolButton()
        self.alarm_btn.setCheckable(True)
        self.alarm_btn.setAutoRaise(True)
        self.alarm_btn.setIconSize(QtCore.QSize(22, 22))
        self.alarm_btn.setChecked(self.alarm.enabled)
        self.alarm_btn.toggled.connect(self._on_alarm)
        self._update_bell()
        return self.alarm_btn

    def _update_bell(self) -> None:
        enabled = self.alarm.enabled
        self.alarm_btn.setIcon(self._bell_on if enabled else self._bell_off)
        if not self.alarm.available:
            # Silent, but visibly silent: a button that does nothing and
            # looks like one that does is worse than none.
            self.alarm_btn.setEnabled(False)
            self.alarm_btn.setToolTip(
                tr("No alert sound possible - ") + (self.alarm.error or "?"))
            return
        self.alarm_btn.setToolTip(
            (tr("Alert sound on: a ping for every detected event")
             if enabled else tr("Alert sound off"))
            + tr(".  It counts the same as \"Events\" in the status bar - so "
                 "aircraft and interfering carriers as well."))

    def _on_alarm(self, checked: bool) -> None:
        self.alarm.enabled = checked
        self._update_bell()
        # Strike once when switching on: otherwise one learns only with the
        # next meteor whether the sound comes out at all - and that can be
        # an hour away.
        if checked:
            self.alarm.play()

    # -- Callbacks ---------------------------------------------------------
    def _on_pause(self, checked: bool) -> None:
        self.view.paused = checked
        self.pause_btn.setText(tr("Resume") if checked else "Pause")

    def _on_auto(self, checked: bool) -> None:
        self._auto_levels = checked
        self._set_levels_from_ui()

    def _set_levels_from_ui(self) -> None:
        noise = self.pipeline.get_stats().noise_db if self._auto_levels else 0.0
        self.view.set_levels(noise + self.low_spin.value(),
                             noise + self.high_spin.value())

    def _tick(self) -> None:
        frames = self.pipeline.drain()
        if frames:
            self.view.add_frames(frames)
            if self._auto_levels:
                self._set_levels_from_ui()
            if self.pipeline.detector is not None:
                newest = frames[-1].timestamp
                self.view.set_events(
                    self.pipeline.recent_events(newest - self.view.history))

    def _update_status(self) -> None:
        st = self.pipeline.get_stats()
        # An edge instead of a list of events: the counter is exactly the
        # value in the status line, and looking at it every half second
        # merges a shower into one sound instead of rattling.
        if st.events_total > self._events_seen:
            self._events_seen = st.events_total
            self.alarm.play()
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        # (rank, text): in a narrow window the highest rank goes first.  Lost
        # blocks or rows and all warnings have rank 0 and always stay.
        parts = [(1, f"{now} UTC"),
                 (3, tr("Noise {noise_db:6.1f} dB", noise_db=st.noise_db))]
        # The completed value for the minute next to the moving average: it
        # stands still while "Noise" follows every disturbance, and is thus
        # the value from which a drift can be read.
        if st.noise_floor_db:
            parts.append((4, f"Floor {st.noise_floor_db:6.1f} dBFS"))
        parts.append((5, f"Peak {st.peak_snr_db:5.1f} dB SNR"))
        if self.pipeline.detector is not None:
            parts.append((2, tr("Events {events_total} ({events_written} "
                                "rec.)", events_total=st.events_total,
                                events_written=st.events_written)))
        parts += [(7, tr("Load {x:4.0f} %", x=st.load*100)),
                  (0 if st.blocks_dropped else 9,
                   tr("Blocks {blocks_in} (-{blocks_dropped})",
                      blocks_in=st.blocks_in,
                      blocks_dropped=st.blocks_dropped)),
                  (0 if st.frames_dropped else 8,
                   tr("Rows {frames_out} (-{frames_dropped})",
                      frames_out=st.frames_out,
                      frames_dropped=st.frames_dropped))]
        archive = self.pipeline.archive
        if archive is not None and archive.disabled:
            parts.append((0, tr("ARCHIVE DISABLED (write error)")))
        elif archive is not None and (archive.dropped or archive.clipped_high
                                      or archive.errors):
            parts.append((0, tr("ARCHIVE is losing data ({dropped} rows, "
                                "{clipped_high} values, {errors} errors)",
                                dropped=archive.dropped,
                                clipped_high=archive.clipped_high,
                                errors=archive.errors)))
        cal = self.pipeline.calibrator
        if cal is not None and cal.ready:
            parts.append((6, f"LO {cal.offset_hz:+.1f} Hz "
                             f"({cal.ppm:+.2f} ppm)"))
        if st.stalled:
            parts.append((0, tr("NO DATA for {data_age:.0f} s",
                                data_age=st.data_age)))
        if st.last_error:
            parts.append((0, st.last_error))
        self.status_label.set_parts(parts)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt style)
        self.timer.stop()
        self.status_timer.stop()
        self.pipeline.stop()
        super().closeEvent(event)

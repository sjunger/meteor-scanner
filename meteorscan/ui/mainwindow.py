"""Hauptfenster: Bedienleiste, Wasserfall, Statuszeile."""
from __future__ import annotations

from datetime import datetime, timezone

from pyqtgraph.Qt import QtCore, QtWidgets

from ..config import Config
from ..dsp.pipeline import Pipeline
from ..i18n import tr
from . import colormaps
from .waterfall import WaterfallView

HISTORY_CHOICES = (30, 60, 120, 300, 600)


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
        self.status.showMessage(pipeline.describe())
        # Die Richtung zum Sender aendert sich nicht - sie gehoert also nicht
        # in die halbsekuendlich neu gebaute Meldung, sondern fest an den Rand.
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
        # Was vor dem Fenster gezaehlt wurde, ist keine Neuigkeit mehr.
        self._events_seen = pipeline.get_stats().events_total

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(40)                      # 25 Hz Bildaufbau
        self.status_timer = QtCore.QTimer(self)
        self.status_timer.timeout.connect(self._update_status)
        self.status_timer.start(500)

    # -- Bedienleiste -----------------------------------------------------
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
        """Die Glocke - Hinweiston bei einem Ereignis, an oder aus.

        Sie steht rechts aussen, abgesetzt von den Anzeigereglern: die
        anderen Knoepfe aendern, was man *sieht*, dieser nicht.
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
        an = self.alarm.enabled
        self.alarm_btn.setIcon(self._bell_on if an else self._bell_off)
        if not self.alarm.available:
            # Stumm, aber sichtbar stumm: ein Knopf, der nichts tut und so
            # aussieht wie einer, der etwas tut, ist schlimmer als keiner.
            self.alarm_btn.setEnabled(False)
            self.alarm_btn.setToolTip(
                tr("No alert sound possible - ") + (self.alarm.error or "?"))
            return
        self.alarm_btn.setToolTip(
            (tr("Alert sound on: a ping for every detected event")
             if an else tr("Alert sound off"))
            + tr(".  It counts the same as \"Events\" in the status bar - so "
                 "aircraft and interfering carriers as well."))

    def _on_alarm(self, checked: bool) -> None:
        self.alarm.enabled = checked
        self._update_bell()
        # Beim Einschalten einmal anschlagen: sonst weiss man erst beim
        # naechsten Meteor, ob der Ton ueberhaupt herauskommt - und der
        # kann eine Stunde auf sich warten lassen.
        if checked:
            self.alarm.play()

    # -- Callbacks --------------------------------------------------------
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
        # Flanke statt Ereignisliste: der Zaehler ist genau der Wert, der
        # in der Statuszeile steht, und ein halbsekuendlicher Blick darauf
        # fasst einen Schauer zu einem Ton zusammen, statt zu rattern.
        if st.events_total > self._events_seen:
            self._events_seen = st.events_total
            self.alarm.play()
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        parts = [f"{now} UTC",
                 tr("Noise {noise_db:6.1f} dB", noise_db=st.noise_db),
                 f"Peak {st.peak_snr_db:5.1f} dB SNR",
                 tr("Load {x:4.0f} %", x=st.load*100),
                 tr("Blocks {blocks_in} (-{blocks_dropped})",
                    blocks_in=st.blocks_in, blocks_dropped=st.blocks_dropped),
                 tr("Rows {frames_out} (-{frames_dropped})",
                    frames_out=st.frames_out, frames_dropped=st.frames_dropped)]
        if self.pipeline.detector is not None:
            parts.insert(3, tr("Events {events_total} ({events_written} "
                               "rec.)", events_total=st.events_total,
                               events_written=st.events_written))
        # Der abgeschlossene Minutenwert neben dem gleitenden Mittel: er
        # steht still, waehrend "Rauschen" jeder Stoerung folgt, und ist
        # damit der Wert, an dem sich eine Drift ablesen laesst.
        if st.noise_floor_db:
            parts.insert(2, f"Floor {st.noise_floor_db:6.1f} dBFS")
        archive = self.pipeline.archive
        if archive is not None and archive.disabled:
            parts.append(tr("ARCHIVE DISABLED (write error)"))
        elif archive is not None and (archive.dropped or archive.clipped_high
                                      or archive.errors):
            parts.append(tr("ARCHIVE is losing data ({dropped} rows, "
                            "{clipped_high} values, {errors} errors)",
                            dropped=archive.dropped,
                            clipped_high=archive.clipped_high,
                            errors=archive.errors))
        cal = self.pipeline.calibrator
        if cal is not None and cal.ready:
            parts.append(f"LO {cal.offset_hz:+.1f} Hz ({cal.ppm:+.2f} ppm)")
        if st.stalled:
            parts.append(tr("NO DATA for {data_age:.0f} s",
                            data_age=st.data_age))
        if st.last_error:
            parts.append(st.last_error)
        self.status.showMessage("   |   ".join(parts))

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt-Stil)
        self.timer.stop()
        self.status_timer.stop()
        self.pipeline.stop()
        super().closeEvent(event)

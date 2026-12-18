"""Verkettung Quelle -> DDC -> Spektrogramm, entkoppelt ueber Queues.

Die Quelle darf nie auf die Verarbeitung warten und die Verarbeitung nie auf
die GUI.  Deshalb sitzt zwischen jeder Stufe eine begrenzte Queue; laeuft sie
voll, werden die aeltesten Daten verworfen und gezaehlt, statt Samples am
Empfaenger zu stauen.
"""
from __future__ import annotations

import collections
import queue
import threading
import time
from dataclasses import dataclass

import numpy as np

from ..adsb.calibration import Calibrator
from ..adsb.matcher import AircraftMatcher
from ..archive.writer import ArchiveWriter
from ..config import DspConfig, WatchdogConfig
from ..detect.detector import Detector, Event
from ..record.noiselog import NoiseLog
from ..record.recorder import Recorder
from ..sources.base import Source
from .decimator import Ddc
from .spectrogram import Spectrograph, SpectrumFrame


@dataclass
class Stats:
    blocks_in: int = 0
    blocks_dropped: int = 0
    frames_out: int = 0
    frames_dropped: int = 0
    #: Anteil der Rechenzeit an der Echtzeit (>1 heisst: zu langsam).
    load: float = 0.0
    #: Median des Spektrums in dB, Schaetzung des Noise Floor.
    noise_db: float = -100.0
    #: Zuletzt in die Langzeitreihe geschriebener Noise Floor, in dB.  Anders
    #: als ``noise_db`` ist das ein abgeschlossener Minutenwert, kein
    #: gleitender Mittelwert - er steht auch dann noch, wenn gerade eine
    #: Stoerung laeuft.
    noise_floor_db: float = 0.0
    #: Breitbandimpulse je Minute aus derselben Reihe.
    noise_impulses: float = 0.0
    #: Staerkster Bin der letzten Zeile, relativ zum Noise Floor.
    peak_snr_db: float = 0.0
    events_total: int = 0
    events_written: int = 0
    #: Ereignisse, die ueber ADS-B einem Flugzeug zugeordnet wurden.
    aircraft_matched: int = 0
    #: Angewandter Oszillatorfehler in Hz.
    lo_offset_hz: float = 0.0
    #: Sekunden seit dem letzten Block der Quelle.
    data_age: float = 0.0
    #: Quelle liefert seit stall_timeout nichts mehr.
    stalled: bool = False
    restarts: int = 0
    last_error: str = ""

    def snapshot(self) -> "Stats":
        return Stats(**{k: v for k, v in self.__dict__.items()})


class Pipeline:
    def __init__(self, source: Source, cfg: DspConfig, shift: float = 0.0,
                 detector: Detector | None = None,
                 recorder: Recorder | None = None,
                 archive: ArchiveWriter | None = None,
                 noise: NoiseLog | None = None,
                 watchdog: WatchdogConfig | None = None,
                 adsb: AircraftMatcher | None = None,
                 calibrator: Calibrator | None = None,
                 calibrate_apply: bool = False,
                 input_depth: int = 8, output_depth: int = 512) -> None:
        self.source = source
        self.cfg = cfg
        factor = int(round(source.sample_rate / cfg.decim_rate))
        if factor < 1:
            raise ValueError(("decim_rate is higher than the sample rate of "
                             "the source"))
        self.decim_factor = factor
        self.ddc = Ddc(source.sample_rate, shift, factor, cfg.taps_per_phase)
        self.sample_rate = self.ddc.sample_rate_out
        self.spectrograph = Spectrograph(self.sample_rate, cfg.nfft, cfg.hop,
                                         cfg.display_bw)
        self.freqs = self.spectrograph.freqs

        self.detector = detector
        self.recorder = recorder
        self.archive = archive
        self.noise = noise
        self.adsb = adsb
        self.calibrator = calibrator
        self.calibrate_apply = calibrate_apply
        self._calibrated = False
        self.watchdog = watchdog or WatchdogConfig()
        self._last_data = 0.0
        self._next_restart = 0.0
        self._restart_delay = self.watchdog.restart_delay
        #: Zuletzt erkannte Ereignisse, fuer Anzeige und Auswertung.
        self.events: collections.deque[Event] = collections.deque(maxlen=500)

        self._in: queue.Queue = queue.Queue(maxsize=input_depth)
        self._out: queue.Queue = queue.Queue(maxsize=output_depth)
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self.stats = Stats()

    # -- Lebenszyklus -----------------------------------------------------
    def start(self) -> None:
        self._last_data = time.time()
        self._restart_delay = self.watchdog.restart_delay
        self._next_restart = 0.0
        if self.recorder is not None:
            self.recorder.start()
        if self.archive is not None:
            self.archive.start()
        if self.adsb is not None:
            self.adsb.source.start()
        self._stop.clear()
        self._worker = threading.Thread(target=self._run, name="dsp",
                                        daemon=True)
        self._worker.start()
        self.source.start(self._on_samples)

    def stop(self) -> None:
        self.source.stop()
        self._stop.set()
        if self._worker is not None:
            self._worker.join(timeout=3.0)
            self._worker = None
        # noch offene Spuren abschliessen und faellige Ereignisse schreiben
        if self.detector is not None:
            for event in self.detector.flush():
                self._handle_event(event)
        if self.recorder is not None:
            written = self.recorder.close()
            with self._lock:
                self.stats.events_written += len(written)
        if self.archive is not None:
            self.archive.close()
        if self.noise is not None:
            self.noise.close()
        if self.adsb is not None:
            self.adsb.source.stop()

    # -- Datenfluss -------------------------------------------------------
    def _on_samples(self, samples: np.ndarray, timestamp: float) -> None:
        """Wird aus dem Quellen-Thread gerufen - nicht blockieren."""
        self._last_data = time.time()
        with self._lock:
            self.stats.blocks_in += 1
        try:
            self._in.put_nowait((samples, timestamp))
        except queue.Full:
            try:                      # aeltesten Block opfern
                self._in.get_nowait()
                self._in.put_nowait((samples, timestamp))
            except (queue.Empty, queue.Full):
                pass
            with self._lock:
                self.stats.blocks_dropped += 1

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                samples, timestamp = self._in.get(timeout=0.2)
            except queue.Empty:
                self._check_stall()
                continue
            self._check_stall()
            t_start = time.perf_counter()
            try:
                baseband = self.ddc.process(samples)
                if len(baseband) == 0:
                    continue
                # Zeitstempel des ersten dezimierten Samples
                frames = self.spectrograph.feed(baseband, timestamp)
            except Exception as exc:  # pragma: no cover
                with self._lock:
                    self.stats.last_error = repr(exc)
                continue
            elapsed = time.perf_counter() - t_start
            block_time = len(samples) / self.source.sample_rate
            if self.recorder is not None:
                self.recorder.push_iq(baseband, timestamp)
            for frame in frames:
                self._analyse(frame)
                self._publish(frame)
            with self._lock:
                self.stats.load = 0.9 * self.stats.load + 0.1 * (
                    elapsed / max(block_time, 1e-6))

    def _analyse(self, frame: SpectrumFrame) -> None:
        """Detektor und Aufzeichnung bekommen jede Zeile - ohne Verwerfen."""
        if self.archive is not None:
            self.archive.push(frame)
        if self.recorder is not None:
            self.recorder.push_frame(frame)
        if self.noise is not None:
            sample = self.noise.feed(frame.timestamp, frame.power_db)
            if sample is not None:
                with self._lock:
                    self.stats.noise_floor_db = sample.floor_db
                    self.stats.noise_impulses = sample.impulses
        if self.detector is not None:
            for event in self.detector.feed(frame):
                self._handle_event(event)
        if self.recorder is not None:
            written = self.recorder.tick(frame.timestamp)
            if written:
                with self._lock:
                    self.stats.events_written += len(written)

    def _handle_event(self, event: Event) -> None:
        if self.adsb is not None:
            # Ein bekanntes Flugzeug an der passenden Stelle schlaegt jede
            # Heuristik - die Frequenz laesst sich ja ausrechnen.
            match = self.adsb.match(event)
            if match is not None:
                event.kind = "aircraft"
                event.aircraft = match.label
                with self._lock:
                    self.stats.aircraft_matched += 1
                if self.calibrator is not None:
                    middle = (match.predicted_lo + match.predicted_hi) / 2.0
                    self.calibrator.add(event.peak_time, event.peak_freq,
                                        middle, match.label)
                    self._maybe_calibrate()
        with self._lock:
            self.stats.events_total += 1
            self.events.append(event)
        if self.recorder is not None:
            self.recorder.submit(event)

    def _maybe_calibrate(self) -> None:
        """Geschaetzten Oszillatorfehler anwenden, sobald er belastbar ist."""
        if self._calibrated or not self.calibrate_apply:
            return
        if self.calibrator is None or not self.calibrator.ready:
            return
        offset = self.calibrator.offset_hz
        if offset is None:
            return
        # Der Mischer laeuft phasenkontinuierlich weiter - die Korrektur
        # erzeugt also keinen Sprung, nur eine andere Ablage.
        self.ddc.nco.freq = self.ddc.nco.freq - offset
        self._calibrated = True
        with self._lock:
            self.stats.lo_offset_hz = offset
        self._note((f"Oscillator error {offset:+.1f} Hz "
                   f"({self.calibrator.ppm:+.3f} ppm) corrected"))

    def recent_events(self, since: float = 0.0) -> list[Event]:
        with self._lock:
            return [e for e in self.events if e.t_end >= since]

    # -- Ueberwachung -----------------------------------------------------
    def _check_stall(self) -> None:
        """Liefert die Quelle noch?  Sonst Alarm und Neustartversuch.

        Ein stehengebliebener Empfaenger meldet keinen Fehler - der Prozess
        lebt, es kommt nur nichts mehr.  Ohne diese Pruefung laeuft der
        Scanner die ganze Nacht weiter und zeichnet nichts auf.
        """
        if not self.watchdog.enabled:
            return
        now = time.time()
        age = now - self._last_data
        with self._lock:
            self.stats.data_age = age
            was_stalled = self.stats.stalled
            self.stats.stalled = age > self.watchdog.stall_timeout
            stalled = self.stats.stalled
        if not stalled:
            if was_stalled:
                self._note(("Source delivers again (after a pause of "
                           f"{age:.1f} s)"))
                self._restart_delay = self.watchdog.restart_delay
            return
        if was_stalled is False:
            self._note(f"Source has delivered nothing for {age:.1f} s")
            self._next_restart = now + self._restart_delay
        if not self.watchdog.auto_restart or now < self._next_restart:
            return
        self._restart_source()

    def _restart_source(self) -> None:
        self._note("Restarting the source")
        try:
            self.source.stop()
            self.source.start(self._on_samples)
        except Exception as exc:                      # pragma: no cover
            self._note(f"Restart failed: {exc!r}")
        else:
            self._last_data = time.time()
        with self._lock:
            self.stats.restarts += 1
        self._restart_delay = min(self._restart_delay * 2.0,
                                  self.watchdog.max_restart_delay)
        self._next_restart = time.time() + self._restart_delay

    def _note(self, message: str) -> None:
        with self._lock:
            self.stats.last_error = message
        print(f"[watchdog] {message}", flush=True)

    def _publish(self, frame: SpectrumFrame) -> None:
        noise = float(np.median(frame.power_db))
        peak = float(np.max(frame.power_db))
        with self._lock:
            self.stats.frames_out += 1
            self.stats.noise_db = (0.98 * self.stats.noise_db + 0.02 * noise
                                   if self.stats.frames_out > 1 else noise)
            self.stats.peak_snr_db = peak - self.stats.noise_db
        try:
            self._out.put_nowait(frame)
        except queue.Full:
            try:
                self._out.get_nowait()
                self._out.put_nowait(frame)
            except (queue.Empty, queue.Full):
                pass
            with self._lock:
                self.stats.frames_dropped += 1

    def drain(self, limit: int = 256) -> list[SpectrumFrame]:
        """Alle fertigen Zeilen abholen (fuer die GUI)."""
        out: list[SpectrumFrame] = []
        for _ in range(limit):
            try:
                out.append(self._out.get_nowait())
            except queue.Empty:
                break
        return out

    def get_stats(self) -> Stats:
        with self._lock:
            return self.stats.snapshot()

    def describe(self) -> str:
        return ((f"{self.source.describe()} -> /{self.decim_factor} = "
                f"{self.sample_rate/1e3:.3f} kS/s | "
                f"nfft={self.cfg.nfft} "
                f"({self.spectrograph.bin_width:.2f} Hz/bin) | "
                f"{self.sample_rate/self.cfg.hop:.1f} rows/s"))

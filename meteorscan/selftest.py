"""Numerical self-tests of the signal chain (no GUI, no hardware)."""
from __future__ import annotations

import base64
import io
import json
import os
import time
from pathlib import Path

import numpy as np

from .config import Config, SimConfig
from .detect.detector import Detector
from .dsp.decimator import Ddc, PolyphaseDecimator
from .dsp.pipeline import Pipeline
from .dsp.spectrogram import Spectrograph
from .sources.base import Source
from .sources.simulator import SimulatorSource


def _raises(fn, kind: type[BaseException]) -> bool:
    """Does the call raise the expected error?"""
    try:
        fn()
    except kind:
        return True
    except BaseException:
        return False
    return False


def _check(label: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'OK ' if ok else 'FAIL'}] {label}" + (f"  ({detail})" if detail else ""))
    return ok


def test_decimator_block_invariance() -> bool:
    """The result must not depend on how the data is split into blocks."""
    rng = np.random.default_rng(1)
    x = (rng.normal(size=100_000) + 1j * rng.normal(size=100_000)).astype(np.complex64)

    ref = PolyphaseDecimator(200, 8).process(x)
    chunked = PolyphaseDecimator(200, 8)
    parts = []
    pos = 0
    for size in rng.integers(1_000, 9_000, size=40):
        if pos >= len(x):
            break
        parts.append(chunked.process(x[pos:pos + int(size)]))
        pos += int(size)
    got = np.concatenate(parts)
    n = min(len(ref), len(got))
    err = float(np.max(np.abs(ref[:n] - got[:n]))) if n else 1.0
    return _check("Dezimator ist blockgroessen-unabhaengig", err < 1e-6,
                  f"max. Abweichung {err:.2e}, {n} Samples")


def test_ddc_frequency() -> bool:
    """A tone at tune+f ends up exactly at f after the DDC."""
    fs, factor, shift = 2_400_000.0, 200, 2_000.0
    tone = 137.0            # Hz relative to the wanted signal
    n = 2_400_000           # 1 s -> 1 Hz resolution in the evaluation
    t = np.arange(n) / fs
    x = np.exp(2j * np.pi * (shift + tone) * t).astype(np.complex64)

    ddc = Ddc(fs, shift, factor, 8)
    out = np.concatenate([ddc.process(x[i:i + 24_000]) for i in range(0, n, 24_000)])
    out = out[200:]         # skip the settling of the filter
    spec = np.fft.fftshift(np.abs(np.fft.fft(out * np.hanning(len(out)))))
    freqs = np.fft.fftshift(np.fft.fftfreq(len(out), factor / fs))
    peak = freqs[int(np.argmax(spec))]
    return _check("DDC bildet Ton auf richtige Ablage ab", abs(peak - tone) < 1.5,
                  f"erwartet {tone:.1f} Hz, gemessen {peak:.2f} Hz")


def test_pipeline_live(seconds: float = 6.0) -> bool:
    """Let the chain run with the simulator and count rows."""
    cfg = Config()
    cfg.sim.seed = 42
    cfg.sim.meteor_rate = 240.0          # a lot of traffic, so that something is sure to come
    source = SimulatorSource(cfg.sim)
    pipe = Pipeline(source, cfg.dsp, shift=0.0)
    print(f"  {pipe.describe()}")
    pipe.start()

    frames = []
    deadline = time.time() + seconds
    while time.time() < deadline:
        frames.extend(pipe.drain())
        time.sleep(0.05)
    frames.extend(pipe.drain())
    pipe.stop()

    st = pipe.get_stats()
    # The first row can come only once a full FFT window is in the buffer -
    # for short measurements that is a noticeable share.
    fill = cfg.dsp.nfft / pipe.sample_rate
    expected = max(0.0, seconds - fill) * pipe.sample_rate / cfg.dsp.hop
    rate_ok = 0.85 * expected <= len(frames) <= 1.15 * expected + 5
    ok = _check("Zeilenrate stimmt", rate_ok,
                f"{len(frames)} Zeilen in {seconds:.0f} s, erwartet ~{expected:.0f}"
                f" (nach {fill:.2f} s Anlauf)")

    if frames:
        power = np.stack([f.power_db for f in frames])
        noise = float(np.median(power))
        snr = float(power.max() - noise)
        ok &= _check("Simulierte Meteore sind sichtbar", snr > 10.0,
                     f"staerkster Bin {snr:.1f} dB ueber Rauschen")
        span = frames[-1].timestamp - frames[0].timestamp
        ok &= _check("Zeitstempel laufen mit der Echtzeit", abs(span - seconds) < 1.5,
                     f"{span:.2f} s ueber {seconds:.0f} s Messdauer")
    ok &= _check("Keine Ueberlast", st.load < 0.8 and st.blocks_dropped == 0,
                 f"Last {st.load*100:.0f} %, {st.blocks_dropped} verworfene Bloecke")
    return ok


def test_detector(minutes: float = 3.0) -> bool:
    """Detector against known reference events from the simulator."""
    cfg = Config()
    sim = SimulatorSource(SimConfig(seed=17, meteor_rate=20.0, aircraft_rate=1.0))
    ddc = Ddc(sim.sample_rate, 0.0,
              int(round(sim.sample_rate / cfg.dsp.decim_rate)),
              cfg.dsp.taps_per_phase)
    sp = Spectrograph(cfg.dsp.decim_rate, cfg.dsp.nfft, cfg.dsp.hop,
                      cfg.dsp.display_bw)
    det = Detector(sp.freqs, cfg.dsp.decim_rate / cfg.dsp.hop, cfg.detect)

    events = []
    for block, ts in sim.generate(minutes * 60.0):
        for frame in sp.feed(ddc.process(block), ts):
            events += det.feed(frame)
    events += det.flush()

    warm = 10.0
    # For matching, ALL generated events count - including aircraft.  They
    # are recognized correctly and must not count as false alarms; but they
    # stay out of the hit rate.
    truth = []
    for ev in sim.log:
        if ev.kind == "aircraft":
            lo, hi = -abs(ev.f0) - 25.0, abs(ev.f0) + 25.0
        elif ev.kind == "head":
            lo, hi = min(ev.f0, ev.f1) - 20.0, max(ev.f0, ev.f1) + 20.0
        else:
            lo, hi = ev.f0 - 25.0, ev.f0 + 25.0
        scored = ev.kind != "aircraft" and ev.t0 >= warm
        truth.append((ev.t0, ev.t0 + ev.duration, lo, hi, ev.snr_db - 1.65,
                      scored))

    hits = [0] * len(truth)
    false_alarms = 0
    for ev in events:
        if ev.t_end < warm:
            continue
        matched = False
        for i, (t0, t1, lo, hi, _, _s) in enumerate(truth):
            if ev.t_end < t0 - 0.7 or ev.t_start > t1 + 0.7:
                continue
            if lo <= ev.peak_freq <= hi:
                hits[i] += 1
                matched = True
        false_alarms += not matched

    strong = [i for i, t in enumerate(truth) if t[5] and t[4] >= 30.0]
    mid = [i for i, t in enumerate(truth) if t[5] and 20.0 <= t[4] < 30.0]
    recall_strong = sum(1 for i in strong if hits[i]) / max(len(strong), 1)
    recall_mid = sum(1 for i in mid if hits[i]) / max(len(mid), 1)
    per_hour = false_alarms / (minutes / 60.0)

    ok = _check("Detektor findet starke Ereignisse", recall_strong >= 0.90,
                f"{recall_strong*100:.0f} % von {len(strong)} ueber 30 dB")
    ok &= _check("Detektor findet mittlere Ereignisse", recall_mid >= 0.75,
                 f"{recall_mid*100:.0f} % von {len(mid)} zwischen 20 und 30 dB")
    ok &= _check("Kaum Fehlalarme", per_hour <= 20.0,
                 f"{per_hour:.0f} je Stunde auf {minutes:.0f} min gemessen")
    return ok


def test_recorder() -> bool:
    """Write an event completely and read it back."""
    import sqlite3
    import tempfile

    from .config import RecordConfig
    from .detect.detector import Event
    from .record.recorder import Recorder

    fs, row_rate = 12000.0, 11.72
    freqs = np.linspace(-600.0, 600.0, 400)
    with tempfile.TemporaryDirectory() as tmp:
        cfg = RecordConfig(directory=tmp, pre_roll=2.0, post_roll=1.0)
        rec = Recorder(cfg, fs, freqs, row_rate,
                       meta={"signal_freq": 143_050_000.0})
        rec.start()
        t0 = 1_700_000_000.0
        rng = np.random.default_rng(0)
        for k in range(120):                      # a good 10 s in stock
            n = int(fs / 12)
            rec.push_iq((rng.normal(size=n) + 1j * rng.normal(size=n)
                         ).astype(np.complex64), t0 + k * n / fs)
        for k in range(int(row_rate * 10)):
            rec.push_frame(type("F", (), {
                "timestamp": t0 + k / row_rate,
                "power_db": rng.normal(-100.0, 2.0, len(freqs)).astype(np.float32),
            })())
        event = Event(t_start=t0 + 5.0, t_end=t0 + 5.5, peak_snr_db=25.0,
                      peak_freq=-42.0, peak_time=t0 + 5.2, f_min=-45.0,
                      f_max=-40.0, doppler_slope=-12.0, bandwidth_hz=8.0,
                      n_frames=6, kind="underdense",
                      trace=[(t0 + 5.0, -42.0, 25.0)])
        rec.submit(event)
        # Rejected events: only key figures in ``rejected``, no folder
        from dataclasses import replace as _replace
        rec.submit(_replace(event, kind="carrier", t_start=t0 + 6.0,
                            t_end=t0 + 9.0))
        rec.submit(_replace(event, kind="underdense", peak_snr_db=11.0,
                            t_start=t0 + 7.0, t_end=t0 + 7.3))
        rec.tick(t0 + 9.9)
        rec.close()

        folders = [p for p in Path(tmp).rglob("meta.json")]
        ok = _check("Ereignisordner geschrieben", len(folders) == 1,
                    f"{len(folders)} gefunden, {rec.written} Dateisaetze")
        if folders:
            base = folders[0].parent
            names = sorted(p.name for p in base.iterdir())
            ok &= _check("Alle Bestandteile vorhanden",
                         {"spectro.png", "audio.wav", "iq.npz", "meta.json",
                          "trace.npz"} <= set(names), ", ".join(names))
            meta = json.loads((base / "meta.json").read_text())
            ok &= _check("Vorlauf ist im Ausschnitt",
                         meta["iq_t0"] <= event.t_start - 1.9,
                         f"IQ beginnt {event.t_start - meta['iq_t0']:.2f} s "
                         f"vor dem Ereignis")
        db = sqlite3.connect(Path(tmp) / "events.db")
        rows = db.execute("SELECT kind, peak_snr_db FROM events").fetchall()
        db.close()
        ok &= _check("Datenbankeintrag angelegt", len(rows) == 1, str(rows))
        db = sqlite3.connect(Path(tmp) / "events.db")
        gone = db.execute("SELECT kind, reason FROM rejected ORDER BY t_start"
                          ).fetchall()
        db.close()
        ok &= _check("Aussortiertes steht als Kennzahl in rejected",
                     gone == [("carrier", "class"), ("underdense", "snr")]
                     and len(folders) == 1, str(gone))

        # A flood of interfering carriers must not fill the memory: the
        # buffer is bounded, the oldest drop out.
        from .record.recorder import REJECTED_BACKLOG
        cfg2 = RecordConfig(directory=str(Path(tmp) / "flut"))
        flood = Recorder(cfg2, fs, freqs, row_rate)
        for k in range(REJECTED_BACKLOG + 500):
            flood.submit(_replace(event, kind="carrier", t_start=t0 + k))
        flood.start()
        flood.close()
        ok &= _check("Flut von Verworfenem bleibt begrenzt",
                     flood.rejected_logged == REJECTED_BACKLOG
                     and not flood.errors,
                     f"{flood.rejected_logged} von {REJECTED_BACKLOG + 500} "
                     "eingetragen")
        cfg3 = RecordConfig(directory=str(Path(tmp) / "aus"),
                            log_skipped=False)
        quiet = Recorder(cfg3, fs, freqs, row_rate)
        quiet.start()
        quiet.submit(_replace(event, kind="carrier"))
        quiet.close()
        ok &= _check("log_skipped = false schreibt nichts",
                     quiet.rejected_logged == 0 and quiet.skipped == 1)
    return ok


def test_archive() -> bool:
    """Write an archive, read it back and compare."""
    import tempfile

    from .archive.reader import ArchiveReader, find_archives
    from .archive.writer import ArchiveWriter
    from .dsp.spectrogram import SpectrumFrame

    freqs = np.linspace(-600.0, 600.0, 819)
    row_rate = 11.72
    rng = np.random.default_rng(3)
    original = []
    t0 = 1_700_000_000.0
    with tempfile.TemporaryDirectory() as tmp:
        writer = ArchiveWriter(tmp, freqs, row_rate, meta={"quelle": "test"})
        writer.start()
        for k in range(600):
            power = rng.normal(-100.0, 4.0, len(freqs)).astype(np.float32)
            frame = SpectrumFrame(power, t0 + k / row_rate, freqs)
            original.append(frame)
            writer.push(frame)
        writer.close()

        paths = find_archives(tmp)
        ok = _check("Archivdatei angelegt", len(paths) == 1,
                    f"{len(paths)} Datei(en), {writer.dropped} Zeilen verworfen")
        if not paths:
            return False
        reader = ArchiveReader(paths[0])
        ok &= _check("Zeilenzahl stimmt", reader.rows == len(original),
                     f"{reader.rows} von {len(original)}")
        times, power = reader.spectrogram()
        dt = float(np.max(np.abs(times - np.array([f.timestamp for f in original]))))
        ok &= _check("Zeitstempel unveraendert", dt == 0.0,
                     f"groesste Abweichung {dt:.2e} s")
        ref = np.stack([f.power_db for f in original])
        err = float(np.max(np.abs(power - ref)))
        ok &= _check("Pegel innerhalb der Quantisierung", err <= 0.25 + 1e-6,
                     f"groesster Fehler {err:.3f} dB bei 0.5 dB Stufung")
        per_day = reader.dtype.itemsize * row_rate * 86400 / 1e6
        ok &= _check("Platzbedarf wie erwartet", 700 <= per_day <= 900,
                     f"{per_day:.0f} MB je Tag Dauerbetrieb")

    # The reference level has to cover the whole realistic range: from the
    # noise floor of a sensitive receiver to an overloading signal.  Values
    # cut off at the top would be destroyed measurement data.
    from .archive.format import DEFAULT_OFFSET_DB, encode
    extremes = np.array([-140.0, -110.0, -95.0, -60.0, -40.0, -35.0],
                        dtype=np.float32)
    _, low, high = encode(extremes, DEFAULT_OFFSET_DB)
    ok &= _check("Bezugspegel fasst den ganzen Bereich",
                 low == 0 and high == 0,
                 f"-140..-35 dB, {low} unten und {high} oben abgeschnitten")
    return ok


class _StallingSource(Source):
    """Source that silently stops delivering after a short time.

    Exactly the behavior of a hanging RTL-SDR: the thread is alive, there is
    just nothing coming any more - no error, no abort.
    """
    name = "stalling"

    def __init__(self, sample_rate: float = 12_000.0, alive: float = 2.0) -> None:
        super().__init__(sample_rate)
        self.alive = alive
        self.starts = 0

    def _run(self) -> None:
        self.starts += 1
        began = time.time()
        n = int(self.sample_rate * 0.1)
        rng = np.random.default_rng(0)
        while not self._stop.is_set():
            if time.time() - began < self.alive:
                block = (rng.normal(0, 0.01, n)
                         + 1j * rng.normal(0, 0.01, n)).astype(np.complex64)
                self.emit(block, time.time() - 0.1)
            self._stop.wait(0.1)


def test_archive_rotation() -> bool:
    """Change of hour: does the writer split cleanly and without loss?"""
    import tempfile
    from datetime import datetime, timezone

    from .archive.reader import ArchiveReader, find_archives
    from .archive.writer import ArchiveWriter
    from .dsp.spectrogram import SpectrumFrame

    freqs = np.linspace(-600.0, 600.0, 819)
    row_rate = 11.72
    row = np.full(len(freqs), -95.0, dtype=np.float32)
    # Three minutes around midnight - change of hour and day in one
    start = datetime(2026, 8, 21, 23, 58, 30, tzinfo=timezone.utc).timestamp()
    total = int(180 * row_rate)

    with tempfile.TemporaryDirectory() as tmp:
        writer = ArchiveWriter(tmp, freqs, row_rate)
        writer.start()
        for k in range(total):
            writer.push(SpectrumFrame(row, start + k / row_rate, freqs))
            # Three minutes arrive here within milliseconds.  Wait for the
            # writer thread instead of trusting a fixed pause, otherwise a
            # slow computer drops rows that it never would in real time.
            while writer._queue.qsize() > 512:
                time.sleep(0.002)
        writer.close()

        paths = find_archives(tmp)
        ok = _check("Stundenwechsel legt eine neue Datei an", len(paths) == 2,
                    ", ".join(p.parent.name + "/" + p.name for p in paths))
        written = sum(ArchiveReader(p).rows for p in paths)
        ok &= _check("Beim Wechsel geht keine Zeile verloren",
                     written == total and writer.dropped == 0,
                     f"{written} von {total} geschrieben, "
                     f"{writer.dropped} verworfen")
        if len(paths) == 2:
            first, second = (ArchiveReader(p) for p in paths)
            t_first, _ = first.spectrogram()
            t_second, _ = second.spectrogram()
            boundary = datetime(2026, 8, 22, 0, 0, tzinfo=timezone.utc).timestamp()
            ok &= _check("Trennung liegt genau auf der vollen Stunde",
                         t_first[-1] < boundary <= t_second[0],
                         f"{t_second[0] - boundary:.3f} s nach Mitternacht")
            ok &= _check("Tageswechsel legt ein neues Verzeichnis an",
                         paths[0].parent.name != paths[1].parent.name,
                         f"{paths[0].parent.name} -> {paths[1].parent.name}")
    return ok


def test_archive_conflict() -> bool:
    """Two recordings must not share the same file."""
    import json
    import tempfile
    from datetime import datetime, timezone

    from .archive.format import (read_sidecar, record_dtype,
                                 sidecar_path)
    from .archive.writer import ArchiveConflict, ArchiveWriter
    from .dsp.spectrogram import SpectrumFrame

    freqs = np.linspace(-600.0, 600.0, 64)
    rate = 10.0
    t0 = datetime(2026, 5, 9, 12, 0, tzinfo=timezone.utc).timestamp()

    def schreiben(root, meta, n=20, freqs=freqs, start=t0):
        w = ArchiveWriter(root, freqs, rate, meta=meta, flush_rows=4)
        w.start()
        for i in range(n):
            w.push(SpectrumFrame(
                np.full(len(freqs), -90.0, dtype=np.float32),
                start + i / rate, freqs))
        w.close()
        return w

    def zeilen(root) -> int:
        """Rows in the file - from the real record length, not estimated."""
        binaer = sorted(Path(root).rglob("*.bin"))
        if not binaer:
            return 0
        meta = read_sidecar(binaer[0])
        return binaer[0].stat().st_size // record_dtype(
            int(meta["bins"])).itemsize

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "a"
        graves = {"signal_freq": 143_050_000.0}
        brams = {"signal_freq": 49_970_000.0}

        erst = schreiben(root, graves)
        ok = _check("Die erste Aufnahme schreibt normal",
                    not erst.disabled and erst.rows == 20 and zeilen(root) == 20,
                    f"{erst.rows} Zeilen")

        # Restart of the same instance: must append, not raise the alarm.
        wieder = schreiben(root, graves)
        ok &= _check("Ein Neustart haengt an, ohne anzuschlagen",
                     not wieder.disabled and zeilen(root) == 40,
                     f"{zeilen(root)} Zeilen in einer Datei nach zwei Laeufen")

        # Different beacon, same file: this is the case that used to pass
        # silently.  Measured at the time were 398 instead of 198 rows.
        fremd = schreiben(root, brams)
        ok &= _check("Eine andere Frequenz wird abgewiesen",
                     fremd.disabled and zeilen(root) == 40,
                     f"Archiv abgeschaltet, Datei bleibt bei "
                     f"{zeilen(root)} Zeilen - nichts vermischt")
        ok &= _check("Und zwar sofort, nicht erst nach fuenf Fehlern",
                     fremd.errors == 1 and fremd.max_errors == 5
                     and isinstance(fremd.last_error, str)
                     and "ArchiveConflict" in fremd.last_error,
                     "eine volle Platte gibt sich nach fuenf Versuchen, "
                     "das hier gaebe sich nie")
        ok &= _check("Die Meldung nennt den Grund und den Ausweg",
                     "signal_freq" in fremd.last_error
                     and "its own" in fremd.last_error,
                     "Feld, beide Werte und der Hinweis auf getrennte "
                     "Verzeichnisse")
        ok &= _check("Der Beipackzettel bleibt der der echten Daten",
                     read_sidecar(sorted(root.rglob("*.bin"))[0])["signal_freq"]
                     == 143_050_000.0,
                     "frueher gewann, wer zuletzt schrieb")

        # A changed row length is a break as well - it simply makes the file
        # unreadable from there on.
        schmal = schreiben(root, graves, freqs=np.linspace(-300.0, 300.0, 32))
        ok &= _check("Auch eine andere Zeilenlaenge wird abgewiesen",
                     schmal.disabled and zeilen(root) == 40,
                     "bins 64 gegen 32")

    with tempfile.TemporaryDirectory() as tmp:
        # An old archive does not know signal_freq yet.  What is missing
        # there cannot be refuted - no false alarm.
        root = Path(tmp) / "alt"
        schreiben(root, {})
        pfad = sorted(root.rglob("*.bin"))[0]
        daten = json.loads(sidecar_path(pfad).read_text())
        daten.pop("signal_freq", None)
        sidecar_path(pfad).write_text(json.dumps(daten))
        spaet = schreiben(root, graves)
        ok &= _check("Ein altes Archiv ohne Frequenzangabe loest nichts aus",
                     not spaet.disabled and zeilen(root) == 40,
                     "was nicht dasteht, laesst sich nicht widerlegen")
    return ok


def test_archive_failure() -> bool:
    """What happens if the disk is full or the target cannot be written?"""
    import tempfile

    from .archive.writer import ArchiveWriter
    from .dsp.spectrogram import SpectrumFrame

    freqs = np.linspace(-600.0, 600.0, 200)
    row = np.full(len(freqs), -95.0, dtype=np.float32)
    with tempfile.TemporaryDirectory() as tmp:
        # Create a file where the archive needs its directory - that makes
        # every attempt to open it fail for good.
        blocker = Path(tmp) / "archiv"
        blocker.write_text("belegt")

        writer = ArchiveWriter(blocker, freqs, 11.72)
        writer.start()
        now = 1_700_000_000.0
        for k in range(400):
            writer.push(SpectrumFrame(row, now + k / 11.72, freqs))
            if k % 32 == 31:
                time.sleep(0.02)
        alive = writer._thread is not None and writer._thread.is_alive()
        ok = _check("Schreib-Thread ueberlebt den Fehler", alive,
                    f"{writer.errors} Fehler aufgezeichnet")
        ok &= _check("Fehler wird festgehalten und gemeldet",
                     writer.errors > 0 and writer.last_error != "",
                     writer.last_error[:60])
        ok &= _check("Nach wiederholten Fehlern wird das Archiv aufgegeben",
                     writer.disabled,
                     f"nach {writer.errors} Fehlern, {writer.dropped} Zeilen "
                     f"verworfen - der Scanner laeuft weiter")
        ok &= _check("Keine Zeile wird als geschrieben gezaehlt",
                     writer.rows == 0, f"rows={writer.rows}")
        writer.close()
        ok &= _check("Beenden bleibt trotzdem sauber",
                     writer._thread is None)
    return ok


def test_watchdog() -> bool:
    """Does the scanner notice when the receiver stalls?"""
    from .config import WatchdogConfig

    cfg = Config()
    watchdog = WatchdogConfig(stall_timeout=1.0, restart_delay=1.0)
    source = _StallingSource(alive=2.0)
    pipe = Pipeline(source, cfg.dsp, shift=0.0, watchdog=watchdog)
    pipe.start()

    saw_stall = False
    deadline = time.time() + 8.0
    while time.time() < deadline:
        st = pipe.get_stats()
        saw_stall |= st.stalled
        if st.restarts >= 1 and source.starts >= 2:
            break
        time.sleep(0.1)
    st = pipe.get_stats()
    pipe.stop()

    ok = _check("Aussetzer wird erkannt", saw_stall,
                f"gemeldetes Datenalter {st.data_age:.1f} s")
    ok &= _check("Quelle wird neu gestartet", st.restarts >= 1,
                 f"{st.restarts} Neustart(s), Quelle {source.starts}x angelaufen")
    ok &= _check("Neustart greift wirklich", source.starts >= 2,
                 f"{source.starts} Laeufe der Quelle")
    return ok


def test_plot3d() -> bool:
    """Spatial view: section, reduction, image."""
    import tempfile

    from .archive.writer import ArchiveWriter
    from .dsp.spectrogram import SpectrumFrame
    from .report.plot3d import _shrink_max, render, window

    # The core: a single narrow peak must not disappear when reduced.
    # Averaged, it does exactly that.
    a = np.full((4, 64), -5.0)
    a[2, 33] = 25.0
    kleiner = _shrink_max(a, 8, axis=1)
    gemittelt = a.reshape(4, 8, 8).mean(axis=2)
    ok = _check("Gipfel ueberlebt das Verkleinern",
                abs(kleiner.max() - 25.0) < 1e-6,
                f"{kleiner.max():.1f} dB von 25.0 dB erhalten")
    ok &= _check("gemittelt waere er weg",
                 gemittelt.max() < 0.0,
                 f"Mittelwert liesse nur {gemittelt.max():.1f} dB uebrig")
    ok &= _check("Die Achse wird wirklich kuerzer",
                 kleiner.shape == (4, 8), f"{kleiner.shape}")
    # An axis that is already short stays untouched
    ok &= _check("Kurze Achsen bleiben unveraendert",
                 _shrink_max(a, 999, axis=1).shape == (4, 64))

    freqs = np.linspace(-600.0, 600.0, 819)
    row_rate = 11.72
    rng = np.random.default_rng(9)
    t0 = 1_700_000_000.0
    peak_bin, peak_row = 500, 300
    # A second event of realistic length: at 11.72 rows/s, 11 rows are just
    # under a second - and thus about a quarter of a cropped window of four
    # seconds.  Exactly that matters further below; an event of a single row
    # would miss the effect this is about.
    long_bin, long_rows = 200, range(500, 511)
    with tempfile.TemporaryDirectory() as tmp:
        writer = ArchiveWriter(tmp, freqs, row_rate, meta={"quelle": "test"})
        writer.start()
        for k in range(700):
            power = (10.0 * np.log10(rng.exponential(1.0, len(freqs)))
                     - 95.0).astype(np.float32)
            if k == peak_row:
                power[peak_bin] += 30.0
            if k in long_rows:
                power[long_bin] += 30.0
            writer.push(SpectrumFrame(power, t0 + k / row_rate, freqs))
        writer.close()

        centre = t0 + peak_row / row_rate
        times, power, got_freqs = window(tmp, centre, 20.0)
        span = times[-1] - times[0]
        ok &= _check("Ausschnitt hat die verlangte Laenge",
                     abs(span - 20.0) < 0.3, f"{span:.1f} s, {len(times)} Zeilen")
        ok &= _check("Ausschnitt liegt um das Ereignis",
                     times[0] < centre < times[-1],
                     "Ereignis liegt im Fenster")
        ok &= _check("Volles Band im Ausschnitt", len(got_freqs) == 819,
                     f"{len(got_freqs)} Bins")

        # With a band limit the window gets narrower
        _, _, schmal = window(tmp, centre, 20.0, bw=200.0)
        ok &= _check("Bandbegrenzung wirkt", len(schmal) < 200,
                     f"{len(schmal)} statt {len(got_freqs)} Bins")

        out = render(Path(tmp) / "drei.png", times, power, got_freqs,
                     title="Test", mark=(float(freqs[peak_bin]), 0.0),
                     t_zero=centre)
        ok &= _check("Bild geschrieben",
                     out.exists() and out.stat().st_size > 20_000,
                     f"{out.stat().st_size/1024:.0f} kB")

        # Light and dark background: the corner of the image tells which
        dunkel = render(Path(tmp) / "dunkel.png", times, power, got_freqs,
                        title="Test", t_zero=centre, dark=True)
        from PIL import Image
        with Image.open(out) as im:
            hell_ecke = im.convert("RGB").getpixel((3, 3))
        with Image.open(dunkel) as im:
            dunkel_ecke = im.convert("RGB").getpixel((3, 3))
        ok &= _check("Heller Grund ist weiss", min(hell_ecke) > 240,
                     f"RGB {hell_ecke}")
        ok &= _check("Dunkler Grund ist schwarz", max(dunkel_ecke) < 15,
                     f"RGB {dunkel_ecke}")

        # Outside the archive there must be a clear refusal
        try:
            window(tmp, t0 - 10_000.0, 20.0)
            ok &= _check("Zeitpunkt ausserhalb des Archivs wird abgelehnt", False)
        except LookupError:
            ok &= _check("Zeitpunkt ausserhalb des Archivs wird abgelehnt", True)

        # -- Cropping to the event
        # ------------------------------------------
        from .report.plot3d import MIN_BW, MIN_SPAN, fit, noise_floor

        peak_hz = float(freqs[peak_bin])
        # A narrow band around 0 Hz would have swallowed the peak at +433
        # Hz. That was exactly the bug before the window could follow.
        _, mittig, _ = window(tmp, centre, 20.0, bw=200.0)
        _, versetzt, versetzt_freqs = window(tmp, centre, 20.0, bw=200.0,
                                             f_center=peak_hz)
        # Measured is the distance to its own median, not the raw level:
        # otherwise one would compare two absolute numbers that are close
        # together even if the peak is missing.
        ueber_mittig = float(mittig.max() - np.median(mittig))
        ueber_versetzt = float(versetzt.max() - np.median(versetzt))
        ok &= _check("schmales Band wandert zum Ereignis",
                     ueber_versetzt > 25.0 and ueber_mittig < 20.0
                     and versetzt_freqs[0] < peak_hz < versetzt_freqs[-1],
                     f"um 0 Hz nur {ueber_mittig:.1f} dB ueber dem Median "
                     f"(reines Rauschen), um {peak_hz:+.0f} Hz "
                     f"{ueber_versetzt:.1f} dB")

        # Short, narrow event: the lower limits apply
        span, f_c, bw = fit(0.9, peak_hz - 6.0, peak_hz + 6.0)
        ok &= _check("kurzes Ereignis faellt auf die Untergrenzen",
                     span == MIN_SPAN and bw == MIN_BW
                     and abs(f_c - peak_hz) < 1e-6,
                     f"{span:.1f} s x {bw:.0f} Hz um {f_c:+.0f} Hz")

        # Long, wide event: the margin follows the event
        span, f_c, bw = fit(4.0, peak_hz - 100.0, peak_hz + 100.0, pad=1.0)
        ok &= _check("langes Ereignis bestimmt den Rand selbst",
                     abs(span - 12.0) < 1e-6 and abs(bw - 600.0) < 1e-6,
                     f"{span:.1f} s x {bw:.0f} Hz bei 4 s und 200 Hz "
                     f"Ausdehnung, pad 1.0")

        # -- Floor from the wide window
        # ------------------------------------- Here the true floor is the
        # same over all bins; whatever makes the estimate scatter over the
        # bins is pure estimation error.  Estimated from a short section it
        # is clearly larger - and on the surface it looks like structure.
        kurz = noise_floor(tmp, centre, 200.0, peak_hz, span=4.0)
        lang = noise_floor(tmp, centre, 200.0, peak_hz, span=55.0)
        ok &= _check("breites Fenster schaetzt den Flur ruhiger",
                     lang.std() < 0.7 * kurz.std(),
                     f"{lang.std():.2f} dB statt {kurz.std():.2f} dB Streuung "
                     f"ueber die Bins")

        # The point that matters: here the true floor is known - the noise
        # was generated at -95 dB, and the quantile correction aims at
        # exactly that. So the estimation error can be measured directly
        # instead of being suspected.  It acts in *both* directions: a bin
        # whose floor came out too low sticks out too high, one with too
        # high a floor disappears - on the surface both look like structure.
        long_hz = float(freqs[long_bin])
        long_centre = t0 + 505 / row_rate
        kurz_t, kurz_p, kurz_f = window(tmp, long_centre, 4.0, MIN_BW, long_hz)
        eigen = np.quantile(kurz_p, 0.25, axis=0) - 10.0 * np.log10(
            -np.log(1.0 - 0.25))
        breit = noise_floor(tmp, long_centre, MIN_BW, long_hz)
        wahr = -95.0
        fehler_kurz = float(np.abs(eigen - wahr).mean())
        fehler_breit = float(np.abs(breit - wahr).mean())
        ok &= _check("breiter Flur liegt naeher am wahren Wert",
                     fehler_breit < 0.6 * fehler_kurz,
                     f"{fehler_breit:.2f} dB Fehler statt {fehler_kurz:.2f} dB "
                     f"gegen die bekannten {wahr:.0f} dB")
        # The bin of the event is no special case here: its floor is not
        # raised measurably by the event although that occupies a quarter of
        # the rows - the 25 percent quantile still lies below it.
        k = int(np.abs(kurz_f - long_hz).argmin())
        ok &= _check("das Ereignis verstellt seinen eigenen Flur nicht",
                     abs(eigen[k] - wahr) < 2.0,
                     f"{eigen[k] - wahr:+.2f} dB bei "
                     f"{len(long_rows)}/{len(kurz_t)} belegten Zeilen")

        zu = render(Path(tmp) / "zu.png", kurz_t, kurz_p, kurz_f,
                    title="zugeschnitten", t_zero=long_centre, floor=breit)
        ok &= _check("Bild aus dem zugeschnittenen Fenster",
                     zu.exists() and zu.stat().st_size > 20_000,
                     f"{len(kurz_t)} Zeilen x {len(kurz_f)} Bins, "
                     f"{zu.stat().st_size/1024:.0f} kB")

        # -- Axes and scale
        # ------------------------------------------------- Does the time
        # axis really show the time?  This is tested with a pattern that
        # allows no mix-up: long in time, narrow in frequency - seen from
        # above it must stand vertically.
        probe_t = np.arange(40) / 10.0
        probe_f = np.linspace(-60.0, 60.0, 60)
        probe = np.full((40, 60), -95.0, dtype=np.float32)
        probe[5:35, 28:31] += 25.0          # 30 rows x 3 bins
        # The floor is passed, not estimated: the stripe occupies three
        # quarters of the rows and would pull up the 25 percent quantile of
        # its own bin - it would then disappear in the color scale. That is
        # exactly what the wide floor window is for in operation.
        oben = render(Path(tmp) / "achsen.png", probe_t, probe, probe_f,
                      view=(90.0, -90.0), dark=True, zoom=1.0,
                      floor=np.full(60, -95.0, dtype=np.float32))
        from PIL import Image
        a = np.array(Image.open(oben).convert("RGB")).astype(int)
        # The peak is the upper end of the color table - light yellow.  The
        # white axes drop out because of their share of blue.
        def gipfel(bild):
            b = np.array(Image.open(bild).convert("RGB")).astype(int)
            hot = (b[:, :, 0] > 200) & (b[:, :, 2] < 150)
            ys, xs = np.where(hot)
            return xs.max() - xs.min() + 1, ys.max() - ys.min() + 1

        px_breit, px_hoch = gipfel(oben)
        ok &= _check("die Zeitachse zeigt die Zeit",
                     px_hoch > 3 * px_breit,
                     f"30 Zeilen x 3 Bins erscheinen als "
                     f"{px_breit} x {px_hoch} px - senkrecht, also entlang "
                     f"der Zeit")

        # And is the scale right?  A row should be drawn as long as a bin is
        # wide.  A fixed aspect ratio met that only by chance: for an echo
        # with a Doppler span it was off by a factor of 2, and the same
        # event looked longer or wider than it is, depending on the window.
        # This is tested with a spot that is square in measurement cells -
        # with the narrow stripe above, the smoothing of the edges matters
        # too much.
        quad = np.full((40, 60), -95.0, dtype=np.float32)
        quad[10:30, 20:40] += 25.0          # 20 rows x 20 bins
        flach2 = render(Path(tmp) / "massstab.png", probe_t, quad, probe_f,
                        view=(90.0, -90.0), dark=True, zoom=1.0,
                        floor=np.full(60, -95.0, dtype=np.float32))
        qb, qh = gipfel(flach2)
        ok &= _check("eine Zeile wird so lang gezeichnet wie ein Bin breit",
                     abs(qb / qh - 1.0) < 0.12,
                     f"20 Zeilen x 20 Bins erscheinen als {qb} x {qh} px "
                     f"({qb/qh:.2f} statt 1.00)")

        from .report.plot3d import REF_ELEV, VIEW
        ok &= _check("Vorgabe blickt von schraeg oben",
                     50.0 <= VIEW[0] <= 80.0,
                     f"{VIEW[0]:.0f} Grad Hoehenwinkel")
        ok &= _check("Bezugswinkel bleibt vom Vorgabewinkel getrennt",
                     REF_ELEV != VIEW[0],
                     f"Streckung rechnet gegen {REF_ELEV:.0f} Grad, "
                     f"gezeigt wird aus {VIEW[0]:.0f} Grad")

        # Flat and steep must both give an image - and a different one.
        flach = render(Path(tmp) / "flach.png", kurz_t, kurz_p, kurz_f,
                       t_zero=long_centre, floor=breit, view=(34.0, -62.0))
        steil = render(Path(tmp) / "steil.png", kurz_t, kurz_p, kurz_f,
                       t_zero=long_centre, floor=breit, view=(75.0, -62.0))
        from PIL import Image
        with Image.open(flach) as a, Image.open(steil) as b:
            anders = a.size != b.size or np.any(
                np.array(a.convert("RGB")) != np.array(b.convert("RGB"))
                if a.size == b.size else True)
        ok &= _check("Blickwinkel wirkt", anders,
                     f"flach {Image.open(flach).size}, "
                     f"steil {Image.open(steil).size}")
    return ok


def test_heading() -> bool:
    """Direction to the transmitter - against cases that can be checked by
    hand.
    """
    from .adsb.geometry import Site, bearing_deg, great_circle_m, heading

    # Pure north-south and east-west cases can be followed without
    # calculation
    nord = bearing_deg(Site(50.0, 8.0), Site(51.0, 8.0))
    sued = bearing_deg(Site(50.0, 8.0), Site(49.0, 8.0))
    ost = bearing_deg(Site(0.0, 0.0), Site(0.0, 1.0))
    ok = _check("Kurs nach Norden ist 0 Grad", abs(nord) < 1e-6, f"{nord:.4f}")
    ok &= _check("Kurs nach Sueden ist 180 Grad", abs(sued - 180.0) < 1e-6,
                 f"{sued:.4f}")
    ok &= _check("Kurs nach Osten ist 90 Grad", abs(ost - 90.0) < 1e-6,
                 f"{ost:.4f}")
    # One degree of latitude is about 111.2 km
    d = great_circle_m(Site(50.0, 8.0), Site(51.0, 8.0))
    ok &= _check("Ein Grad Breite sind rund 111 km",
                 abs(d / 1000.0 - 111.2) < 0.5, f"{d/1000.0:.1f} km")

    # Duesseldorf -> GRAVES: against the published transmitter coordinates
    h = heading(Site(51.23, 6.79), Site(47.3480, 5.5151))
    ok &= _check("GRAVES liegt suedsuedwestlich",
                 190.0 < h.azimuth < 195.0 and h.compass == "SSW",
                 f"{h.azimuth:.1f} Grad ({h.compass})")
    ok &= _check("Entfernung stimmt", 435.0 < h.distance_km < 447.0,
                 f"{h.distance_km:.0f} km")
    # Scattering point: 100 km up, halfway along, with earth curvature
    ok &= _check("Hoehenwinkel zum Streupunkt ist plausibel",
                 20.0 < h.elevation < 27.0,
                 f"{h.elevation:.1f} Grad bei {h.height_km:.0f} km Hoehe")
    # Without curvature the angle would be clearly larger - this is the test
    # that it is calculated at all
    import math
    flach = math.degrees(math.atan2(100.0, h.distance_km / 2.0))
    ok &= _check("Erdkruemmung wird beruecksichtigt",
                 flach - h.elevation > 1.0,
                 f"flach gerechnet {flach:.1f} Grad, mit Kruemmung "
                 f"{h.elevation:.1f} Grad - ueber 220 km Bodenstrecke "
                 f"senkt die Kruemmung den Punkt um gut ein Grad")

    # The bearing must change with the location: if the receiver is further
    # east, the transmitter lies further west as seen from it, so the
    # bearing grows from SSW towards SW.
    ost_von = heading(Site(51.23, 12.0), Site(47.3480, 5.5151))
    ok &= _check("Von weiter oestlich zeigt es weiter westlich",
                 ost_von.azimuth > h.azimuth + 5.0
                 and ost_von.compass == "SW",
                 f"{ost_von.azimuth:.1f} Grad ({ost_von.compass}) statt "
                 f"{h.azimuth:.1f} Grad ({h.compass})")
    return ok


def test_noise_lock() -> bool:
    """A corrupted start must not shift the noise floor permanently.

    The estimate replaces occupied bins with a substitute.  Without a
    safeguard this has a stable wrong state: if the noise floor of a bin is
    too low, something there always counts as occupied, the low substitute
    keeps it down, and the bin reports events endlessly.  Exactly that
    happened on a real night - a single bin produced 188 of the 193 events
    of an hour.
    """
    from .dsp.spectrogram import SpectrumFrame

    freqs = np.linspace(-600.0, 600.0, 819)
    row_rate = 11.7
    bad = 300                       # this bin gets the corrupted start

    def run(guard_db: float) -> tuple[float, int]:
        cfg = Config()
        cfg.detect.noise_guard_db = guard_db
        det = Detector(freqs, row_rate, cfg.detect)
        rng = np.random.default_rng(5)
        events = 0
        n_rows = int(120 * row_rate)
        settle = int(1.5 * row_rate)
        for i in range(n_rows):
            power = 10.0 * np.log10(rng.exponential(1.0, len(freqs))) - 90.0
            if i < settle:
                # Settling of the receiver: one bin delivers nonsense
                power[bad] -= 14.0
            events += len(det.feed(SpectrumFrame(power.astype(np.float32),
                                                 1000.0 + i / row_rate, freqs)))
        return float(det.noise_db[bad] - np.median(det.noise_db)), events

    off_delta, off_events = run(0.0)
    on_delta, on_events = run(3.0)

    ok = _check("Ohne Sicherung rastet der Noise Floor ein",
                off_delta < -3.0,
                f"Bin liegt {off_delta:+.1f} dB unter dem Rest des Bandes")
    ok &= _check("und der Bin meldet laufend Ereignisse",
                 off_events >= 3, f"{off_events} Ereignisse in 120 s aus "
                 f"reinem Rauschen")
    ok &= _check("Mit Sicherung bleibt der Noise Floor richtig",
                 on_delta > -3.1,
                 f"Bin liegt {on_delta:+.1f} dB unter dem Rest des Bandes")
    ok &= _check("und es bleibt ruhig", on_events <= 2,
                 f"{on_events} Ereignisse in 120 s")
    return ok


def test_broadband() -> bool:
    """Reject a broadband impulse, keep a narrow-band echo.

    The difference is not the strength but the extent: a meteor occupies few
    of more than eight hundred bins, a switching operation all of them. The
    test gives both the same peak SNR, so that really only the bandwidth
    decides the classification.
    """
    from .dsp.spectrogram import SpectrumFrame

    cfg = Config()
    rng = np.random.default_rng(11)
    freqs = np.linspace(-600.0, 600.0, 819)
    row_rate = 11.7
    det = Detector(freqs, row_rate, cfg.detect)

    peak_bin = 400
    def run(broadband: bool, t0: float) -> list:
        """20 s of noise, then an event of 3 rows."""
        out = []
        n_rows = int(30 * row_rate)
        burst = range(int(25 * row_rate), int(25 * row_rate) + 3)
        for i in range(n_rows):
            # Exponentially distributed power like real noise
            power = 10.0 * np.log10(rng.exponential(1.0, len(freqs))) - 90.0
            if i in burst:
                if broadband:
                    power += 6.0                    # whole band up
                    power[peak_bin] += 12.0
                else:
                    power[peak_bin] += 18.0         # only one bin
            out += det.feed(SpectrumFrame(power.astype(np.float32),
                                          t0 + i / row_rate, freqs))
        return out

    narrow = run(False, 1000.0)
    det = Detector(freqs, row_rate, cfg.detect)      # fresh detector
    wide = run(True, 5000.0)
    narrow += det.flush()

    got_narrow = [e for e in narrow if abs(e.peak_freq - freqs[peak_bin]) < 10]
    got_wide = [e for e in wide if abs(e.peak_freq - freqs[peak_bin]) < 10]

    ok = _check("Schmalbandiges Echo wird erkannt", len(got_narrow) >= 1,
                f"{len(got_narrow)} Ereignis(se)")
    if got_narrow:
        ok &= _check("und nicht als Stoerung verworfen",
                     all(e.kind != "noise" for e in got_narrow),
                     f"eingeordnet als {got_narrow[0].kind}")
    ok &= _check("Breitbandimpuls wird erkannt", len(got_wide) >= 1,
                 f"{len(got_wide)} Ereignis(se)")
    if got_wide:
        ok &= _check("und als Breitbandstoerung verworfen",
                     all(e.kind == "noise" for e in got_wide),
                     f"eingeordnet als {got_wide[0].kind}")
    # The rest of the time must report no impulses
    ok &= _check("Reines Rauschen loest keinen Breitbandalarm aus",
                 not any(e.kind == "noise" for e in narrow),
                 f"{sum(1 for e in narrow if e.kind == 'noise')} Fehlalarme "
                 f"in 30 s")
    return ok


def test_report() -> bool:
    """Evaluation: does it count the right things and write everything?"""
    import sqlite3
    import tempfile
    from datetime import datetime, timedelta, timezone

    from .record.recorder import SCHEMA
    from .report import load, monthly_filename, write_colorgram, write_hourly, write_monthly

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db_path = root / "events.db"
        db = sqlite3.connect(db_path)
        db.executescript(SCHEMA)
        start = datetime(2026, 8, 5, 0, 0, tzinfo=timezone.utc)
        planned = {}
        for day in range(3):
            for hour in range(24):
                n = (day + hour) % 4               # known pattern
                planned[(day, hour)] = n
                for _ in range(n):
                    t = start + timedelta(days=day, hours=hour, minutes=1)
                    db.execute(
                        "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                        "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                        "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (t.isoformat(), t.timestamp(), 0.3, "underdense", 20.0,
                         -40.0, -45.0, -35.0, 0.0, 8.0, 4, ""))
                # Interference and aircraft must not be counted
                for kind in ("carrier", "aircraft"):
                    t = start + timedelta(days=day, hours=hour, minutes=2)
                    db.execute(
                        "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                        "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                        "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (t.isoformat(), t.timestamp(), 1.0, kind, 20.0, -328.1,
                         -330.0, -326.0, 0.0, 8.0, 4, ""))
        db.commit()
        db.close()

        counts = load(db_path)
        expected = sum(planned.values())
        ok = _check("Nur Meteore gezaehlt", counts.total == expected,
                    f"{counts.total} von {expected} erwartet, "
                    f"Stoerungen und Flugzeuge draussen")
        ok &= _check("Stundenraster stimmt", counts.matrix.shape == (3, 24),
                     f"{counts.matrix.shape}")
        match = all(int(counts.matrix[d, h]) == planned[(d, h)]
                    for d in range(3) for h in range(24))
        ok &= _check("Zaehlwerte je Stunde stimmen", match)

        part = counts.month_slice(2026, 8)
        ok &= _check("Monat wird auf volle Laenge gefuellt",
                     len(part.days) == 31 and part.total == expected,
                     f"{len(part.days)} Tage, {part.total} Ereignisse")
        # observed is day x hour: without an archive, days with events count
        # as observed throughout, so 3 days of 24 hours.
        ok &= _check("Nicht beobachtete Stunden sind gekennzeichnet",
                     int(part.observed.sum()) == 3 * 24,
                     f"{int(part.observed.sum())} von {31*24} Stunden beobachtet")

        png = write_colorgram(root / "c.png", part)
        dat = write_monthly(root / monthly_filename(2026, 8), part)
        csv = write_hourly(root / "h.csv", part)
        ok &= _check("Alle Ausgabedateien geschrieben",
                     all(p.exists() and p.stat().st_size > 0
                         for p in (png, dat, csv)),
                     f"{dat.name}, {png.name}, {csv.name}")
        rows = dat.read_text().strip().splitlines()
        ok &= _check("Monatsdatei hat Kopf, 31 Tage und Summe",
                     len(rows) == 33 and rows[0].startswith("Day;"),
                     f"{len(rows)} Zeilen")
    return ok


def test_daily() -> bool:
    """Daily report: does it count correctly, normalize, and contain
    everything?
    """
    import re
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    import numpy as np

    from .record.recorder import SCHEMA
    from .report.daily import collect, write

    class Station:
        name = "Testfunker"
        locator = "JO31JF"
        qth = "Teststadt"
        lat = 51.23
        lon = 6.79
        logo = ""
        url = "beispiel.invalid"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db_path = root / "events.db"
        db = sqlite3.connect(db_path)
        db.executescript(SCHEMA)

        day = datetime(2026, 8, 12, tzinfo=timezone.utc)
        # A logo, so that the embedding path is tested as well
        from PIL import Image
        logo = root / "logo.png"
        Image.new("RGB", (60, 20), (255, 115, 0)).save(logo)
        Station.logo = str(logo)

        snrs = [11.0, 14.0, 22.0, 17.0, 30.0]
        for i, snr in enumerate(snrs):
            folder = root / "shots" / f"e{i}"
            folder.mkdir(parents=True)
            Image.new("RGB", (80, 50), (30, 20, 60)).save(folder / "spectro.png")
            t = day.replace(hour=3 + i, minute=10)
            # Sound and header data next to it - the tools in the report
            # live on them, and only this way is the cropping really tested.
            _fake_recording(folder, t.timestamp())
            db.execute(
                "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (t.isoformat(), t.timestamp(), 0.4, "underdense", snr,
                 -40.0, -45.0, -35.0, 0.0, 8.0, 4, str(folder)))
        # Interference and aircraft do not count as meteors
        for kind in ("carrier", "aircraft"):
            t = day.replace(hour=9, minute=30)
            db.execute(
                "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (t.isoformat(), t.timestamp(), 40.0, kind, 25.0, -300.0,
                 -302.0, -298.0, 0.0, 8.0, 400, ""))
        # A second day must not run into it
        other = day.replace(day=13, hour=5)
        db.execute(
            "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
            "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
            "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (other.isoformat(), other.timestamp(), 0.4, "underdense", 20.0,
             -40.0, -45.0, -35.0, 0.0, 8.0, 4, ""))
        db.commit()
        db.close()

        report = collect(db_path, day.date())
        ok = _check("Nur der berichtete Tag",
                    len(report.rows) == 7,
                    f"{len(report.rows)} Ereignisse (5 Meteore + 2 aussortiert)")
        ok &= _check("Meteore und Aussortierte getrennt",
                     len(report.meteors) == 5 and len(report.rejected) == 2,
                     f"{len(report.meteors)} Meteore, "
                     f"{len(report.rejected)} aussortiert")
        ok &= _check("Staerkstes Echo gefunden",
                     report.best is not None and report.best.snr_db == 30.0,
                     f"{report.best.snr_db:.1f} dB")

        # The rate is normalized to the observing time, not to 24 hours
        report.coverage = np.zeros(24)
        report.coverage[3:8] = 1.0
        ok &= _check("Rate wird auf die Messzeit normiert",
                     abs(report.rate - 1.0) < 1e-9,
                     f"{report.rate:.2f}/h bei 5 Meteoren in 5 h Messzeit")
        report.coverage[3] = 0.5
        rate = report.hourly_rate
        ok &= _check("Halbe Stunde zaehlt doppelt",
                     abs(rate[3] - 2.0) < 1e-9 and np.isnan(rate[12]),
                     f"Stunde 03: {rate[3]:.1f}/h aus 1 Meteor in 30 min")

        out = write(root / "bericht.html", report, Station(), max_shots=3)
        text = out.read_text(encoding="utf-8")
        ok &= _check("Bericht geschrieben",
                     out.exists() and out.stat().st_size > 10_000,
                     f"{out.stat().st_size / 1024:.0f} kB")
        ok &= _check("Station steht im Kopf",
                     "Testfunker" in text and "JO31JF" in text
                     and "51.23" in text)
        ok &= _check("Logo ist eingebettet", "data:image/png;base64," in text)
        # Favicon: both edge lengths drawn individually.  If a single large
        # version were embedded, the browser would do the scaling - and the
        # enlargement of the head, which meteorscan.ui.icon applies below 64
        # pixels, would be lost.
        icons = re.findall(r'<link rel="icon"[^>]*sizes="(\d+)x\d+"[^>]*'
                           r'href="data:image/png;base64,([A-Za-z0-9+/=]+)"',
                           text)
        groessen = [int(g) for g, _ in icons]
        ok &= _check("Favicon steckt im Kopf",
                     groessen == [16, 32],
                     ", ".join(f"{g} px: {len(d)/1024:.1f} kB"
                               for g, d in zip(groessen, [d for _, d in icons])))
        ok &= _check("die Groessen sind einzeln gezeichnet",
                     len({d for _, d in icons}) == len(icons),
                     "keine Fassung doppelt verwendet")
        # An icon of one's own that leads nowhere must not cost the report -
        # then the meteor is drawn, just as without one.
        kaputt = write(root / "kaputticon.html", report, Station(),
                       icon=str(root / "gibtsnicht.png"))
        ok &= _check("ein unbrauchbarer Icon-Pfad wirft den Bericht nicht",
                     '<link rel="icon"' in kaputt.read_text(encoding="utf-8"),
                     "der Meteor wird gezeichnet")
        # A single file: nothing is fetched from outside when opening it.
        # Counted is exactly that - every src= and the href= of a <link>. A
        # general ban on <link> would be too coarse since the favicon is in
        # the header as a data: address; and the href= of an <a> does not
        # belong here: the website of the operator in the header is a link
        # target that is loaded only on a click, not on display.
        geladen = (re.findall(r'src="([^"]*)"', text)
                   + re.findall(r'<link\b[^>]*?href="([^"]*)"', text))
        extern = [a for a in geladen if not a.startswith("data:")]
        ok &= _check("Bericht ist eigenstaendig",
                     not extern and "@import" not in text,
                     f"{len(geladen)} geladene Quellen, alle eingebettet"
                     if not extern else f"extern: {extern[:3]}")
        # Look at the gallery only: the event table keeps showing all
        gallery = text.split('class="gallery"')[1].split("<h2>")[0]
        shots = gallery.count('class="shot"')
        ok &= _check("Screenshots begrenzt und die staerksten gewaehlt",
                     shots == 3 and "30.0 dB" in gallery
                     and "11.0 dB" not in gallery,
                     f"{shots} von 5 Aufnahmen eingebettet, "
                     "die schwaechsten ausgelassen")
        # The altitude is attached to the line with the coordinates and has
        # no field of its own: without a place there is nothing it could be
        # attached to.  And because the default is None and not 0.0, a
        # station at the coast may keep its zero without every other one
        # getting "0 m".
        from .config import StationConfig
        from .report.daily import _station_block
        mit = _station_block(StationConfig(name="A", lat=51.23, lon=6.79,
                                           alt=40.0))
        ohne = _station_block(StationConfig(name="A", lat=51.23, lon=6.79))
        null = _station_block(StationConfig(name="A", lat=53.55, lon=8.58,
                                            alt=0.0))
        unter = _station_block(StationConfig(name="A", lat=52.0, lon=4.6,
                                             alt=-4.0))
        heimatlos = _station_block(StationConfig(name="A", alt=40.0))
        ok &= _check("Die Hoehe steht in der Koordinatenzeile",
                     "6.79°E · 40 m" in mit,
                     mit.split("<br>")[-1])
        ok &= _check("Ohne Eintrag entfaellt sie",
                     "m" not in ohne.split("<br>")[-1] and "6.79°E" in ohne,
                     "die Vorgabe None erzeugt kein '0 m'")
        ok &= _check("Meereshoehe und darunter bleiben erhalten",
                     "· 0 m" in null and "· -4 m" in unter,
                     "0 m an der Kueste, -4 m im Polder")
        ok &= _check("Ohne Ort verschwindet sie mit",
                     "m" not in heimatlos and "40" not in heimatlos,
                     "eine Hoehe allein ist keine Ortsangabe")

        # Without a limit every event belongs in the gallery - that is the
        # default; ``max_shots`` is only the emergency brake for big days.
        voll = write(root / "alle.html", report, Station())
        voll_text = voll.read_text(encoding="utf-8")
        voll_galerie = voll_text.split('class="gallery"')[1].split("<h2>")[0]
        alle = voll_galerie.count('class="shot"')
        ok &= _check("Ohne Deckel sind alle Aufnahmen dabei",
                     alle == 5 and "11.0 dB" in voll_galerie,
                     f"{alle} von 5, auch das schwaechste Echo")
        ok &= _check("Bilder werden erst beim Scrollen aufgebaut",
                     voll_galerie.count('loading="lazy"') == alle,
                     "loading=\"lazy\" an jeder Aufnahme")

        # The number must be below the image *and* in the table: it is the
        # way back to the event, for example for --plot3d.
        ok &= _check("Ereignisnummer steht unter dem Bild",
                     all(f"#{i}" in gallery
                         for i in (3, 4, 5)),   # the three strongest
                     "die drei gezeigten Aufnahmen tragen ihre Nummer")
        tabelle = text.split("<table>")[-1]
        in_tabelle = tabelle.count('class="eid"')
        ok &= _check("und in der Ereignistabelle",
                     in_tabelle == len(report.rows),
                     f"{in_tabelle} Nummern bei {len(report.rows)} Ereignissen")
        ok &= _check("Alle Ereignisse in der Tabelle",
                     text.count("<tr>") >= 7,
                     f"{text.count('<tr>')} Tabellenzeilen")
        ok &= _check("Grossansicht ist eingebaut",
                     'id="lightbox"' in text and "lb-close" in text
                     and "<script>" in text and "ArrowRight" in text,
                     "Overlay, X-Knopf, Esc und Pfeiltasten")
        # Gallery and overlay share the same image - otherwise the report
        # would be twice as large as necessary
        ok &= _check("Bilder nur einmal eingebettet",
                     text.count("data:image/jpeg;base64,") == shots,
                     f"{text.count('data:image/jpeg;base64,')} Bilddaten "
                     f"bei {shots} Aufnahmen")
        # The download button takes its address from the image next to it in
        # the browser; if it were in the HTML, every image would be in the
        # file twice.
        ok &= _check("Werkzeuge an jeder Aufnahme",
                     gallery.count("js-info") == shots
                     and gallery.count("js-play") == shots
                     and gallery.count("js-dl") == shots
                     and gallery.count("js-wav") == shots
                     and gallery.count('href="#"') == 2 * shots
                     and text.count("data:audio/wav;base64,") == shots,
                     f"{shots}x Metadaten, Ton und Downloads - "
                     "ohne zweite Bild- oder Tonkopie")
        ok &= _check("Metadaten stehen nur in der Aufnahme",
                     gallery.count('class="facts"') == shots
                     and "143.0500 MHz" in gallery
                     and "hop 1024" in gallery,
                     "Sendefrequenz und FFT aus meta.json")
        ok &= _check("Grossansicht blaettert",
                     "lb-prev" in text and "lb-next" in text
                     and "lb-facts" in text and "lb-play" in text,
                     "Pfeile, Metadaten und Ton im Overlay")

        # The sound is cropped and given a lower sample rate.  Without that
        # a report with 60 recordings would be 20 MB heavier.
        import re
        import wave as wavemod
        tones = re.findall(r'data:audio/wav;base64,([A-Za-z0-9+/=]+)"', text)
        ok &= _check("Ton an jeder Aufnahme", len(tones) == shots,
                     f"{len(tones)} Toene bei {shots} Aufnahmen")
        if tones:
            with wavemod.open(io.BytesIO(base64.b64decode(tones[0]))) as fh:
                rate, frames = fh.getframerate(), fh.getnframes()
            seconds = frames / rate
            ok &= _check("Ton beschnitten und heruntergetaktet",
                         rate == 8000 and abs(seconds - 3.4) < 0.05,
                         f"{rate} Hz, {seconds:.2f} s aus 10 s bei 12 kHz "
                         "(Ereignis plus 1,5 s Vor- und Nachlauf)")

        quiet = write(root / "ohneton.html", report, Station(), max_shots=3,
                      audio=False)
        text2 = quiet.read_text(encoding="utf-8")
        ok &= _check("Ton laesst sich abschalten",
                     "data:audio/wav" not in text2
                     and quiet.stat().st_size < out.stat().st_size,
                     f"{quiet.stat().st_size / 1024:.0f} kB statt "
                     f"{out.stat().st_size / 1024:.0f} kB")
    return ok


def test_daily_plot3d() -> bool:
    """Spatial view in the daily report: threshold, uniqueness, visibility."""
    import re
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    from .archive.writer import ArchiveWriter
    from .dsp.spectrogram import SpectrumFrame
    from .record.recorder import SCHEMA
    from .report.daily import collect, write

    ok = True
    rng = np.random.default_rng(41)
    bins, row_rate = 400, 11.71875
    freqs = np.linspace(-300.0, 300.0, bins)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db_path = root / "events.db"
        archive = root / "archive"
        db = sqlite3.connect(db_path)
        db.executescript(SCHEMA)

        # Five events, each for one case of the selection:
        #   0  strong and short        -> above the SNR threshold
        #   1  weak and short          -> below both thresholds
        #   2  15.9712 dB, short       -> shown as "16.0 dB" on the card
        #   3  weak, but 1.4 s         -> only above the duration threshold
        #   4  weak, 0.996 s           -> shown as "1.00 s" on the card
        # Cases 2 and 4 are the same trap on two axes: displayed rounded, and
        # without the same rounding in the threshold they would get nothing
        # although the report states the limit itself.  Case 2 was noticed in
        # real data (event 126).
        day = datetime(2026, 5, 9, 2, 0, tzinfo=timezone.utc)
        cases = [(24.0, 0.9, 0), (12.0, 0.9, 1), (15.9712, 0.9, 2),
                 (12.0, 1.4, 3), (12.0, 0.996, 4)]
        writer = ArchiveWriter(archive, freqs, row_rate, meta={})
        writer.start()
        from PIL import Image
        for snr, dauer, k in cases:
            start = day.timestamp() + k * 300.0
            # Plenty of surroundings: the floor estimate reaches for 60 s.
            for i in range(int(row_rate * 140)):
                power = (-95.0 + 4.34 * np.log(rng.random(bins))
                         ).astype(np.float32)
                t = start - 70.0 + i / row_rate
                if abs(t - start) < 0.5:
                    power[210] += snr
                writer.push(SpectrumFrame(power, t, freqs))
            folder = root / "shots" / f"e{k}"
            folder.mkdir(parents=True)
            Image.new("RGB", (80, 50), (30, 20, 60)).save(folder / "spectro.png")
            stamp = datetime.fromtimestamp(start, tz=timezone.utc)
            db.execute(
                "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (stamp.isoformat(), start, dauer, "underdense", snr,
                 float(freqs[210]), float(freqs[205]), float(freqs[215]),
                 0.0, 8.0, 10, str(folder)))
        writer.close()
        db.commit()
        db.close()

        report = collect(db_path, day.date(), archive)
        out = write(root / "tag.html", report, audio=False,
                    plot3d_min_snr=16.0, plot3d_min_ms=0.0)
        html = out.read_text(encoding="utf-8")
        links = re.findall(
            r'download="(spatial_[^"]+)" href="data:image/png;base64,'
            r'([A-Za-z0-9+/=]+)"', html)
        # The file name ends with the event number from the database - this
        # shows *which* events got one, not only how many.
        got = {int(n.rsplit("_", 1)[1].split(".")[0]) for n, _ in links}
        want = {r.id for r in report.meteors if round(r.snr_db, 1) >= 16.0}
        ok = _check("genau die starken Ereignisse bekommen eine Ansicht",
                    got == want,
                    f"{sorted(got)} von {len(cases)} Ereignissen "
                    f"({', '.join(f'{c:.4g}' for c, _, _ in cases)} dB, "
                    f"Schwelle 16.0)")
        knapp = next(r for r in report.meteors
                     if abs(r.snr_db - cases[2][0]) < 1e-6)
        ok &= _check("die Schwelle greift auf dem angezeigten Wert",
                     knapp.id in got,
                     f"#{knapp.id} mit {knapp.snr_db:.4f} dB steht als "
                     f"{knapp.snr_db:.1f} dB auf der Karte")
        if links:
            data = links[0][1]
            ok &= _check("sie steht genau einmal im Bericht",
                         html.count(data) == 1,
                         f"{len(data)/1024:.0f} kB base64")
            # The point of it: included, not shown.
            imgs = re.findall(r'<img[^>]+base64,([A-Za-z0-9+/=]+)"', html)
            ok &= _check("und wird nirgends angezeigt", data not in imgs,
                         f"{len(imgs)} sichtbare Bilder im Bericht")
            ok &= _check("der Dateiname nennt Tag und Ereignis",
                         "2026-05-09" in links[0][0]
                         and links[0][0].startswith("spatial_"),
                         links[0][0])

        # Second trigger: the duration, combined as an or.  It has to fetch
        # events that the SNR leaves behind - otherwise it would just be a
        # second notation for the same selection.
        def _wuerfel(datei: str, **kw: float) -> set[int]:
            seite = write(root / datei, report, audio=False, **kw)
            return {int(n.rsplit("_", 1)[1].split(".")[0])
                    for n in re.findall(r'download="(spatial_[^"]+)"',
                                        seite.read_text(encoding="utf-8"))}

        nach_id = {r.id: r for r in report.meteors}
        nur_zeit = _wuerfel("zeit.html", plot3d_min_snr=0.0,
                            plot3d_min_ms=1000.0)
        soll_zeit = {r.id for r in report.meteors if round(r.duration, 2) >= 1.0}
        ok &= _check("die Dauer allein loest die Ansicht aus",
                     bool(nur_zeit) and nur_zeit == soll_zeit,
                     ", ".join(f"#{i} {nach_id[i].duration:.3f} s "
                               f"bei {nach_id[i].snr_db:.1f} dB"
                               for i in sorted(nur_zeit)))
        ok &= _check("und holt Ereignisse, die der SNR liegen laesst",
                     bool(nur_zeit - got),
                     f"{sorted(nur_zeit - got)} sind zu schwach fuer 16.0 dB, "
                     "aber lang genug")
        knapp_t = next(r for r in report.meteors
                       if abs(r.duration - 0.996) < 1e-6)
        ok &= _check("auch hier greift die Schwelle auf dem angezeigten Wert",
                     knapp_t.id in nur_zeit,
                     f"#{knapp_t.id} mit {knapp_t.duration:.3f} s steht als "
                     f"{knapp_t.duration:.2f} s auf der Karte")

        beide = _wuerfel("beide.html", plot3d_min_snr=16.0,
                         plot3d_min_ms=1000.0)
        ok &= _check("beide zusammen sind ein Oder, kein Und",
                     beide == got | nur_zeit and beide != got
                     and beide != nur_zeit,
                     f"{sorted(beide)} = {sorted(got)} oder "
                     f"{sorted(nur_zeit)}")
        # Exactly one event may be left over: weak and short.
        ok &= _check("wer beide Schwellen verfehlt, bekommt nichts",
                     len(report.meteors) - len(beide) == 1,
                     f"#{sorted({r.id for r in report.meteors} - beide)[0]} "
                     "ist zu schwach und zu kurz")

        # Switched off means switched off - for that, *both* thresholds now
        # have to be 0.
        aus = write(root / "aus.html", report, audio=False,
                    plot3d_min_snr=0.0, plot3d_min_ms=0.0)
        ok &= _check("erst mit 0 bei beiden entfaellt die raeumliche Ansicht",
                     "spatial_" not in aus.read_text(encoding="utf-8"),
                     f"{aus.stat().st_size/1024:.0f} kB statt "
                     f"{out.stat().st_size/1024:.0f} kB")

        # Without an archive there is no data - then no icon either.
        ohne = collect(db_path, day.date(), None)
        leer = write(root / "ohne.html", ohne, audio=False,
                     plot3d_min_snr=16.0, plot3d_min_ms=1000.0)
        ok &= _check("ohne Archiv bleibt die Galerie ohne Symbol",
                     "spatial_" not in leer.read_text(encoding="utf-8"),
                     "die Daten dafuer stehen nur im Archiv")
    return ok


def _fake_recording(folder: Path, t_start: float, seconds: float = 10.0,
                    rate: int = 12000, lead: float = 3.0) -> None:
    """A recording as the recorder leaves it - sound and header."""
    import json
    import wave as wavemod

    tone = np.sin(2 * np.pi * 800.0 * np.arange(int(seconds * rate)) / rate)
    with wavemod.open(str(folder / "audio.wav"), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        fh.writeframes((tone * 12000).astype("<i2").tobytes())
    (folder / "meta.json").write_text(json.dumps({
        "utc": "2026-08-12T03:10:00+00:00", "t_start": t_start,
        "duration": 0.4, "iq_t0": t_start - lead, "signal_freq": 143050000.0,
        "tune_freq": 143048000.0, "decim_rate": float(rate), "nfft": 8192,
        "hop": 1024, "source": "test", "aircraft": "",
        "f_min": -45.0, "f_max": -35.0}), encoding="utf-8")


def test_coverage() -> bool:
    """Observation coverage from the archive - accurate to the hour."""
    import tempfile
    from datetime import date, datetime, timezone

    from .archive.writer import ArchiveWriter
    from .dsp.spectrogram import SpectrumFrame
    from .report import from_archive

    freqs = np.linspace(-600.0, 600.0, 200)
    row_rate = 10.0
    row = np.full(len(freqs), -95.0, dtype=np.float32)
    # 15 minutes in hour 20, then a gap, then 45 minutes in hour 22
    plan = [(datetime(2026, 8, 21, 20, 0, tzinfo=timezone.utc), 15 * 60),
            (datetime(2026, 8, 21, 22, 15, tzinfo=timezone.utc), 45 * 60)]
    with tempfile.TemporaryDirectory() as tmp:
        writer = ArchiveWriter(tmp, freqs, row_rate)
        writer.start()
        for begin, length in plan:
            start = begin.timestamp()
            for k in range(int(length * row_rate)):
                writer.push(SpectrumFrame(row, start + k / row_rate, freqs))
                if k % 64 == 63:
                    time.sleep(0.001)
        writer.close()
        table = from_archive(tmp)

    ok = _check("Nur die aufgezeichneten Stunden tauchen auf",
                set(table) == {(date(2026, 8, 21), 20), (date(2026, 8, 21), 22)},
                ", ".join(f"{d} {h:02d}h" for d, h in sorted(table)))
    got20 = table.get((date(2026, 8, 21), 20), 0.0)
    got22 = table.get((date(2026, 8, 21), 22), 0.0)
    ok &= _check("Teilweise beobachtete Stunde wird richtig anteilig gezaehlt",
                 abs(got20 - 0.25) < 0.01 and abs(got22 - 0.75) < 0.01,
                 f"Stunde 20: {got20:.3f} (erwartet 0.250), "
                 f"Stunde 22: {got22:.3f} (erwartet 0.750)")
    ok &= _check("Die Luecke zaehlt als nicht beobachtet",
                 (date(2026, 8, 21), 21) not in table,
                 "Stunde 21 fehlt korrekt")
    return ok


def test_adsb_geometry() -> bool:
    """Bistatic Doppler against analytically known cases."""
    from .adsb import Site, bistatic_doppler, wavelength
    from .adsb.geometry import enu_to_ecef, geodetic_to_ecef

    lam = wavelength(143_050_000.0)
    ok = _check("Wellenlaenge stimmt", abs(lam - 2.0957) < 0.001,
                f"{lam:.4f} m bei 143.050 MHz")

    # Transmitter and receiver at the same place: the case reduces to the
    # ordinary Doppler, f = -2 v_r / lambda - which can be checked exactly.
    site = Site(50.0, 8.0, 0.0)
    overhead = geodetic_to_ecef(50.0, 8.0, 10_000.0)
    climbing = enu_to_ecef(50.0, 8.0, 0.0, 0.0, 100.0)
    got = bistatic_doppler(site, site, overhead, climbing, lam)
    expected = -2.0 * 100.0 / lam
    ok &= _check("Senkrechter Steigflug ueber dem Standort",
                 abs(got - expected) < 0.1,
                 f"{got:.1f} Hz, erwartet {expected:.1f} Hz")

    level = enu_to_ecef(50.0, 8.0, 250.0, 0.0, 0.0)
    got = bistatic_doppler(site, site, overhead, level, lam)
    ok &= _check("Waagerechter Ueberflug genau ueber dem Standort",
                 abs(got) < 0.1, f"{got:.2f} Hz, erwartet 0")

    # Bistatic peculiarity: movement along the connecting line gives zero,
    # no matter how fast.
    tx = Site(47.3480, 5.5151, 220.0)
    rx = Site(50.0, 8.0, 150.0)
    mid_lat, mid_lon = (47.3480 + 50.0) / 2, (5.5151 + 8.0) / 2
    middle = geodetic_to_ecef(mid_lat, mid_lon, 10_000.0)
    bearing = np.degrees(np.arctan2(8.0 - 5.5151, 50.0 - 47.3480))
    along = enu_to_ecef(mid_lat, mid_lon,
                        250.0 * float(np.sin(np.radians(bearing))),
                        250.0 * float(np.cos(np.radians(bearing))), 0.0)
    got = bistatic_doppler(tx, rx, middle, along, lam)
    ok &= _check("Flug entlang der Basislinie ergibt keinen Doppler",
                 abs(got) < 5.0, f"{got:+.1f} Hz bei 250 m/s auf der Linie")
    return ok


def test_adsb_matcher() -> bool:
    """Matching of events to aircraft from aircraft.json."""
    import json
    import tempfile

    from .adsb import AdsbSource, AircraftMatcher, Site
    from .detect.detector import Event

    tx = Site(47.3480, 5.5151, 220.0)
    rx = Site(50.0, 8.0, 150.0)
    now = time.time()
    payload = {"now": now, "aircraft": [
        {"hex": "3c6444", "flight": "DLH123 ", "lat": 48.6, "lon": 6.8,
         "alt_baro": 35000, "gs": 450, "track": 45.0, "baro_rate": 0,
         "seen_pos": 0.2},
        {"hex": "abcdef", "flight": "FAR999 ", "lat": -33.9, "lon": 151.2,
         "alt_baro": 38000, "gs": 480, "track": 90.0, "seen_pos": 0.4},
        {"hex": "4ca1fa", "flight": "RYR44X ", "lat": 49.6, "lon": 9.1,
         "alt_baro": 31000, "gs": 430, "track": 120.0, "baro_rate": -800,
         "seen_pos": 0.5},
    ]}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "aircraft.json"
        path.write_text(json.dumps(payload))
        source = AdsbSource(str(path))
        found = source.poll()
        ok = _check("aircraft.json wird gelesen", found == 3, f"{found} Flugzeuge")

        planes = source.at(now)
        plane = planes[0]
        ok &= _check("Einheiten werden umgerechnet",
                     abs(plane.alt - 10_668.0) < 1.0
                     and abs(plane.speed - 231.5) < 0.5,
                     f"{plane.alt:.0f} m Hoehe, {plane.speed:.1f} m/s")
        ok &= _check("Rufzeichen wird uebernommen", plane.label == "DLH123",
                     plane.label)

        matcher = AircraftMatcher(source, tx, rx, 143_050_000.0,
                                  tolerance_hz=25.0)
        # Radio line of sight reaches further than the geometric one.
        # Tested is the effect: the same aircraft, once with and once
        # without the allowance.
        from .adsb.geometry import elevation_deg
        beyond = planes[2]
        angle = elevation_deg(tx, beyond.at(now))
        strict = AircraftMatcher(source, tx, rx, 143_050_000.0,
                                 min_elevation_deg=0.0)
        ok &= _check("Flugzeug liegt knapp hinter dem geometrischen Horizont",
                     -0.5 < angle < 0.0, f"Hoehenwinkel {angle:+.2f} Grad")
        ok &= _check("Ohne Refraktionszuschlag wuerde es verworfen",
                     strict.doppler(beyond, now) is None)
        ok &= _check("Mit Zuschlag wird es beruecksichtigt",
                     matcher.doppler(beyond, now) is not None,
                     f"Doppler {matcher.doppler(beyond, now):+.1f} Hz")
        predicted = matcher.doppler(plane, now)
        ok &= _check("Das ferne Flugzeug faellt unter den Horizont",
                     matcher.doppler(planes[1], now) is None,
                     "Sydney ist von hier aus nicht zu sehen")
        if predicted is None:
            return _check("Vorhersage fuer das nahe Flugzeug", False,
                          "keine Sichtverbindung") and ok

        def event_at(freq: float) -> Event:
            return Event(t_start=now, t_end=now + 0.5, peak_snr_db=20.0,
                         peak_freq=freq, peak_time=now + 0.2,
                         f_min=freq - 2.0, f_max=freq + 2.0,
                         doppler_slope=0.0, bandwidth_hz=6.0, n_frames=6)

        hit = matcher.match(event_at(predicted))
        ok &= _check("Passendes Ereignis wird dem Flugzeug zugeordnet",
                     hit is not None and hit.label == "DLH123",
                     f"vorhergesagt {predicted:+.1f} Hz")
        miss = matcher.match(event_at(predicted + 300.0))
        ok &= _check("Ereignis auf anderer Frequenz wird nicht zugeordnet",
                     miss is None,
                     f"{predicted + 300.0:+.1f} Hz bleibt unzugeordnet")
    return ok


def test_calibration() -> bool:
    """Measure the oscillator error and remove it - including its sign."""
    from .adsb import Calibrator

    # -- Estimator: feed in a known error, it has to come out --------------
    truth = 137.0
    rng = np.random.default_rng(2)
    cal = Calibrator(143_048_000.0, min_samples=15)
    for k in range(40):
        predicted = float(rng.uniform(-400.0, 400.0))
        observed = predicted - truth + float(rng.normal(0.0, 3.0))
        cal.add(1000.0 + k * 30.0, observed, predicted, "TEST")
    cal.add(2000.0, 0.0, 600.0, "FALSCHZUORDNUNG")   # a mismatch
    estimate = cal.offset_hz
    ok = _check("Oszillatorfehler wird aus Flugzeugechos geschaetzt",
                estimate is not None and abs(estimate - truth) < 2.0,
                f"{estimate:+.1f} Hz gegen {truth:+.1f} Hz wahr, Streuung "
                f"{cal.spread_hz:.1f} Hz")
    ok &= _check("Eine Fehlzuordnung kippt die Schaetzung nicht",
                 abs(cal.offset_hz - truth) < 2.0,
                 "Median statt Mittelwert")

    # -- Chain: sign of the correction ------------------------------------
    fs, factor = 2_400_000.0, 200
    shift = 2000.0            # signal_freq - tune_freq
    doppler = 120.0           # true offset of the echo
    error = 137.0             # error of the oscillator
    n = 2_400_000
    t = np.arange(n) / fs
    # This is how the echo arrives at a receiver tuned too high
    stream = np.exp(2j * np.pi * (shift + doppler - error) * t).astype(np.complex64)

    def measure(applied_offset: float) -> float:
        ddc = Ddc(fs, shift - applied_offset, factor, 8)
        out = np.concatenate([ddc.process(stream[i:i + 24_000])
                              for i in range(0, n, 24_000)])[400:]
        spec = np.fft.fftshift(np.abs(np.fft.fft(out * np.hanning(len(out)))))
        axis = np.fft.fftshift(np.fft.fftfreq(len(out), factor / fs))
        return float(axis[int(np.argmax(spec))])

    uncorrected = measure(0.0)
    corrected = measure(error)
    ok &= _check("Ohne Korrektur erscheint das Echo um den Fehler zu tief",
                 abs(uncorrected - (doppler - error)) < 1.5,
                 f"{uncorrected:+.1f} Hz, erwartet {doppler - error:+.1f} Hz")
    ok &= _check("Mit --lo-offset sitzt es wieder richtig",
                 abs(corrected - doppler) < 1.5,
                 f"{corrected:+.1f} Hz, erwartet {doppler:+.1f} Hz")
    return ok


def test_beacon() -> bool:
    """The beacon is in the configuration, not in the source code."""
    import re
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    from .adsb.geometry import Site, heading
    from .bundle import make_desktop_entry
    from .config import Config, StationConfig
    from .record.recorder import SCHEMA
    from .report.daily import collect, write

    ok = _check("Vorgabe bleibt GRAVES",
                StationConfig().beacon == "GRAVES",
                "wer nichts einstellt, bekommt, was er hatte")

    # The bearing is labeled with the name passed.  It used to say "GRAVES"
    # there unconditionally - even on the way to Dourbes.
    rx = Site(51.23, 6.79, 40.0)
    graves = heading(rx, Site(47.3480, 5.5151, 220.0))
    brams = heading(rx, Site(50.0970, 4.5880, 200.0))
    ok &= _check("Die Peilung traegt den eingestellten Namen",
                 brams.text("BRAMS").startswith("BRAMS")
                 and graves.text("GRAVES").startswith("GRAVES"),
                 f"{brams.text('BRAMS')}")
    ok &= _check("und die Richtungen unterscheiden sich wirklich",
                 abs(brams.azimuth - graves.azimuth) > 30
                 and abs(brams.distance_km - graves.distance_km) > 200,
                 f"GRAVES {graves.azimuth:.0f} Grad / "
                 f"{graves.distance_km:.0f} km, BRAMS "
                 f"{brams.azimuth:.0f} Grad / {brams.distance_km:.0f} km")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db = sqlite3.connect(root / "e.db")
        db.executescript(SCHEMA)
        t = datetime(2026, 5, 9, 2, 0, tzinfo=timezone.utc)
        db.execute(
            "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
            "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,path)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (t.isoformat(), t.timestamp(), 0.4, "underdense", 18.0, 5.0,
             3.0, 7.0, 0.0, 2.0, 5, ""))
        db.commit()
        db.close()
        report = collect(root / "e.db", t.date(), None)

        def kopf(**kw) -> str:
            datei = write(root / "k.html", report, audio=False, **kw)
            text = datei.read_text(encoding="utf-8")
            return re.search(r"<small>(.*?)</small>", text).group(1)

        alt = kopf(beacon="GRAVES", signal_freq=143_050_000.0)
        neu = kopf(beacon="BRAMS", signal_freq=49_970_000.0)
        ok &= _check("Der Berichtskopf nennt die eingestellte Bake",
                     "GRAVES 143.050 MHz" in alt
                     and "BRAMS 49.970 MHz" in neu,
                     neu)
        ok &= _check("Der bisherige Kopf bleibt Zeichen fuer Zeichen gleich",
                     alt.endswith("GRAVES 143.050 MHz"),
                     "vorhandene Berichte sehen beim Neuerzeugen gleich aus")
        # Without a name none is invented - then there is only the date.
        leer = kopf(beacon="", signal_freq=0.0,
                    station=StationConfig(beacon=""))
        ok &= _check("Ohne Bake bleibt die Zeile ohne Bake",
                     "MHz" not in leer and "GRAVES" not in leer,
                     leer)
        # The name may also come from [station], not only as an argument.
        aus_cfg = kopf(station=StationConfig(beacon="BRAMS"),
                       signal_freq=49_970_000.0)
        ok &= _check("Er darf auch aus [station] kommen",
                     "BRAMS 49.970 MHz" in aus_cfg, aus_cfg)

        # The beacon is also in the database per event - otherwise two
        # beacons in one file could not be told apart.
        from .record.recorder import MIGRATIONS
        import sqlite3 as sq
        pfad = root / "e.db"
        con = sq.connect(pfad)
        spalten = {z[1] for z in con.execute("PRAGMA table_info(events)")}
        # The column must come at the *start*, not with the first event:
        # otherwise a schema change depends on a meteor coming along.
        import tempfile as tf

        from .config import RecordConfig
        from .record.recorder import Recorder
        with tf.TemporaryDirectory() as leer:
            rcfg = RecordConfig()
            rcfg.directory = str(Path(leer) / "ev")
            rec = Recorder(rcfg, 12000.0, np.linspace(-600, 600, 64), 11.7,
                           meta={"beacon": "GRAVES"})
            rec.start()
            datei = Path(rcfg.directory) / "events.db"
            con2 = sq.connect(datei)
            gleich = {z[1] for z in con2.execute("PRAGMA table_info(events)")}
            con2.close()
            rec.close()
            ok &= _check("Die Datenbank entsteht beim Start, nicht beim "
                         "ersten Ereignis",
                         datei.is_file() and "beacon" in gleich,
                         "sonst haette eine ruhige Nacht die Umstellung "
                         "stundenlang verzoegert")

        ok &= _check("Die Ereignistabelle kennt die Bake",
                     "beacon" in spalten and "beacon" in MIGRATIONS,
                     "als Spalte und als Migration fuer vorhandene Dateien")
        # Old database: the column is missing, the report must read it
        # anyway.
        con.execute("ALTER TABLE events RENAME TO alt")
        con.execute("CREATE TABLE events AS SELECT id, utc, t_start, duration,"
                    " kind, peak_snr_db, peak_freq, f_min, f_max,"
                    " doppler_slope, bandwidth_hz, n_frames, path FROM alt")
        con.commit()
        ohne = {z[1] for z in con.execute("PRAGMA table_info(events)")}
        con.close()
        alt_bericht = collect(pfad, t.date(), None)
        ok &= _check("Eine Datenbank ohne die Spalte wird trotzdem gelesen",
                     "beacon" not in ohne and len(alt_bericht.rows) == 1
                     and alt_bericht.beacons == [],
                     f"{len(alt_bericht.rows)} Ereignis gelesen, Bake "
                     "unbekannt statt geraten")
        ok &= _check("Dann greift wieder die Konfiguration",
                     "GRAVES 143.050 MHz" in kopf(
                         station=StationConfig(beacon="GRAVES"),
                         signal_freq=143_050_000.0),
                     "was nicht in den Daten steht, kommt aus [station]")

        starter = make_desktop_entry(
            root / "x.desktop", python="/usr/bin/python3",
            comment="Meteor-Scatter-Empfang: BRAMS 49.970 MHz")
        zeile = next(z for z in starter.read_text().splitlines()
                     if z.startswith("Comment="))
        ok &= _check("Der Linux-Starter behauptet nichts Falsches mehr",
                     "BRAMS" in zeile and "143" not in zeile, zeile)

        starter = make_desktop_entry(
            root / "y.desktop", python="/opt/py thon/python3",
            workdir=root, log="scanner 100%.log", awake=True)
        zeile = next(z for z in starter.read_text(encoding="utf-8")
                     .splitlines() if z.startswith("Exec="))
        ok &= _check("Exec-Zeile nach Freedesktop-Regel: nur doppelte "
                     "Anfuehrungszeichen aussen, Prozent verdoppelt",
                     ' sh -c "exec ' in zeile and zeile.endswith('2>&1"')
                     and "100%%.log" in zeile, zeile)
    return ok


def test_beacon_column() -> bool:
    """The beacon per event: write, migrate, show in the report."""
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    from .config import StationConfig
    from .record.recorder import SCHEMA
    from .report.daily import collect, write

    def db_mit(pfad, eintraege):
        db = sqlite3.connect(pfad)
        db.executescript(SCHEMA)
        t = datetime(2026, 5, 9, 2, 0, tzinfo=timezone.utc)
        for i, (bake, snr) in enumerate(eintraege):
            db.execute(
                "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                "path,beacon) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (t.isoformat(), t.timestamp() + i, 0.4, "underdense", snr,
                 5.0, 3.0, 7.0, 0.0, 2.0, 5, "", bake))
        db.commit()
        db.close()
        return collect(pfad, t.date(), None)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def kopf(bericht, **kw) -> str:
            import re
            datei = write(root / "k.html", bericht, audio=False, **kw)
            return re.search(r"<small>(.*?)</small>",
                             datei.read_text(encoding="utf-8")).group(1)

        rein = db_mit(root / "rein.db", [("GRAVES", 18.0), ("GRAVES", 15.0)])
        ok = _check("Eine Bake in den Daten steht im Kopf",
                    rein.beacons == ["GRAVES"]
                    and "GRAVES 143.050 MHz" in kopf(
                        rein, station=StationConfig(beacon="GRAVES"),
                        signal_freq=143_050_000.0),
                    "GRAVES 143.050 MHz")

        # The case that was invisible without the column.
        misch = db_mit(root / "misch.db",
                       [("GRAVES", 18.0), ("BRAMS", 16.0), ("GRAVES", 14.0)])
        gemischt = kopf(misch, station=StationConfig(beacon="GRAVES"),
                        signal_freq=143_050_000.0)
        ok &= _check("Zwei Baken werden beide genannt",
                     misch.beacons == ["BRAMS", "GRAVES"]
                     and "BRAMS + GRAVES" in gemischt,
                     gemischt)
        # The frequency is only in the configuration, not per event - with
        # two beacons it would be wrong for half of the rows.
        ok &= _check("Dann bleibt die Frequenz weg",
                     "MHz" not in gemischt,
                     "fuer eine der beiden Baken waere sie falsch")

        import re
        html_misch = (root / "k.html").read_text(encoding="utf-8")
        ok &= _check("Und der Bericht sagt, dass er zusammenzaehlt",
                     "This day contains events from" in html_misch
                     and "BRAMS and GRAVES" in html_misch,
                     "Rate und Tagesverlauf sind dann keine Aussage "
                     "ueber eine einzelne Bake")

        # What is in the data takes precedence over the configuration.
        anders = kopf(rein, station=StationConfig(beacon="BRAMS"),
                      signal_freq=49_970_000.0)
        ok &= _check("Die Daten stechen die Konfiguration",
                     "GRAVES" in anders and "BRAMS" not in anders
                     and "MHz" not in anders,
                     "aufgenommen wurde GRAVES, eingestellt ist BRAMS - "
                     "der Bericht nennt, was aufgenommen wurde")
    return ok


def test_theme() -> bool:
    """Color scheme: contrasts, style sheet and the double set of charts."""
    import re
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    from .config import StationConfig
    from .record.recorder import SCHEMA
    from .report.daily import collect, stylesheet, write
    from .report.theme import DARK, LIGHT, MODES, contrast, resolve

    # The yardstick is not a tie - a saturated orange can never reach the
    # values on white that it has on black.  Rather: wherever the dark
    # palette manages 4.5:1, the light one must as well.
    schwach = []
    for rolle in ("text", "muted", "accent"):
        for grund in ("bg", "surface"):
            d = contrast(getattr(DARK, rolle), getattr(DARK, grund))
            h = contrast(getattr(LIGHT, rolle), getattr(LIGHT, grund))
            if d >= 4.5 and h < 4.5:
                schwach.append(f"{rolle}/{grund} {h:.2f}:1")
    for art in DARK.kinds:
        d, h = (contrast(DARK.kinds[art], DARK.bg),
                contrast(LIGHT.kinds[art], LIGHT.bg))
        if d >= 4.5 and h < 4.5:
            schwach.append(f"Klasse {art} {h:.2f}:1")
    ok = _check("Hell haelt mit, wo Dunkel 4,5:1 schafft",
                not schwach,
                "Akzent hell "
                f"{contrast(LIGHT.accent, LIGHT.bg):.2f}:1 gegen "
                f"{contrast(DARK.accent, DARK.bg):.2f}:1 dunkel"
                if not schwach else ", ".join(schwach))
    # The accent of the dark scheme *must* fail on white - otherwise the
    # second palette would not be needed at all, nor would this test.
    ok &= _check("Darum ein eigener Akzent fuer Hell",
                 contrast(DARK.accent, LIGHT.bg) < 3.0
                 and LIGHT.accent != DARK.accent,
                 f"{DARK.accent} auf Weiss nur "
                 f"{contrast(DARK.accent, LIGHT.bg):.2f}:1")

    # Eight hues, two versions each - and none may fall below the bar that
    # also applies to the base palette.  The stricter of the two backgrounds
    # is the tile surface, not the page background.
    from .report.theme import ACCENTS, accent_name
    duenn = []
    for ton in ACCENTS:
        for modus in ("dark", "light"):
            pal, _ = resolve(modus, ton)
            for grund, wie in ((pal.bg, "Seite"), (pal.surface, "Kachel")):
                if contrast(pal.accent, grund) < 4.5:
                    duenn.append(f"{ton}/{modus}/{wie} "
                                 f"{contrast(pal.accent, grund):.2f}:1")
            if contrast(pal.on_accent, pal.accent) < 4.5:
                duenn.append(f"{ton}/{modus} Schrift auf dem Akzent")
    ok &= _check("Alle acht Toene tragen in beiden Schemata",
                 not duenn,
                 f"{len(ACCENTS)} Toene x 2 Fassungen, schwaechster Wert "
                 f"{min(contrast(resolve(m, t)[0].accent, resolve(m, t)[0].surface) for t in ACCENTS for m in ('dark', 'light')):.2f}:1"
                 if not duenn else ", ".join(duenn))
    ok &= _check("Orange bleibt Bit fuer Bit, was es war",
                 resolve("dark", "orange")[0].accent == "#ff7300"
                 and resolve("light", "orange")[0].accent == "#b85000",
                 "vorhandene Berichte sehen beim Neuerzeugen gleich aus")
    ok &= _check("Englische Schreibweisen werden angenommen",
                 accent_name("blau") == "blue"
                 and accent_name("GREY") == "gray"
                 and accent_name("Violett") == "violet",
                 "blau -> blue, GREY -> gray")
    ok &= _check("Unbekannte Farbe wird abgewiesen",
                 _raises(lambda: accent_name("neon"), ValueError),
                 "statt still auf Orange zurueckzufallen")
    # The text *on* the accent is determined anew, not kept: what is right
    # on orange is not right on violet.
    hell_auf = {resolve("dark", t)[0].on_accent for t in ACCENTS}
    ok &= _check("Die Schrift auf dem Akzent richtet sich nach ihm",
                 len(hell_auf) >= 1 and all(
                     contrast(resolve(m, t)[0].on_accent,
                              resolve(m, t)[0].accent) >= 4.5
                     for t in ACCENTS for m in ("dark", "light")),
                 "gewaehlt wird die kontrastreichere der beiden Grundfarben")

    for modus in MODES:
        css = stylesheet(modus)
        grund, gegen = resolve(modus)
        ok &= _check(f"Stilblatt {modus}: Palette steht auf :root",
                     css.startswith(":root {")
                     and f"--bg: {grund.bg};" in css
                     and ("prefers-color-scheme" in css) == (gegen is not None),
                     f"{len(css)} Zeichen"
                     + (", mit Medienabfrage" if gegen else ""))
    ok &= _check("Unbekanntes Schema wird abgewiesen",
                 _raises(lambda: stylesheet("neon"), ValueError),
                 "statt still auf dunkel zurueckzufallen")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db = sqlite3.connect(root / "e.db")
        db.executescript(SCHEMA)
        t = datetime(2026, 5, 9, 2, 0, tzinfo=timezone.utc)
        for k in range(3):
            db.execute(
                "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (t.isoformat(), t.timestamp() + k, 0.4, "underdense",
                 14.0 + k, 5.0, 3.0, 7.0, 0.0, 2.0, 5, ""))
        db.commit()
        db.close()
        report = collect(root / "e.db", t.date(), None)

        zahl = {}
        for modus in MODES:
            datei = write(root / f"{modus}.html", report, StationConfig(),
                          audio=False, theme=modus)
            text = datei.read_text(encoding="utf-8")
            zahl[modus] = len(re.findall(
                r'<img[^>]*alt="(?:Hourly counts|Duration against SNR)"', text))
        ok &= _check("Bei auto steckt jedes Diagramm doppelt drin",
                     zahl["dark"] == zahl["light"] == 2 and zahl["auto"] == 4,
                     f"dark {zahl['dark']}, light {zahl['light']}, "
                     f"auto {zahl['auto']} - ein Rasterbild kann keiner "
                     "Medienabfrage folgen")
        # The accent must reach the style sheet *and* the charts.  The noise
        # chart did not get it at first: it derived its palette from a mere
        # light/dark switch.
        blau = write(root / "blau.html", report, StationConfig(),
                     audio=False, theme="dark", accent="blue")
        btext = blau.read_text(encoding="utf-8")
        ok &= _check("Der Akzent steht im Stilblatt",
                     "--accent: #429eff;" in btext
                     and "#ff7300" not in btext.split("</style>")[0],
                     "kein Orange mehr uebrig")

        auto = (root / "auto.html").read_text(encoding="utf-8")
        ok &= _check("und wird ueber Klassen umgeschaltet",
                     'class="only-light"' in auto
                     and 'class="only-dark"' in auto
                     and ".only-light { display: none; }" in auto,
                     "ohne Vorliebe gilt die dunkle Fassung")
        # No color burned into the body: with auto only the browser decides
        # which palette applies.
        rumpf = auto.split("</style>")[1]
        fest = [f for f in re.findall(r'style="[^"]*?(#[0-9a-fA-F]{3,8})', rumpf)]
        ok &= _check("Keine feste Farbe im Rumpf",
                     not fest, f"{len(fest)} gefunden" if fest
                     else "Klassenfarben stehen als var(--kind-...)")
    return ok


def test_logo() -> bool:
    """Default logo of the report: shape, colors and legibility at 44
    pixels.
    """
    import tempfile

    from PIL import Image

    from .report.daily import _logo
    from .report.theme import DARK, LIGHT
    from .ui.logo import HEIGHT, render, write_pair

    bild = render()
    ok = _check("Logo kommt in der vorgesehenen Hoehe",
                bild.height == HEIGHT and bild.mode == "RGBA"
                and 2.5 < bild.width / bild.height < 4.0,
                f"{bild.width}x{bild.height}, Seitenverhaeltnis "
                f"{bild.width / bild.height:.2f}")

    px = np.asarray(bild).astype(np.int16)
    rgb, alpha = px[..., :3], px[..., 3]
    ok &= _check("Der Grund ist durchsichtig",
                 alpha[0, 0] == 0 and alpha[-1, -1] == 0
                 and float((alpha == 0).mean()) > 0.5,
                 f"{100 * float((alpha == 0).mean()):.0f} % der Flaeche frei - "
                 "der Bericht scheint durch")

    # Two colors: "meteor" light, "scan" in the accent.  Tested via the
    # pixels set, not via coordinates - those shift with every font, the
    # colors do not.
    fest = alpha > 200
    warm = fest & (rgb[..., 0] > 200) & (rgb[..., 2] < 90)
    kalt = fest & (rgb[..., 2] > 180)
    ok &= _check("Beide Farben kommen vor",
                 warm.sum() > 200 and kalt.sum() > 200,
                 f"{int(warm.sum())} Pixel im Akzent "
                 f"{DARK.accent}, {int(kalt.sum())} in der "
                 f"Schriftfarbe {DARK.text}")
    # The meteor is on the left, the accent within the word on the right -
    # between them is the light text.  If orange were found at one end only,
    # either the mark or the colored part of the word would be lost.
    spalten = np.nonzero(warm.any(0))[0]
    hell = np.nonzero(kalt.any(0))[0]
    ok &= _check("Marke links, farbiger Wortteil rechts",
                 spalten.min() < hell.min() and spalten.max() > hell.max(),
                 f"Akzent von Spalte {spalten.min()} bis {spalten.max()}, "
                 f"Schrift von {hell.min()} bis {hell.max()}")

    # The header is 44 pixels high in the report.  There the mark still has
    # to be something - in the first drafts it turned into a smear.
    klein = bild.resize((round(bild.width * 44 / bild.height), 44),
                        Image.LANCZOS)
    kp = np.asarray(klein).astype(np.int16)
    sichtbar = int(((kp[..., 3] > 128) & (kp[..., 0] > 200)
                    & (kp[..., 2] < 90)).sum())
    ok &= _check("Bei 44 Pixel bleibt der Akzent sichtbar",
                 sichtbar > 40,
                 f"{sichtbar} Pixel tragen ihn noch")

    # A light background needs a version of its own: the text color of the
    # dark report reaches 1.23:1 on white.
    hell = np.asarray(render(theme=LIGHT)).astype(np.int16)
    gesetzt = hell[..., 3] > 200
    dunkle_schrift = gesetzt & (hell[..., :3].max(-1) < 140)
    ok &= _check("Die helle Fassung schreibt dunkel",
                 int(dunkle_schrift.sum()) > 200,
                 f"{int(dunkle_schrift.sum())} dunkle Pixel - auf Weiss "
                 f"lesbar, wo {DARK.text} verschwaende")

    with tempfile.TemporaryDirectory() as tmp:
        dunkel, licht = write_pair(Path(tmp) / "logo.png")
        ok &= _check("Beide Dateien entstehen nebeneinander",
                     dunkel.is_file() and licht.is_file()
                     and licht.name == "logo-light.png",
                     f"{dunkel.name} und {licht.name}")
        ok &= _check("und lassen sich einbetten",
                     all((_logo(f) or "").startswith("data:image/png;")
                         for f in (dunkel, licht)),
                     f"{dunkel.stat().st_size / 1024:.0f} kB und "
                     f"{licht.stat().st_size / 1024:.0f} kB")
        # The naming rule is the whole mechanism: if the report does not
        # find the sibling image, it silently stays with the dark logo.
        from .report.daily import _logo_for
        ok &= _check("Die helle Palette findet das Geschwisterbild",
                     _logo_for(dunkel, LIGHT) == _logo(licht)
                     and _logo_for(dunkel, DARK) == _logo(dunkel),
                     "logo-light.png neben logo.png")
        einsam = Path(tmp) / "allein.png"
        write_pair(einsam)[1].unlink()
        ok &= _check("Ohne Geschwisterbild bleibt es bei dem einen",
                     _logo_for(einsam, LIGHT) == _logo(einsam),
                     "kein stiller Fehler, sondern die Entscheidung "
                     "des Betreibers")
    return ok


def test_icon() -> bool:
    """Program icon: shape, color and the two container formats."""
    import plistlib
    import struct
    import tempfile

    from PIL import Image

    from .bundle import _identifier, make_app
    from .ui.icon import ICNS_TYPES, render, write_icns, write_ico

    small, large = render(32), render(256)
    ok = _check("Icon kommt in der bestellten Groesse",
                small.size == (32, 32) and large.size == (256, 256)
                and large.mode == "RGBA",
                "32 und 256 Pixel, mit Alphakanal")
    # Rounded square: the corner must be transparent, otherwise there is a
    # block in the dock instead of an icon.
    corners = [large.getpixel(xy)[3] for xy in
               ((1, 1), (254, 1), (1, 254), (254, 254))]
    ok &= _check("Die Ecken sind durchsichtig",
                 max(corners) == 0 and large.getpixel((128, 128))[3] == 255,
                 f"Ecke Alpha {max(corners)}, Mitte Alpha 255")

    # The head of the meteor sits at 66.5 % of the edge and is the brightest
    # spot of the image - and it is orange, not pink: orange added to blue
    # was the bug of the first version. The core itself is white-hot; the
    # color is in the fringe next to it - that is where the pink was in the
    # first version.
    head = large.getpixel((int(0.695 * 256), int(0.665 * 256)))
    core = large.getpixel((int(0.665 * 256), int(0.665 * 256)))
    grey = np.asarray(large.convert("L"), dtype=np.float32)
    brightest = np.unravel_index(int(np.argmax(grey)), grey.shape)
    ok &= _check("Der Meteorkopf ist die hellste Stelle",
                 abs(brightest[0] - 0.665 * 256) < 14
                 and abs(brightest[1] - 0.665 * 256) < 14,
                 f"hellster Punkt bei {brightest[1]}, {brightest[0]} Pixel")
    ok &= _check("Der Kopf leuchtet warm, nicht rosa",
                 min(core) > 240 and head[0] > 240 and head[2] < 80
                 and head[0] > head[2] + 150,
                 f"Kern weiss, Saum RGB {head[0]}, {head[1]}, {head[2]}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # An image of one's own must replace the meteor and be fitted
        own = root / "eigen.png"
        Image.new("RGBA", (400, 100), (0, 255, 0, 255)).save(own)
        custom = render(256, own)
        mid = custom.getpixel((128, 128))
        ok &= _check("Ein eigenes Bild ersetzt die Zeichnung",
                     mid[1] > 200 and mid[0] < 60,
                     f"Mitte RGB {mid[0]}, {mid[1]}, {mid[2]} - "
                     "die Vorlage, nicht der Meteor")

        # ICNS written by hand: it must be possible to take the container
        # apart again, otherwise the Finder shows a blank sheet.
        icns = write_icns(root / "icon.icns")
        raw = icns.read_bytes()
        magic, total = raw[:4], struct.unpack(">I", raw[4:8])[0]
        entries, pos = {}, 8
        while pos < len(raw):
            tag = raw[pos:pos + 4]
            length = struct.unpack(">I", raw[pos + 4:pos + 8])[0]
            entries[tag] = raw[pos + 8:pos + length]
            pos += length
        ok &= _check("ICNS-Container ist in sich stimmig",
                     magic == b"icns" and total == len(raw)
                     and set(entries) == set(ICNS_TYPES),
                     f"{len(entries)} Eintraege, Laengenangabe {total} = "
                     f"Dateigroesse {len(raw)}")
        sizes = {tag: Image.open(io.BytesIO(blob)).size
                 for tag, blob in entries.items()}
        ok &= _check("Jeder Eintrag ist ein PNG der angesagten Kantenlaenge",
                     all(sizes[tag] == (edge, edge)
                         for tag, edge in ICNS_TYPES.items()),
                     ", ".join(f"{tag.decode()}={edge}"
                               for tag, edge in ICNS_TYPES.items()))

        ico = write_ico(root / "icon.ico")
        with Image.open(ico) as im:
            have = sorted(im.info["sizes"])
        ok &= _check("ICO traegt die Windows-Groessen",
                     (16, 16) in have and (256, 256) in have,
                     f"{len(have)} Groessen von {have[0][0]} bis {have[-1][0]}")

        # The application bundle: structure, permissions and the right
        # interpreter
        app = make_app(root, config="/pfad/config.toml", workdir=root,
                       python="/irgendwo/.venv/bin/python", url="example.org")
        launcher = app / "Contents" / "MacOS" / "meteor-scanner"
        plist = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        ok &= _check("Programmpaket ist vollstaendig",
                     launcher.is_file() and os.access(launcher, os.X_OK)
                     and (app / "Contents" / "Resources" / "icon.icns").is_file()
                     and plist["CFBundleExecutable"] == "meteor-scanner"
                     and plist["CFBundleIconFile"] == "icon",
                     "Startskript ausfuehrbar, Icon und Info.plist am Platz")
        script = launcher.read_text(encoding="utf-8")
        # The interpreter must not be resolved: in a venv bin/python points
        # to the system Python, and that does not know the packages.
        ok &= _check("Das Startskript nimmt den Interpreter unveraendert",
                     "/irgendwo/.venv/bin/python -m meteorscan" in script
                     and script.startswith("#!/bin/sh")
                     and f"cd {root.resolve()}" in script
                     and "exec " in script,
                     "venv-Pfad, Verzeichniswechsel und exec")
        # Bake options into the start script: what does not control the
        # building itself should apply again later when clicked.
        from .app import _passthrough, apply_args, build_parser
        from .config import Config as Cfg

        cases = {
            "Wert nach --make-app wird nicht mitgenommen":
                (["--config", "c.toml", "--make-app", ".", "--source", "rtl"],
                 ["--source", "rtl"]),
            "Ein Schalter direkt dahinter bleibt erhalten":
                (["--make-app", "--source", "rtl", "--gain", "40"],
                 ["--source", "rtl", "--gain", "40"]),
            "Auch in der Form --schalter=wert":
                (["--config=c.toml", "--make-app=~/Desktop", "--headless"],
                 ["--headless"]),
            "Negative Werte bleiben Werte":
                (["--make-app", ".", "--offset", "-2000", "--no-detect"],
                 ["--offset", "-2000", "--no-detect"]),
            "Protokoll und Wachhalter steuern nur das Bauen":
                (["--make-app", ".", "--make-app-log", "scanner.log",
                  "--make-app-awake", "--source", "rtl"],
                 ["--source", "rtl"]),
        }
        for label, (argv, want) in cases.items():
            ok &= _check(label, _passthrough(argv) == want,
                         " ".join(want) or "nichts")

        app2 = make_app(root / "mit", config="/pfad/c.toml", workdir=root,
                        python="/irgendwo/python", extra=("--source", "rtl"))
        script2 = (app2 / "Contents" / "MacOS" / "meteor-scanner").read_text()
        ok &= _check("Die Optionen stehen im Startskript",
                     script2.rstrip().endswith(
                         '--config /pfad/c.toml --source rtl "$@"'),
                     "erst die Konfiguration, dann die Schalter, "
                     "dann was beim Start dazukommt")

        # Log and wake lock: the order in the script is what matters.
        # Redirect first, then bind the wake lock to the own identifier,
        # then exec - only that way does the lock apply to the scanner and
        # not to a shell that is long gone.
        app3 = make_app(root / "nacht", config="/pfad/c.toml", workdir=root,
                        python="/irgendwo/python", log="scanner.log", awake=True,
                        extra=("--source", "rtl"))
        script3 = (app3 / "Contents" / "MacOS" / "meteor-scanner").read_text()
        rows = [line for line in script3.splitlines()
                if line and not line.startswith("#")]
        log_path = f"{root.resolve()}/scanner.log"
        ok &= _check("Protokoll wird angehaengt, mit Trennzeile je Start",
                     f"printf" in rows[1] and log_path in rows[1]
                     and rows[2] == f"exec >> {log_path} 2>&1",
                     "printf-Marke und exec-Umleitung vor dem Start")
        ok &= _check("Ein relativer Protokollpfad wird absolut gemacht",
                     script3.count(log_path) == 2
                     and " scanner.log" not in script3.replace(log_path, ""),
                     f"{log_path}")
        ok &= _check("Wachhalter haengt an der eigenen Prozesskennung",
                     rows[3] == "caffeinate -is -w $$ &"
                     and rows[4].startswith("exec /irgendwo/python"),
                     "caffeinate vor dem exec, gebunden an $$ - "
                     "die Kennung ueberlebt das exec")

        plain3 = make_app(root / "schlicht", workdir=root,
                          python="/irgendwo/python")
        script4 = (plain3 / "Contents" / "MacOS" / "meteor-scanner").read_text()
        ok &= _check("Ohne die Schalter bleibt das Skript schlicht",
                     "caffeinate" not in script4 and ">>" not in script4
                     and len(script4.splitlines()) == 4,
                     "vier Zeilen, keine Umleitung, kein Wachhalter")

        # The signal source: default simulator, the configuration takes
        # precedence over the default, --source over the configuration.
        parser = build_parser()
        toml = root / "quelle.toml"
        toml.write_text('source = "rtl"\n', encoding="utf-8")
        from_file = Cfg.load(str(toml))
        apply_args(from_file, parser.parse_args(["--config", str(toml)]))
        overridden = Cfg.load(str(toml))
        apply_args(overridden, parser.parse_args(
            ["--config", str(toml), "--source", "sim"]))
        plain = Cfg()
        apply_args(plain, parser.parse_args([]))
        # The database options follow the configuration.  It used to be
        # fixed to "events/events.db" - whoever ran two instances with
        # separate directories got the same report from both.
        from .app import events_db
        eigen = Cfg()
        eigen.record.directory = "brams/events"
        ok &= _check("Ohne Angabe folgen die Berichte der Konfiguration",
                     events_db(eigen, "") == str(Path("brams/events")
                                                 / "events.db"),
                     events_db(eigen, ""))
        ok &= _check("Eine ausdrueckliche Angabe sticht sie",
                     events_db(eigen, "woanders.db") == "woanders.db",
                     "--daily PFAD bleibt PFAD")
        ok &= _check("Ohne Konfiguration bleibt es beim Alten",
                     events_db(Cfg(), "") == str(Path("events") / "events.db"),
                     "events/events.db wie bisher")
        # The option must remain distinguishable from "not given at all": it
        # is triggered via ``is not None``, and "" is not None.
        leer = parser.parse_args(["--daily"])
        gar_nicht = parser.parse_args([])
        ok &= _check("\"--daily\" ohne Wert bleibt von \"gar nicht\" trennbar",
                     leer.daily == "" and gar_nicht.daily is None,
                     "der leere Text loest aus, None nicht")

        ok &= _check("Signalquelle: Konfiguration sticht Vorgabe, "
                     "--source sticht beides",
                     from_file.source == "rtl" and overridden.source == "sim"
                     and plain.source == "sim",
                     "rtl aus der Datei, sim per Schalter, "
                     "sim ohne beides")

        # Half a coordinate: the report silently leaves the line out, and it
        # used to travel on as rx_lon=None into the geometry. Both must be
        # noticed before someone goes looking for it.
        import contextlib
        import io as _io

        def _lauf(**ort):
            cfg = Cfg()
            for k, v in ort.items():
                setattr(cfg.station, k, v)
            puffer = _io.StringIO()
            with contextlib.redirect_stdout(puffer):
                apply_args(cfg, parser.parse_args([]))
            return puffer.getvalue(), cfg

        nur_lat, c_lat = _lauf(lat=51.23)
        nur_lon, c_lon = _lauf(lon=6.79)
        ganz, c_ganz = _lauf(lat=51.23, lon=6.79)
        leer, c_leer = _lauf()
        ok &= _check("Eine halbe Koordinate wird gemeldet",
                     "lon is missing" in nur_lat and "lat is missing" in nur_lon,
                     "in beide Richtungen, mit Angabe, welche fehlt")
        ok &= _check("Vollstaendig und ganz leer melden nichts",
                     not ganz.strip() and not leer.strip(),
                     "kein Rauschen im Normalfall")
        ok &= _check("Die halbe Koordinate erbt ADS-B nicht",
                     c_lat.adsb.rx_lat is None and c_lon.adsb.rx_lat is None
                     and c_ganz.adsb.rx_lat == 51.23
                     and c_ganz.adsb.rx_lon == 6.79,
                     "rx_lat bleibt leer, statt mit rx_lon=None "
                     "weiterzuwandern")

        ok &= _check("Bundle-Kennung aus der Stationsadresse",
                     plist["CFBundleIdentifier"] == "org.example.meteorscan"
                     and _identifier("") == "org.meteorscan.scanner",
                     f"{plist['CFBundleIdentifier']} aus example.org")

        # Background service of the web interface: name from one's own
        # address, call with --serve, only written, not loaded
        from .bundle import make_web_service
        svc, label = make_web_service(root / "dienst", config="/pfad/c.toml",
                                      workdir=root, url="example.org",
                                      python="/irgendwo/.venv/bin/python")
        text = svc.read_bytes()
        if svc.suffix == ".plist":
            unit = plistlib.loads(text)
            args_ = unit["ProgramArguments"]
            fine = (unit["Label"] == label and unit["KeepAlive"] is True
                    and unit["StandardOutPath"].endswith("web.log"))
        else:
            args_ = text.decode().split("ExecStart=")[1].split("\n")[0].split()
            fine = b"Restart=always" in text
        ok &= _check("Hintergrunddienst fuer die Weboberflaeche",
                     label == "org.example.meteorscan.web" and fine
                     and args_[-1] == "--serve" and "/pfad/c.toml" in args_
                     and svc.name.startswith(label),
                     f"{svc.name}")
    return ok


def _noise_band(rng, rows: int, bins: int, floor: float = -95.0,
                quantise: bool = False) -> np.ndarray:
    """Noise with the statistics of a spectrogram.

    The power of a noise bin is exponentially distributed; in dB that gives
    a left-skewed distribution with a spread of about 5.6 dB.  Tested with a
    normal distribution, any statement about quantiles and medians would be
    worthless.
    """
    power = floor + 10.0 * np.log10(rng.exponential(1.0, size=(rows, bins)))
    if quantise:                      # as in the archive: 0.5 dB grid
        power = np.round(power * 2.0) / 2.0
    return power.astype(np.float32)


def test_noiselog() -> bool:
    """Noise floor series: grid, robustness, repeatability."""
    import sqlite3
    import tempfile

    from .config import NoiseConfig
    from .record.noiselog import NoiseLog

    ok = True
    rng = np.random.default_rng(11)
    bins, row_rate = 819, 11.71875
    freqs = np.linspace(-599.0, 599.0, bins)
    cfg = NoiseConfig(interval=60.0, min_rows=20.0)
    rows = int(row_rate * 300)                    # five minutes
    base = _noise_band(rng, rows, bins, -95.0)
    # Start five seconds before the full minute: the incomplete first
    # section is thus below min_rows and must be discarded instead of
    # getting into the series as a weak measurement.
    t0 = 1_800_000_055.0

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "events.db"

        def sweep(power):
            log = NoiseLog(db_path, freqs, row_rate, cfg)
            for i in range(len(power)):
                log.feed(t0 + i / row_rate, power[i])
            log.close()
            return log

        log = sweep(base)
        db = sqlite3.connect(db_path)
        stamps = [r[0] for r in db.execute("SELECT t FROM noise ORDER BY t")]
        floors = [r[0] for r in db.execute("SELECT floor_db FROM noise")]
        counts = [r[0] for r in db.execute("SELECT rows FROM noise")]

        ok &= _check("Abschnitte liegen auf dem Minutenraster",
                     all(t % 60.0 == 0 for t in stamps),
                     f"{len(stamps)} Abschnitte")
        ok &= _check("angebrochener erster Abschnitt wird verworfen",
                     len(stamps) == 5 and min(counts) > cfg.min_rows * row_rate,
                     f"{len(stamps)} von 6 behalten, kleinster "
                     f"{min(counts)} Zeilen")
        # The true noise floor: mean of the band median.  The quantile mean
        # lies systematically below the expected value of the exponential
        # distribution, so it is tested against the data itself, not against
        # -95.
        truth = float(np.median(base, axis=1).mean())
        err = max(abs(f - truth) for f in floors)
        ok &= _check("Noise Floor trifft den Bandmedian", err < 0.1,
                     f"groesste Abweichung {err:.3f} dB von {truth:.2f}")

        # A second pass over the same data must not double anything.
        sweep(base)
        again = db.execute("SELECT COUNT(*) FROM noise").fetchone()[0]
        ok &= _check("zweiter Lauf ueberschreibt statt zu verdoppeln",
                     again == len(stamps), f"{again} Zeilen")
        db.close()

    # A meteor occupies few bins - the noise floor must not budge.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "events.db"
        loud = base.copy()
        loud[100:140, 400:403] += 40.0            # strong echo, three bins
        log = NoiseLog(db_path, freqs, row_rate, cfg)
        for i in range(len(loud)):
            log.feed(t0 + i / row_rate, loud[i])
        log.close()
        db = sqlite3.connect(db_path)
        with_event = [r[0] for r in db.execute("SELECT floor_db FROM noise")]
        db.close()
    shift = max(abs(a - b) for a, b in zip(with_event, floors))
    ok &= _check("ein Meteor verschiebt den Noise Floor nicht", shift < 0.01,
                 f"{shift:.4f} dB bei 40 dB starkem Echo ueber drei Bins")

    # A broadband impulse raises the whole band - it should be counted.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "events.db"
        pulsed = base.copy()
        # One every hundred rows - at 11.7 rows/s that is about seven per
        # minute.
        hits = np.arange(50, len(pulsed), 100)
        pulsed[hits, :] += 6.0
        log = NoiseLog(db_path, freqs, row_rate, cfg)
        for i in range(len(pulsed)):
            log.feed(t0 + i / row_rate, pulsed[i])
        log.close()
        db = sqlite3.connect(db_path)
        impulses = [r[0] for r in db.execute("SELECT impulses FROM noise")]
        db.close()
    ok &= _check("Breitbandimpulse werden gezaehlt",
                 all(5.0 < r < 9.0 for r in impulses),
                 "je Minute " + ", ".join(f"{r:.1f}" for r in impulses))

    return ok


def test_noise_series() -> bool:
    """Evaluation of the series: gaps, drift, interference lines."""
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    from .config import NoiseConfig
    from .record.noiselog import NoiseLog
    from .report import noise as noisereport

    ok = True
    rng = np.random.default_rng(23)
    bins, row_rate = 819, 11.71875
    freqs = np.linspace(-599.0, 599.0, bins)
    cfg = NoiseConfig(interval=60.0, min_rows=20.0)

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "events.db"
        start = datetime(2026, 3, 1, tzinfo=timezone.utc).timestamp()
        # Five days, two hours each - with a rising noise floor and a gap on
        # the third day.  This tests that the drift over daily medians stays
        # robust.
        for day in range(5):
            if day == 2:
                continue
            log = NoiseLog(db_path, freqs, row_rate, cfg)
            for minute in range(120):
                power = _noise_band(rng, int(row_rate * 60),
                                    bins, -95.0 + 0.4 * day, quantise=True)
                # A fixed interference line, so that hot_bins has something
                # to find
                power[:, 600] += 9.0
                t = start + day * 86400 + minute * 60
                for i in range(len(power)):
                    log.feed(t + i / row_rate, power[i])
            log.close()

        series = noisereport.load(db_path)
        ok &= _check("Reihe wird vollstaendig gelesen", len(series) == 4 * 120,
                     f"{len(series)} Abschnitte, {series.hours:.1f} h")

        drift = series.drift_db_per_day()
        ok &= _check("Drift wird gefunden", abs(drift - 0.4) < 0.05,
                     f"{drift:+.3f} statt +0.400 dB/Tag, trotz Luecke am "
                     f"dritten Tag")

        hot = series.hot_bins()
        line_hz = float(freqs[600])
        ok &= _check("Stoerlinie wird gefunden",
                     bool(hot) and abs(hot[0][0] - line_hz) < 2.0,
                     f"{hot[0][0]:+.1f} Hz in {hot[0][1]} von {len(series)} "
                     f"Abschnitten" if hot else "nichts gefunden")

        # Counter-check: without a line nothing may be reported.  That is
        # the real test - an indicator that always responds is none.
        plain_db = Path(tmp) / "plain.db"
        log = NoiseLog(plain_db, freqs, row_rate, cfg)
        for minute in range(120):
            power = _noise_band(rng, int(row_rate * 60), bins, -95.0,
                                quantise=True)
            t = start + minute * 60
            for i in range(len(power)):
                log.feed(t + i / row_rate, power[i])
        log.close()
        plain = noisereport.load(plain_db)
        ok &= _check("reines Rauschen meldet keine Stoerlinie",
                     not plain.hot_bins(),
                     f"staerkste Ueberhoehung im Mittel "
                     f"{plain.line_db.mean():.2f} dB - das ist der Sockel, "
                     f"den eine feste dB-Schwelle faelschlich melden wuerde")

        # A database from an older version - without the column that was
        # added only later - must keep its series.  The first draft caught
        # the schema error and returned an empty series: 1341 measured
        # sections then looked as if nothing had ever been measured, and the
        # daily report left the section out without a comment.
        old_db = Path(tmp) / "alt.db"
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(old_db)
        keep = [c for c in noisereport.COLUMNS if c != "bins"] + ["utc"]
        dst.execute("CREATE TABLE noise (utc TEXT PRIMARY KEY, "
                    + ", ".join(f"{c} REAL" for c in keep if c != "utc") + ")")
        dst.executemany(
            f"INSERT INTO noise ({','.join(keep)}) VALUES "
            f"({','.join('?' * len(keep))})",
            src.execute(f"SELECT {','.join(keep)} FROM noise").fetchall())
        dst.commit()
        src.close()
        dst.close()
        old_series = noisereport.load(old_db)
        ok &= _check("Datenbank ohne die Bin-Spalte bleibt lesbar",
                     len(old_series) == len(series)
                     and not old_series.hot_bins(),
                     f"{len(old_series)} Abschnitte erhalten, Stoerlinien "
                     f"werden ohne Bin-Zahl nicht geraten")

        # Cut out a day and check the grid
        one = series.day(datetime.fromtimestamp(start, tz=timezone.utc).date())
        ok &= _check("Tagesausschnitt trifft den Tag", len(one) == 120,
                     f"{len(one)} Abschnitte")
        days, grid = series.grid()
        ok &= _check("Raster laesst die Luecke leer",
                     len(days) == 5 and np.isnan(grid[2]).all()
                     and np.isfinite(grid[0, :2]).all(),
                     f"{len(days)} Tage, dritter Tag "
                     f"{int(np.isnan(grid[2]).sum())}/24 leer")

        # Drawing must run through without an exception - both ways: with
        # the grid (several days) and without it (one day).
        import io as _io
        for label, data in (("mehrere Tage", series), ("ein Tag", one)):
            buf = _io.BytesIO()
            noisereport.write(buf, data, fmt="png")
            ok &= _check(f"Diagramm entsteht ({label})",
                         buf.getbuffer().nbytes > 10_000,
                         f"{buf.getbuffer().nbytes/1024:.0f} kB")

    return ok


def test_noise_scan() -> bool:
    """Adding from the archive: time window, skipping, equality."""
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    from .archive.writer import ArchiveWriter
    from .config import NoiseConfig
    from .dsp.spectrogram import SpectrumFrame
    from .report import noise as noisereport

    ok = True
    rng = np.random.default_rng(31)
    bins, row_rate = 400, 11.71875
    freqs = np.linspace(-300.0, 300.0, bins)
    cfg = NoiseConfig(interval=60.0, min_rows=20.0)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = root / "archive"
        db_path = root / "events.db"

        # Two days, two hours each, with different levels - so the result
        # shows which day was calculated.
        day0 = datetime(2026, 5, 4, 22, 0, tzinfo=timezone.utc).timestamp()
        starts = {day0: -95.0, day0 + 86400.0: -89.0}
        writer = ArchiveWriter(archive, freqs, row_rate, meta={})
        writer.start()
        for start, floor in starts.items():
            for k in range(int(row_rate * 7200)):
                power = (floor + 4.34 * np.log(rng.random(bins))
                         ).astype(np.float32)
                writer.push(SpectrumFrame(power, start + k / row_rate, freqs))
        writer.close()

        # Only the second day
        t0 = day0 + 86400.0
        added, seconds = noisereport.scan_archive(archive, db_path, cfg,
                                                  t0=t0, t1=t0 + 86400.0)
        series = noisereport.load(db_path)
        inside = ((series.t >= t0) & (series.t < t0 + 86400.0)).all()
        ok &= _check("Zeitfenster grenzt den Lauf ein",
                     added > 100 and inside,
                     f"{added} Abschnitte, {seconds/3600:.1f} h gerechnet, "
                     f"alle im gefragten Tag")

        # Second run over the same period: nothing left to do
        again, seconds_again = noisereport.scan_archive(
            archive, db_path, cfg, t0=t0, t1=t0 + 86400.0)
        ok &= _check("erfasste Stunden werden uebersprungen",
                     again == 0 and seconds_again == 0.0,
                     f"{again} Abschnitte, {seconds_again:.0f} s gerechnet - "
                     f"ohne das kostete jeder Tagesbericht das ganze Archiv")

        # ... but with refresh it is calculated, and the result is the same
        before = noisereport.load(db_path)
        noisereport.scan_archive(archive, db_path, cfg, t0=t0,
                                 t1=t0 + 86400.0, refresh=True)
        after = noisereport.load(db_path)
        same = (len(before) == len(after)
                and float(np.max(np.abs(before.floor_db - after.floor_db)))
                == 0.0)
        ok &= _check("refresh liefert dieselben Werte", same,
                     f"{len(after)} Abschnitte, Abweichung 0.000 dB")

        # The first day is still missing - the window left it out
        first = noisereport.load(db_path).between(day0, day0 + 7200.0)
        ok &= _check("der andere Tag blieb unberuehrt", first.empty,
                     "kein Abschnitt ausserhalb des Fensters")

        # Without a window it is added, and the levels differ the way they
        # were written.
        noisereport.scan_archive(archive, db_path, cfg)
        both = noisereport.load(db_path)
        low = both.between(day0, day0 + 7200.0).floor_db
        high = both.between(t0, t0 + 7200.0).floor_db
        gap = float(np.median(high) - np.median(low))
        ok &= _check("beide Tage in der Reihe, mit ihrem eigenen Pegel",
                     len(low) > 100 and abs(gap - 6.0) < 0.1,
                     f"{gap:+.2f} dB Unterschied, geschrieben waren +6.00")

        db = sqlite3.connect(db_path)
        doubled = db.execute("SELECT COUNT(*) - COUNT(DISTINCT t) "
                             "FROM noise").fetchone()[0]
        db.close()
        ok &= _check("keine doppelten Abschnitte", doubled == 0,
                     f"{len(both)} Abschnitte, {doubled} Dubletten")

    return ok


def test_alarm() -> bool:
    """Alert sound: waveform, file, and the bell in both states."""
    import json
    import subprocess
    import sys
    import tempfile
    import wave

    from .ui.alarm import (DECAY, LENGTH, OVERTONE_DB, PEAK, RATE, TONE,
                           samples, write_wav)

    w = samples()
    ok = _check("Der Ping hat die vorgesehene Laenge",
                len(w) == int(LENGTH * RATE)
                and abs(np.abs(w).max() - PEAK) < 1e-9,
                f"{1000 * len(w) / RATE:.0f} ms, Spitze {np.abs(w).max():.2f}")
    # A jump at the start or end *is* the click.  Both ends must be at zero,
    # and no step may stand out.
    schritt = float(np.abs(np.diff(w)).max())
    ok &= _check("Er beginnt und endet bei null",
                 abs(w[0]) < 1e-12 and abs(w[-1]) < 1e-12,
                 f"Anfang {w[0]:+.0e}, Ende {w[-1]:+.0e} - kein Knacken")
    # The largest step of a clean oscillation is that of the fastest partial
    # at full level: 2*pi*f/RATE times the amplitude.
    grenze = 2 * np.pi * 2 * TONE / RATE * PEAK * 1.3
    ok &= _check("Kein Sprung in der Kurve",
                 schritt < grenze,
                 f"groesster Schritt {schritt:.4f}, rechnerisch hoechstens "
                 f"{grenze:.4f}")

    spek = np.abs(np.fft.rfft(w * np.hanning(len(w))))
    frq = np.fft.rfftfreq(len(w), 1.0 / RATE)

    def pegel(ziel: float) -> float:
        i = int(np.argmin(np.abs(frq - ziel)))
        return 20 * np.log10(spek[max(0, i - 6):i + 6].max() / spek.max())

    ok &= _check("Grundton und Oktave sitzen richtig",
                 abs(pegel(TONE)) < 0.1
                 and abs(pegel(2 * TONE) - OVERTONE_DB) < 2.0,
                 f"{TONE:.0f} Hz {pegel(TONE):+.1f} dB, "
                 f"{2 * TONE:.0f} Hz {pegel(2 * TONE):+.1f} dB "
                 f"(gewollt {OVERTONE_DB:+.0f})")
    # The decay turns the beep into a stroke.
    i = int(DECAY * RATE)
    huelle = 20 * np.log10(np.abs(w[i - 100:i + 100]).max() / np.abs(w).max())
    ok &= _check("Er klingt ab, statt zu stehen",
                 -12.0 < huelle < -4.0,
                 f"nach einer Zeitkonstante ({1000 * DECAY:.0f} ms) "
                 f"{huelle:+.1f} dB")

    with tempfile.TemporaryDirectory() as tmp:
        datei = write_wav(Path(tmp) / "ping.wav")
        with wave.open(str(datei), "rb") as fh:
            form = (fh.getnchannels(), fh.getsampwidth(),
                    fh.getframerate(), fh.getnframes())
        ok &= _check("Die Datei ist ein brauchbares WAV",
                     form == (1, 2, RATE, len(w)),
                     f"{form[0]} Kanal, {8 * form[1]} Bit, {form[2]} Hz, "
                     f"{form[3]} Werte, {datei.stat().st_size / 1024:.0f} kB")

    # Qt in an interpreter of its own: neither a missing audio device nor a
    # missing window should knock anything over here. Returned as JSON, not
    # as a list of words: an error message contains spaces and would shift
    # an evaluation by position.
    code = (
        "import os, json; os.environ['QT_QPA_PLATFORM']='offscreen';\n"
        "from PyQt6 import QtWidgets;\n"
        "app = QtWidgets.QApplication([]);\n"
        "from meteorscan.ui.alarm import Alarm, bell_icon, BELL;\n"
        "a = Alarm(False);\n"
        "aus = a.play();\n"
        "a.enabled = True;\n"
        "an = a.play();\n"
        "b = [bell_icon(x).pixmap(BELL, BELL).toImage() for x in (True, False)];\n"
        "print('ERGEBNIS' + json.dumps({'da': a.available, 'fehler': a.error,"
        " 'aus': aus, 'an': an, 'anders': b[0] != b[1],"
        " 'kante': b[0].size().width()}))")
    lauf = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, timeout=120)
    zeile = [z for z in lauf.stdout.splitlines() if z.startswith("ERGEBNIS")]
    if not zeile:
        ok &= _check("Qt-Teil laesst sich pruefen", False,
                     (lauf.stderr or "keine Ausgabe")[-160:])
    else:
        r = json.loads(zeile[0][len("ERGEBNIS"):])
        ok &= _check("Ohne Audiogeraet faellt hoechstens der Ton aus",
                     lauf.returncode == 0,
                     f"angelegt: {r['da']}, Fehler: {r['fehler'] or 'keiner'}")
        ok &= _check("Abgeschaltet bleibt er stumm",
                     r["aus"] is False and r["an"] is r["da"],
                     "play() meldet, ob wirklich gespielt wurde")
        ok &= _check("Die Glocke unterscheidet ihre Zustaende",
                     r["anders"] is True and r["kante"] == 64,
                     "an und aus sind nicht dasselbe Bild - der "
                     "ausgeschaltete Zustand ist durchgestrichen, "
                     "nicht bloss blasser")
    return ok


def test_lazy_qt() -> bool:
    """The headless path must not load Qt.

    In an interpreter of its own, because in the running self-test the
    interface has long been imported - the question could no longer be
    answered here.
    """
    import subprocess
    import sys

    def count(code: str) -> int:
        out = subprocess.run(
            [sys.executable, "-c",
             "import sys;" + code +
             ";print(len([m for m in sys.modules "
             "if m.startswith(('PyQt', 'pyqtgraph'))]))"],
            capture_output=True, text=True)
        return int(out.stdout.strip() or -1)

    # The alert sound belongs to the interface.  Headless, neither it nor
    # the multimedia module behind it may be loaded - a night run on a
    # computer without sound output should not even ask for it.
    still = int(subprocess.run(
        [sys.executable, "-c",
         "import sys, meteorscan.app;"
         "print(len([m for m in sys.modules "
         "if 'ui.alarm' in m or 'Multimedia' in m]))"],
        capture_output=True, text=True).stdout.strip() or -1)
    ok0 = _check("Kopflos bleibt der Hinweiston ungeladen", still == 0,
                 f"{still} Ton-Module nach 'import meteorscan.app'")

    headless = count("import meteorscan.app")
    report = count("import meteorscan.report.daily, meteorscan.ui.icon")
    web = count("import meteorscan.web")
    gui = count("from meteorscan.ui import MainWindow")

    ok = ok0 and _check("Kopfloser Lauf kommt ohne Qt aus", headless == 0,
                f"{headless} Qt-Module nach 'import meteorscan.app'")
    ok &= _check("Bericht und Icon ebenso", report == 0,
                 f"{report} Qt-Module - matplotlib und PIL reichen")
    ok &= _check("Die Weboberflaeche ebenso", web == 0,
                 f"{web} Qt-Module nach 'import meteorscan.web'")
    ok &= _check("Die Oberflaeche laedt Qt weiterhin", gui > 20,
                 f"{gui} Qt-Module, sobald MainWindow geholt wird")
    return ok


def test_web() -> bool:
    """Web interface: reads correctly, serves only what is released, does not
    write.

    Against a real server on a free port, but in a directory of its own -
    the running scanner and its database stay out of it.
    """
    import http.client
    import sqlite3
    import sys
    import tempfile
    import threading
    from datetime import datetime, timedelta, timezone

    from .record.recorder import SCHEMA
    from .web import ReportJob, Station, lan_client, make_server
    from .web.server import Scheduler
    from datetime import date

    def station_pages_charts(server):
        return server.RequestHandlerClass.pages.charts

    ok = _check("Heimnetz wird erkannt",
                all(lan_client(a) for a in ("192.168.1.5", "10.0.0.2",
                                            "127.0.0.1", "::1",
                                            "::ffff:192.168.178.20",
                                            "fe80::1%en0")),
                "192.168/16, 10/8, Loopback, IPv4 in IPv6, Link-local")
    ok &= _check("Fremde Absender werden abgewiesen",
                 not any(lan_client(a) for a in ("8.8.8.8", "2a00:1450::1",
                                                 "kein-ip")))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "config.toml").write_text("geheim = 1\n")
        events = root / "events"
        now = datetime.now(timezone.utc)
        day = now.date().isoformat()
        folder = events / day / "120000_000"
        folder.mkdir(parents=True)
        (folder / "spectro.png").write_bytes(b"\x89PNG" + bytes(60))
        wav = bytes(range(256)) * 4
        (folder / "audio.wav").write_bytes(wav)
        (folder / "iq.npz").write_bytes(bytes(100))
        db = sqlite3.connect(events / "events.db")
        db.executescript(SCHEMA)
        rows = [(now - timedelta(minutes=10), "underdense", folder),
                (now - timedelta(minutes=5), "overdense", folder),
                (now - timedelta(minutes=3), "aircraft", folder),
                (now - timedelta(hours=3), "underdense", folder),
                (now - timedelta(hours=30), "underdense", folder)]
        for stamp, kind, path in rows:
            db.execute(
                "INSERT INTO events (utc, t_start, duration, kind, "
                "peak_snr_db, peak_freq, f_min, f_max, doppler_slope, "
                "bandwidth_hz, n_frames, path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (stamp.isoformat(), stamp.timestamp(), 0.3, kind, 17.0,
                 -40.0, -41.0, -39.0, 0.0, 1.5, 4,
                 str(path.relative_to(root))))
        db.commit()
        db.close()
        archive = root / "archive" / day
        archive.mkdir(parents=True)
        current = archive / f"{now.hour:02d}.bin"
        current.write_bytes(bytes(1000))
        report_dir = root / "report"
        report_dir.mkdir()
        (report_dir / "daily_2026-08-24.html").write_text("<p>alt</p>")
        (root / "scanner.log").write_text(
            "\n===== 2026-08-24 =====\n[watchdog] Quelle wird neu gestartet\n"
            "\n===== heute =====\nRTL-SDR #0 laeuft\n")

        cfg = Config()
        cfg.archive.enabled = True
        station = Station(cfg, root)
        st = station.status()
        ok &= _check("Status zaehlt nur Meteore von heute",
                     st["total_today"] == (3 if rows[3][0].date() == now.date()
                                           else 2) and st["last_hour"] == 2,
                     f"heute {st['total_today']}, letzte Stunde "
                     f"{st['last_hour']}, Flugzeug nicht mitgezaehlt")
        ok &= _check("Frisches Archiv heisst: empfaengt", st["live"],
                     f"Datei {st['archive']['age']:.0f} s alt")
        ok &= _check("Alter Watchdog-Neustart zaehlt nicht mit",
                     st["watchdog"] == 0 and st["log"] == ["RTL-SDR #0 laeuft"],
                     "nur der Abschnitt seit dem letzten Start")
        old = time.time() - 120
        os.utime(current, (old, old))
        ok &= _check("Stehendes Archiv heisst: steht",
                     not station.status()["live"], "120 s ohne neue Zeile")
        hours = station.hourly(day)
        ok &= _check("Stundenrate fuer die Liveansicht",
                     sum(hours) == st["total_today"],
                     f"{sum(hours)} Meteore auf 24 Stunden verteilt")

        job = ReportJob(lambda tag: [sys.executable, "-c",
                                     f"print('bericht {tag}')"])
        server = make_server(station, job, "127.0.0.1", 0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def get(path, headers=None, method="GET", body=None):
            con = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            con.request(method, path, body=body, headers=headers or {})
            resp = con.getresponse()
            data = resp.read()
            con.close()
            return resp.status, dict(resp.getheaders()), data

        try:
            code, _, page = get("/")
            ok &= _check("Statusseite wird ausgeliefert",
                         code == 200 and b"Overdense" in page
                         and b"spectro.png" in page, f"HTTP {code}")
            # The same large view as in the daily report: frame, script and
            # cards with metadata and sound that the script serves.
            ok &= _check("Startseite oeffnet Bilder in der Grossansicht",
                         b'id="lightbox"' in page and b"lb-next" in page
                         and b"js-info" in page and b"facts-table" in page
                         and b'<audio preload="none" src="/file/' in page
                         and b"js-wav" in page and b"lb-wav" in page,
                         "wie im Tagesbericht")
            ok &= _check("Startseite zeigt nur die letzten 24 Stunden",
                         b"#5</span>" not in page and b"#1</span>" in page,
                         "Meteor von vor 30 h nur unter Tage")
            ok &= _check("Aussortiertes steht nicht in der Galerie",
                         b"Aircraft" not in page
                         and all(e["kind"] != "aircraft"
                                 for e in station.events()),
                         "dieselbe Auswahl wie im Tagesbericht")
            code, _, page = get(f"/day/{day}")
            # The tile for rejected events at the top rightly names the
            # aircraft; only the section between the headings is checked.
            gallery, _, rest = (page.partition(b"<h2>Meteors</h2>")[2]
                                .partition(b"<h2>Rejected</h2>"))
            ok &= _check("Tagesansicht trennt Meteore und Aussortiertes",
                         code == 200 and b"Aircraft" not in gallery
                         and b"Aircraft" in rest,
                         "Flugzeug nur in der Tabelle darunter")
            tage = station.days()
            ok &= _check("Tagesliste zaehlt Meteore und Aussortiertes getrennt",
                         tage and tage[0][2] == 1, f"{tage[:1]}")
            code, _, data = get("/status.json")
            ok &= _check("Status als JSON",
                         code == 200 and "live" in json.loads(data))
            rel = f"/file/events/{day}/120000_000/audio.wav"
            code, hdr, data = get(rel, {"Range": "bytes=10-19"})
            ok &= _check("Audio mit Byte-Bereich (fuer Safari)",
                         code == 206 and data == wav[10:20]
                         and hdr.get("Content-Range") ==
                         f"bytes 10-19/{len(wav)}", f"HTTP {code}")
            blocked = [get(p)[0] for p in (
                "/file/config.toml", "/file/events/../config.toml",
                "/file/events/%2e%2e/config.toml",
                f"/file/events/{day}/120000_000/iq.npz",
                "/file/events/events.db")]
            ok &= _check("Konfiguration, Rohdaten und Datenbank bleiben zu",
                         blocked == [404] * 5, f"{blocked}")
            code, _, _ = get("/reports", method="POST", body="day=today",
                             headers={"Content-Type":
                                      "application/x-www-form-urlencoded"})
            ok &= _check("Bericht nur vom eigenen Formular", code == 403,
                         "ohne Origin abgewiesen")
            code, _, _ = get("/reports", method="POST", body="day=today",
                             headers={"Origin": "http://boese.example",
                                      "Content-Type":
                                      "application/x-www-form-urlencoded"})
            ok &= _check("Fremde Seite darf keinen Bericht anstossen",
                         code == 403)
            code, _, page = get("/reports", method="POST",
                                body="day=&day=2026-08-24",
                                headers={"Origin": f"http://127.0.0.1:{port}",
                                         "Host": f"127.0.0.1:{port}",
                                         "Content-Type":
                                         "application/x-www-form-urlencoded"})
            for _ in range(100):
                if job.state()["last"]:
                    break
                time.sleep(0.05)
            last = job.state()["last"] or {}
            ok &= _check("Bericht vom eigenen Formular laeuft",
                         code == 200 and last.get("ok")
                         and last.get("text") == ["bericht 2026-08-24"],
                         f"{last.get('text')}")
            # Statistics: the same selection as everywhere (aircraft not
            # counted), charts as real PNG, table as an attachment. The
            # archive in the test project is a broken file without a sidecar
            # file - the page must stand anyway.
            von = (now - timedelta(days=2)).date().isoformat()
            q = f"?start={von}&end={day}"
            code, _, page = get("/statistics" + q)
            ok &= _check("Statistik-Seite steht",
                         code == 200 and b'href="/statistics"' in page
                         and b"timeline.png" in page
                         and b"colorgramme.png" in page
                         and b"days.png" in page, f"HTTP {code}")
            from .web.stats import Window
            r = station_pages_charts(server).range(Window(
                date.fromisoformat(von), date.fromisoformat(day)))
            want = sum(1 for t, k, _ in rows
                       if k != "aircraft" and t.date().isoformat() >= von)
            ok &= _check("Statistik zaehlt nur Meteore",
                         int(r.total.sum()) == want,
                         f"{int(r.total.sum())} von {want}, ohne Flugzeug")
            pngs = [get(f"/statistics/{n}.png" + q) for n in
                    ("timeline", "days", "colorgramme", "distributions")]
            ok &= _check("Statistik-Diagramme sind PNG",
                         all(c == 200 and d[:4] == b"\x89PNG"
                             for c, _, d in pngs),
                         ", ".join(f"{len(d) // 1000} kB" for _, _, d in pngs))
            code, head, data = get("/statistics/days.png" + q + "&dl=1")
            ok &= _check("Diagramm laesst sich herunterladen",
                         "attachment" in head.get("Content-Disposition", ""),
                         head.get("Content-Disposition", ""))
            code, head, data = get("/statistics/hours.csv" + q)
            lines = data.decode().splitlines()
            ok &= _check("Stundentabelle als CSV",
                         code == 200 and len(lines) == 1 + 3 * 24
                         and lines[0].startswith("date;hour_utc;")
                         and "attachment" in head.get("Content-Disposition",
                                                      ""),
                         f"{len(lines) - 1} Stunden")
            code, head, data = get("/statistics/events.csv" + q)
            lines = data.decode().splitlines()
            ok &= _check("Ereignisliste als CSV",
                         code == 200 and len(lines) == 1 + want
                         and "aircraft" not in data.decode(),
                         f"{len(lines) - 1} Meteore, ohne Flugzeug")
            # The test project has no noise series: then no image, but a
            # sentence instead of a broken frame.
            code, _, _ = get("/statistics/noise.png" + q)
            ok &= _check("Ohne Rauschreihe kein Rauschbild",
                         code == 404 and b"No noise series" in page,
                         f"HTTP {code}")
            # Rejected: empty table, filled table, no table
            ok &= _check("Ohne Aussortiertes ein Satz",
                         b"Nothing was rejected" in page
                         and get("/statistics/rejected.png" + q)[0] == 404)
            db = sqlite3.connect(events / "events.db")
            stamp = now - timedelta(hours=1)
            db.execute(
                "INSERT INTO rejected (utc, t_start, duration, kind,"
                " peak_snr_db, peak_freq, f_min, f_max, doppler_slope,"
                " bandwidth_hz, n_frames, reason) VALUES"
                " (?,?,?,?,?,?,?,?,?,?,?,?)",
                (stamp.isoformat(), stamp.timestamp(), 60.0, "aircraft",
                 22.0, 120.0, 100.0, 140.0, -2.0, 3.0, 700, "class"))
            db.commit()
            db.close()
            code, _, page2 = get("/statistics" + q)
            c_img, _, img_ = get("/statistics/rejected.png" + q)
            c_csv, _, csv_ = get("/statistics/rejected.csv" + q)
            ok &= _check("Aussortiertes mit Diagramm und CSV",
                         b"1 rejected" in page2 and c_img == 200
                         and img_[:4] == b"\x89PNG"
                         and len(csv_.decode().splitlines()) == 2,
                         f"HTTP {c_img}, {c_csv}")
            c_z, _, img_z = get("/statistics/series.png" + q)
            ok &= _check("SNR und Dauer als Zeitreihe",
                         c_z == 200 and img_z[:4] == b"\x89PNG"
                         and b"series.png" in page2, f"HTTP {c_z}")
            db = sqlite3.connect(events / "events.db")
            db.execute("DROP TABLE rejected")
            db.commit()
            db.close()
            _, _, page3 = get("/statistics" + q)
            ok &= _check("Alter Scanner ohne Tabelle: Hinweis statt Fehler",
                         b"at its next start" in page3)

            # Comparison of years: with only one year a sentence instead of
            # a chart with one line; with two a real image.
            code, _, _ = get("/statistics/years.png" + q)
            ok &= _check("Jahresvergleich wartet aufs zweite Jahr",
                         code == 404 and b"is so far available from" in page,
                         f"HTTP {code}")
            from .web.stats import chart_years, shift_year
            charts = station_pages_charts(server)
            win = Window(date.fromisoformat(von), date.fromisoformat(day))
            w = [(2025, charts.range(win)), (2026, charts.range(win))]
            img = chart_years(w, charts.theme, "viridis", "Test")
            from .web.stats import events
            ok &= _check("Jahresvergleich zeichnet mehrere Jahre",
                         img[:4] == b"\x89PNG"
                         and shift_year(date(2024, 2, 29), 2025)
                         == date(2025, 2, 28),
                         "29.02. wird im Gemeinjahr zum 28.02.")
            monat = day[:7]
            code, head, data = get(f"/statistics/rmob.txt?month={monat}")
            rows_ = data.decode().splitlines()
            y_, m_ = int(monat[:4]), int(monat[5:])
            tage = (date(y_ + m_ // 12, m_ % 12 + 1, 1)
                    - date(y_, m_, 1)).days
            ok &= _check("RMOB-Monatsdatei zum Herunterladen",
                         code == 200 and len(rows_) == tage + 2
                         and f'RMOB{m_:02d}{y_:04d}.TXT' in
                         head.get("Content-Disposition", "")
                         and b"RMOB monthly file" in page,
                         f"{tage} Tage plus Kopf und Summe")
            code, _, _ = get("/statistics/rmob.txt?month=2026-13")
            ok &= _check("Unsinniger Monat wird abgewiesen", code == 404)
            code, _, _ = get("/statistics/../config.toml")
            code2, _, _ = get("/statistics/geheim.png")
            ok &= _check("Statistik liefert nur ihre Diagramme",
                         code == 404 and code2 == 404, f"{code}, {code2}")
            from .web.server import MAX_DAYS, stats_range
            def span_of(**kw):
                w, n = stats_range({k: [v] for k, v in kw.items()})
                return w.first, w.last, n

            a, b, n = span_of(start="2026-12-10", end="2026-12-01")
            c, d, m = span_of(start="2020-01-01", end="2026-12-01")
            e, f, k = span_of(start="quatsch")

            # Time of day: full hours, a night across midnight, and what
            # does not work out is adjusted with a note.
            def hours_of(**kw):
                w, n = stats_range({k: [v] for k, v in kw.items()})
                return (f"{w.start:%d.%H}-{w.end:%d.%H}", w.hours, bool(n))

            D = dict(start="2026-12-13", end="2026-12-14")
            E = dict(start="2026-12-13", end="2026-12-13")
            got = [hours_of(**D), hours_of(**D, start_hour="18", end_hour="6"),
                   hours_of(**D, start_hour="24", end_hour="24"),
                   hours_of(**D, start_hour="3", end_hour="0"),
                   hours_of(**E, start_hour="18", end_hour="6"),
                   hours_of(**E, start_hour="7", end_hour="7"),
                   hours_of(**D, start_hour="99"),
                   hours_of(start="2026-12-14", end="2026-12-13",
                            start_hour="6", end_hour="18")]
            want = [("13.00-15.00", 48, False), ("13.18-14.06", 12, False),
                    ("14.00-15.00", 24, False), ("13.03-14.00", 21, False),
                    ("13.06-13.18", 12, True), ("13.07-13.08", 1, True),
                    ("13.00-15.00", 48, True), ("13.18-14.06", 12, False)]
            ok &= _check("Uhrzeit grenzt auf volle Stunden ein", got == want,
                         "Nacht ueber Mitternacht, vertauscht, unlesbar"
                         if got == want else f"{got}")
            # The same meteors, split at the hour of the latest one: both
            # halves together give all of them again.
            full = charts.range(win)
            i_, h_ = (int(v[-1]) for v in np.nonzero(full.total))
            cut = win.first + timedelta(days=i_)
            parts = [Window(cut, win.last, h_, 24)]
            if i_ or h_:
                parts.append(Window(win.first, cut, 0, h_) if h_ else
                             Window(win.first, cut - timedelta(days=1)))
            n_r = [int(charts.range(p).total.sum()) for p in parts]
            n_e = [len(events(charts.db_path, p)["utc"]) for p in parts]
            qh = "?" + parts[0].query
            code, _, pageh = get("/statistics" + qh)
            _, head, data = get("/statistics/hours.csv" + qh)
            pics = [get(f"/statistics/{c}.png" + qh)[2][:4] for c in
                    ("timeline", "days", "colorgramme", "distributions",
                     "series")]
            ok &= _check("Uhrzeit gilt fuer Zahlen, Diagramme und CSV",
                         code == 200 and n_r == n_e
                         and sum(n_r) == int(full.total.sum())
                         and 0 < n_r[0]
                         and len(data.decode().strip().splitlines())
                         == parts[0].hours + 1
                         and set(pics) == {b"\x89PNG"}
                         and b'name="start_hour"' in pageh
                         and parts[0].query.replace("&", "&amp;").encode()
                         in pageh,
                         f"{n_r} von {int(full.total.sum())} Meteoren")
            ok &= _check("Zeitraum wird zurechtgerueckt",
                         (a, b) == (date(2026, 12, 1), date(2026, 12, 10))
                         and (d - c).days + 1 == MAX_DAYS and m
                         and k and (f - e).days == 6,
                         "vertauscht, zu lang, unlesbar")
            ok &= _check("Unsinniger Tag wird nicht ausgefuehrt",
                         job.start("; rm -rf /") == "invalid day")
        finally:
            server.shutdown()
            server.server_close()

        started = []
        fake = type("J", (), {"state": lambda self: {"running": None},
                              "start": lambda self, t: started.append(t)})()
        sched = Scheduler(station, fake, "00:15", 0)
        t = datetime(2026, 12, 13, 0, 10, tzinfo=timezone.utc)
        sched.tick(t)
        sched.tick(t.replace(minute=16))
        sched.tick(t.replace(minute=46))
        ok &= _check("Vortag wird einmal nach 00:15 UTC geschrieben",
                     started == ["2026-12-12"], f"{started}")
        started.clear()
        sched = Scheduler(station, fake, "", 30)
        for minute in (0, 10, 31):
            sched.tick(t.replace(hour=20, minute=minute))
        ok &= _check("report_every = 30 rechnet heute alle 30 min",
                     started == ["2026-12-13", "2026-12-13"], f"{started}")
    return ok


def test_sim_paths() -> bool:
    """The simulator never writes to the real database.

    On 2026-12-12 there were two artificial meteors among the real ones
    because a simulator run without --config took the default events/.
    """
    from .app import (SIM_ARCHIVE, SIM_EVENTS, apply_args, build_parser,
                      events_db, sim_paths)

    def setup(*argv):
        args = build_parser().parse_args(list(argv))
        cfg = Config()
        cfg.archive.enabled = True
        apply_args(cfg, args)
        return cfg, args

    cfg, args = setup()
    sim_paths(cfg, args)
    ok = _check("Simulator schreibt nach events-sim/ und archive-sim/",
                cfg.record.directory == SIM_EVENTS
                and cfg.archive.directory == SIM_ARCHIVE,
                f"{cfg.record.directory}, {cfg.archive.directory}")
    cfg, args = setup("--events", "probe", "--archive", "probe-archiv")
    sim_paths(cfg, args)
    ok &= _check("Ausdrueckliches --events/--archive sticht",
                 cfg.record.directory == "probe"
                 and cfg.archive.directory == "probe-archiv")
    cfg, args = setup("--daily")
    ok &= _check("Bericht liest weiter die echte Datenbank",
                 events_db(cfg, "") == str(Path("events") / "events.db"),
                 "auch wenn die Konfiguration keine Quelle nennt")
    return ok


def test_showers() -> bool:
    """Radiant model: geometry, calendar, and a shower put in and found."""
    from datetime import datetime, timezone

    from .report import showers

    ok = True
    tx, rx = (47.348, 5.5151), (51.23, 6.79)
    gem = next(s for s in showers.SHOWERS if s.code == "GEM")

    # IMO calendar 2026: maximum on December 14 at 14 h UT.  Almanac:
    # sidereal time in Greenwich on 2000-01-01 at 12 h UT is 280.46 deg.
    when = datetime(2026, 12, 14, 14, tzinfo=timezone.utc).timestamp()
    lon = float(showers.solar_longitude([when])[0])
    ok &= _check("Solar longitude matches the published maximum",
                 abs(lon - gem.peak) < 0.05, f"{lon:.2f} deg")
    noon = datetime(2000, 1, 1, 12, tzinfo=timezone.utc).timestamp()
    ok &= _check("Sidereal time",
                 abs(float(showers.sidereal_angle([noon])[0]) - 280.4606)
                 < 1e-3)

    # No echo without a trail: the radiant must be up somewhere between.
    # The Geminids sink to only 8 deg below the horizon here.
    curve = np.array(showers.diurnal_curve(gem.ra, gem.dec, gem.population,
                                           tx, rx))
    theta = np.arange(len(curve)) * 360.0 / len(curve)
    mid = showers._unit(49.35, 6.1)
    height = np.array([mid @ showers._unit(gem.dec, gem.ra - a)
                       for a in theta])
    ok &= _check("No rate while the radiant is well below the horizon",
                 (height < -0.13).any()
                 and curve[height < -0.13].max() == 0.0
                 and curve.max() == 1.0)
    south = showers.diurnal_curve(0.0, -80.0, 2.5, tx, rx)
    ok &= _check("A radiant that never rises yields nothing",
                 max(south) == 0.0)

    # Put a known shower into pure chance and take it out again.
    rng = np.random.default_rng(11)
    t = showers.hours(datetime(2026, 12, 11, tzinfo=timezone.utc), 8 * 24)
    cover = np.ones(len(t))
    cover[:17] = 0.0
    used = cover > 0.2
    stream = 14.0 * showers.expected(gem, t, tx, rx) * cover
    y = rng.poisson(3.0 * cover + stream)
    got = showers.fit(gem, t, y, cover, used, tx, rx)
    ok &= _check("A shower put in is found again",
                 got.clear and abs(got.share - stream.sum())
                 < 3.0 * got.share_error,
                 f"{got.share:.0f} +- {got.share_error:.0f}, "
                 f"put in {stream.sum():.0f}")
    ok &= _check("Background and shower add up to the counts",
                 abs(((got.background + got.stream) * cover)[used].sum()
                     - y.sum()) < 0.01 * y.sum())
    false = sum(showers.fit(gem, t, rng.poisson(5.0 * cover), cover, used,
                            tx, rx).clear for _ in range(40))
    ok &= _check("Pure chance is not called a shower", false == 0,
                 f"{false} of 40 runs")
    summer = showers.hours(datetime(2026, 6, 25, tzinfo=timezone.utc), 72)
    ok &= _check("The right shower is picked, or none",
                 showers.strongest(t) is gem
                 and showers.strongest(summer) is None)
    return ok


def test_restart_marks() -> bool:
    """The web page recognizes restarts by the words the pipeline prints."""
    from pathlib import Path

    from .web.server import RESTART_MARKS

    source = Path(__file__).with_name("dsp") / "pipeline.py"
    return _check("Web page knows the wording of a source restart",
                  RESTART_MARKS[0] in source.read_text(encoding="utf-8"),
                  RESTART_MARKS[0])


def test_language() -> bool:
    """Every text has a German entry with the same fields, and none is stale."""
    import ast
    import re
    from pathlib import Path

    from . import i18n
    from .locales.de import TEXTS
    from .report.daily import KIND_LABELS, kind_label

    def fields(text: str) -> set:
        return set(re.findall(r"\{(\w+)", text))

    used = set(KIND_LABELS.values())
    root = Path(__file__).resolve().parent
    for path in root.rglob("*.py"):
        if path.name in ("selftest.py", "i18n.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "tr" and node.args
                    and isinstance(node.args[0], ast.Constant)):
                used.add(node.args[0].value)
    missing = sorted(used - TEXTS.keys())
    stale = sorted(TEXTS.keys() - used)
    wrong = sorted(k for k in used & TEXTS.keys()
                   if fields(k) != fields(TEXTS[k]))
    ok = _check("German catalogue is complete",
                not missing and not stale and not wrong,
                f"{len(used)} texts" if not (missing or stale or wrong)
                else f"missing {missing[:3]}, stale {stale[:3]}, "
                     f"fields {wrong[:3]}")
    before = i18n.language()
    try:
        i18n.set_language("de")
        german = kind_label("aircraft"), i18n.decimal("1.5")
        i18n.set_language("en")
        english = kind_label("aircraft"), i18n.decimal("1.5")
        try:
            i18n.set_language("xx")
            refused = False
        except ValueError:
            refused = i18n.language() == "en"
    finally:
        i18n.set_language(before)
    ok &= _check("Language switches, unknown ones are refused",
                 german == ("Flugzeug", "1,5")
                 and english == ("Aircraft", "1.5") and refused)
    return ok


def run(seconds: float = 6.0) -> int:
    # The expected texts are English, whatever the configuration says.
    from .i18n import set_language
    set_language("en")
    print("Selbsttest Signalkette")
    results = [test_decimator_block_invariance(),
               test_ddc_frequency(),
               test_pipeline_live(seconds),
               test_detector(),
               test_recorder(),
               test_archive(),
               test_archive_rotation(),
               test_archive_conflict(),
               test_archive_failure(),
               test_watchdog(),
               test_heading(),
               test_plot3d(),
               test_beacon(),
               test_beacon_column(),
               test_theme(),
               test_logo(),
               test_icon(),
               test_alarm(),
               test_lazy_qt(),
               test_noise_lock(),
               test_noiselog(),
               test_noise_series(),
               test_noise_scan(),
               test_broadband(),
               test_report(),
               test_coverage(),
               test_daily(),
               test_daily_plot3d(),
               test_adsb_geometry(),
               test_adsb_matcher(),
               test_calibration(),
               test_web(),
               test_language(),
               test_restart_marks(),
               test_showers(),
               test_sim_paths()]
    ok = all(results)
    print("Ergebnis:", "alles gruen" if ok else "FEHLER")
    return 0 if ok else 1

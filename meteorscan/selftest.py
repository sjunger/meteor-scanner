"""Numerical self-tests of the signal chain (no GUI, no hardware)."""
from __future__ import annotations

import base64
import contextlib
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
    return _check("Decimator is independent of the block size", err < 1e-6,
                  f"max. deviation {err:.2e}, {n} samples")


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
    return _check("DDC maps a tone to the right offset", abs(peak - tone) < 1.5,
                  f"expected {tone:.1f} Hz, measured {peak:.2f} Hz")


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
    ok = _check("Row rate is right", rate_ok,
                f"{len(frames)} rows in {seconds:.0f} s, expected "
                f"~{expected:.0f} (after {fill:.2f} s of warm-up)")

    if frames:
        power = np.stack([f.power_db for f in frames])
        noise = float(np.median(power))
        snr = float(power.max() - noise)
        ok &= _check("Simulated meteors are visible", snr > 10.0,
                     f"strongest bin {snr:.1f} dB above the noise")
        span = frames[-1].timestamp - frames[0].timestamp
        ok &= _check("Time stamps run with real time", abs(span - seconds) < 1.5,
                     f"{span:.2f} s over {seconds:.0f} s of measurement")
    ok &= _check("No overload", st.load < 0.8 and st.blocks_dropped == 0,
                 (f"load {st.load*100:.0f} %, {st.blocks_dropped} blocks "
                  "dropped"))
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

    ok = _check("Detector finds strong events", recall_strong >= 0.90,
                f"{recall_strong*100:.0f} % of {len(strong)} above 30 dB")
    ok &= _check("Detector finds medium events", recall_mid >= 0.75,
                 f"{recall_mid*100:.0f} % of {len(mid)} between 20 and 30 dB")
    ok &= _check("Hardly any false alarms", per_hour <= 20.0,
                 f"{per_hour:.0f} per hour, measured over {minutes:.0f} min")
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
        ok = _check("Event folders written", len(folders) == 1,
                    f"{len(folders)} found, {rec.written} file sets")
        if folders:
            base = folders[0].parent
            names = sorted(p.name for p in base.iterdir())
            ok &= _check("All parts present",
                         {"spectro.png", "audio.wav", "iq.npz", "meta.json",
                          "trace.npz"} <= set(names), ", ".join(names))
            meta = json.loads((base / "meta.json").read_text())
            ok &= _check("The time before the trigger is in the section",
                         meta["iq_t0"] <= event.t_start - 1.9,
                         f"IQ begins {event.t_start - meta['iq_t0']:.2f} s "
                         "before the event")
        db = sqlite3.connect(Path(tmp) / "events.db")
        rows = db.execute("SELECT kind, peak_snr_db FROM events").fetchall()
        db.close()
        ok &= _check("Database entry created", len(rows) == 1, str(rows))
        db = sqlite3.connect(Path(tmp) / "events.db")
        gone = db.execute("SELECT kind, reason FROM rejected ORDER BY t_start"
                          ).fetchall()
        db.close()
        ok &= _check("Rejected events are in rejected as key figures",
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
        ok &= _check("A flood of rejected events stays bounded",
                     flood.rejected_logged == REJECTED_BACKLOG
                     and not flood.errors,
                     f"{flood.rejected_logged} of {REJECTED_BACKLOG + 500} "
                     "entered")
        cfg3 = RecordConfig(directory=str(Path(tmp) / "aus"),
                            log_skipped=False)
        quiet = Recorder(cfg3, fs, freqs, row_rate)
        quiet.start()
        quiet.submit(_replace(event, kind="carrier"))
        quiet.close()
        ok &= _check("log_skipped = false writes nothing",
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
        ok = _check("Archive file created", len(paths) == 1,
                    f"{len(paths)} file(s), {writer.dropped} rows dropped")
        if not paths:
            return False
        reader = ArchiveReader(paths[0])
        ok &= _check("Number of rows is right", reader.rows == len(original),
                     f"{reader.rows} of {len(original)}")
        times, power = reader.spectrogram()
        dt = float(np.max(np.abs(times - np.array([f.timestamp for f in original]))))
        ok &= _check("Time stamps unchanged", dt == 0.0,
                     f"largest deviation {dt:.2e} s")
        ref = np.stack([f.power_db for f in original])
        err = float(np.max(np.abs(power - ref)))
        ok &= _check("Levels within the quantization", err <= 0.25 + 1e-6,
                     f"largest error {err:.3f} dB with steps of 0.5 dB")
        per_day = reader.dtype.itemsize * row_rate * 86400 / 1e6
        ok &= _check("Space needed as expected", 700 <= per_day <= 900,
                     f"{per_day:.0f} MB per day of continuous operation")

    # The reference level has to cover the whole realistic range: from the
    # noise floor of a sensitive receiver to an overloading signal.  Values
    # cut off at the top would be destroyed measurement data.
    from .archive.format import DEFAULT_OFFSET_DB, encode
    extremes = np.array([-140.0, -110.0, -95.0, -60.0, -40.0, -35.0],
                        dtype=np.float32)
    _, low, high = encode(extremes, DEFAULT_OFFSET_DB)
    ok &= _check("Reference level covers the whole range",
                 low == 0 and high == 0,
                 (f"-140..-35 dB, {low} clipped at the bottom and {high} at "
                  "the top"))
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
        ok = _check("Change of hour starts a new file", len(paths) == 2,
                    ", ".join(p.parent.name + "/" + p.name for p in paths))
        written = sum(ArchiveReader(p).rows for p in paths)
        ok &= _check("No row is lost at the change",
                     written == total and writer.dropped == 0,
                     f"{written} of {total} written, {writer.dropped} "
                     "dropped")
        if len(paths) == 2:
            first, second = (ArchiveReader(p) for p in paths)
            t_first, _ = first.spectrogram()
            t_second, _ = second.spectrogram()
            boundary = datetime(2026, 8, 22, 0, 0, tzinfo=timezone.utc).timestamp()
            ok &= _check("The split is exactly on the full hour",
                         t_first[-1] < boundary <= t_second[0],
                         f"{t_second[0] - boundary:.3f} s after midnight")
            ok &= _check("Change of day creates a new directory",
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

    def write_rows(root, meta, n=20, freqs=freqs, start=t0):
        w = ArchiveWriter(root, freqs, rate, meta=meta, flush_rows=4)
        w.start()
        for i in range(n):
            w.push(SpectrumFrame(
                np.full(len(freqs), -90.0, dtype=np.float32),
                start + i / rate, freqs))
        w.close()
        return w

    def count_rows(root) -> int:
        """Rows in the file - from the real record length, not estimated."""
        binaries = sorted(Path(root).rglob("*.bin"))
        if not binaries:
            return 0
        meta = read_sidecar(binaries[0])
        return binaries[0].stat().st_size // record_dtype(
            int(meta["bins"])).itemsize

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "a"
        graves = {"signal_freq": 143_050_000.0}
        brams = {"signal_freq": 49_970_000.0}

        first_run = write_rows(root, graves)
        ok = _check("The first recording writes normally",
                    not first_run.disabled and first_run.rows == 20 and count_rows(root) == 20,
                    f"{first_run.rows} rows")

        # Restart of the same instance: must append, not raise the alarm.
        second_run = write_rows(root, graves)
        ok &= _check("A restart appends without triggering",
                     not second_run.disabled and count_rows(root) == 40,
                     f"{count_rows(root)} rows in one file after two runs")

        # Different beacon, same file: this is the case that used to pass
        # silently.  Measured at the time were 398 instead of 198 rows.
        foreign = write_rows(root, brams)
        ok &= _check("A different frequency is refused",
                     foreign.disabled and count_rows(root) == 40,
                     f"archive switched off, file stays at {count_rows(root)} "
                     "rows - nothing mixed")
        ok &= _check("And at once, not only after five errors",
                     foreign.errors == 1 and foreign.max_errors == 5
                     and isinstance(foreign.last_error, str)
                     and "ArchiveConflict" in foreign.last_error,
                     "a full disk resolves itself after five attempts, "
                     "this never would")
        ok &= _check("The message names the reason and the way out",
                     "signal_freq" in foreign.last_error
                     and "its own" in foreign.last_error,
                     "field, both values and the advice to use separate "
                     "directories")
        ok &= _check("The sidecar file stays that of the real data",
                     read_sidecar(sorted(root.rglob("*.bin"))[0])["signal_freq"]
                     == 143_050_000.0,
                     "whoever wrote last used to win")

        # A changed row length is a break as well - it simply makes the file
        # unreadable from there on.
        narrow_run = write_rows(root, graves, freqs=np.linspace(-300.0, 300.0, 32))
        ok &= _check("A different row length is refused too",
                     narrow_run.disabled and count_rows(root) == 40,
                     "bins 64 against 32")

    with tempfile.TemporaryDirectory() as tmp:
        # An old archive does not know signal_freq yet.  What is missing
        # there cannot be refuted - no false alarm.
        root = Path(tmp) / "alt"
        write_rows(root, {})
        bin_path = sorted(root.rglob("*.bin"))[0]
        sidecar = json.loads(sidecar_path(bin_path).read_text())
        sidecar.pop("signal_freq", None)
        sidecar_path(bin_path).write_text(json.dumps(sidecar))
        late_run = write_rows(root, graves)
        ok &= _check("An old archive without a frequency triggers nothing",
                     not late_run.disabled and count_rows(root) == 40,
                     "what is not stated cannot be refuted")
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
        ok = _check("Writer thread survives the error", alive,
                    f"{writer.errors} errors recorded")
        ok &= _check("Error is kept and reported",
                     writer.errors > 0 and writer.last_error != "",
                     writer.last_error[:60])
        ok &= _check("After repeated errors the archive is given up",
                     writer.disabled,
                     f"after {writer.errors} errors, {writer.dropped} rows "
                     "dropped - the scanner keeps running")
        ok &= _check("No row is counted as written",
                     writer.rows == 0, f"rows={writer.rows}")
        writer.close()
        ok &= _check("Stopping still works cleanly",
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

    ok = _check("Dropout is detected", saw_stall,
                f"reported data age {st.data_age:.1f} s")
    ok &= _check("Source is restarted", st.restarts >= 1,
                 f"{st.restarts} restart(s), source started {source.starts}x")
    ok &= _check("The restart really takes effect", source.starts >= 2,
                 f"{source.starts} runs of the source")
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
    shrunk = _shrink_max(a, 8, axis=1)
    averaged = a.reshape(4, 8, 8).mean(axis=2)
    ok = _check("The peak survives downsizing",
                abs(shrunk.max() - 25.0) < 1e-6,
                f"{shrunk.max():.1f} dB of 25.0 dB kept")
    ok &= _check("averaged, it would be gone",
                 averaged.max() < 0.0,
                 f"the mean would leave only {averaged.max():.1f} dB")
    ok &= _check("The axis really becomes shorter",
                 shrunk.shape == (4, 8), f"{shrunk.shape}")
    # An axis that is already short stays untouched
    ok &= _check("Short axes stay unchanged",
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
            # Do not outrun the writer: under load it would drop rows.
            while writer._queue.qsize() > 512:
                time.sleep(0.002)
        writer.close()

        centre = t0 + peak_row / row_rate
        times, power, got_freqs = window(tmp, centre, 20.0)
        span = times[-1] - times[0]
        ok &= _check("Section has the requested length",
                     abs(span - 20.0) < 0.3, (f"{span:.1f} s, {len(times)} "
                                              "rows"))
        ok &= _check("Section lies around the event",
                     times[0] < centre < times[-1],
                     "Event is inside the window")
        ok &= _check("Full band in the section", len(got_freqs) == 819,
                     f"{len(got_freqs)} Bins")

        # With a band limit the window gets narrower
        _, _, narrow_freqs = window(tmp, centre, 20.0, bw=200.0)
        ok &= _check("Band limit takes effect", len(narrow_freqs) < 200,
                     f"{len(narrow_freqs)} instead of {len(got_freqs)} bins")

        out = render(Path(tmp) / "drei.png", times, power, got_freqs,
                     title="Test", mark=(float(freqs[peak_bin]), 0.0),
                     t_zero=centre)
        ok &= _check("Image written",
                     out.exists() and out.stat().st_size > 20_000,
                     f"{out.stat().st_size/1024:.0f} kB")

        # Light and dark background: the corner of the image tells which
        dark_png = render(Path(tmp) / "dunkel.png", times, power, got_freqs,
                        title="Test", t_zero=centre, dark=True)
        from PIL import Image
        with Image.open(out) as im:
            light_corner = im.convert("RGB").getpixel((3, 3))
        with Image.open(dark_png) as im:
            dark_corner = im.convert("RGB").getpixel((3, 3))
        ok &= _check("Light background is white", min(light_corner) > 240,
                     f"RGB {light_corner}")
        ok &= _check("Dark background is black", max(dark_corner) < 15,
                     f"RGB {dark_corner}")

        # Outside the archive there must be a clear refusal
        try:
            window(tmp, t0 - 10_000.0, 20.0)
            ok &= _check("A time outside the archive is refused", False)
        except LookupError:
            ok &= _check("A time outside the archive is refused", True)

        # -- Cropping to the event
        # ------------------------------------------
        from .report.plot3d import MIN_BW, MIN_SPAN, fit, noise_floor

        peak_hz = float(freqs[peak_bin])
        # A narrow band around 0 Hz would have swallowed the peak at +433
        # Hz. That was exactly the bug before the window could follow.
        _, centred, _ = window(tmp, centre, 20.0, bw=200.0)
        _, shifted, shifted_freqs = window(tmp, centre, 20.0, bw=200.0,
                                             f_center=peak_hz)
        # Measured is the distance to its own median, not the raw level:
        # otherwise one would compare two absolute numbers that are close
        # together even if the peak is missing.
        above_centred = float(centred.max() - np.median(centred))
        above_shifted = float(shifted.max() - np.median(shifted))
        ok &= _check("narrow band moves to the event",
                     above_shifted > 25.0 and above_centred < 20.0
                     and shifted_freqs[0] < peak_hz < shifted_freqs[-1],
                     f"around 0 Hz only {above_centred:.1f} dB above the "
                     f"median (pure noise), around {peak_hz:+.0f} Hz "
                     f"{above_shifted:.1f} dB")

        # Short, narrow event: the lower limits apply
        span, f_c, bw = fit(0.9, peak_hz - 6.0, peak_hz + 6.0)
        ok &= _check("short event falls to the lower limits",
                     span == MIN_SPAN and bw == MIN_BW
                     and abs(f_c - peak_hz) < 1e-6,
                     f"{span:.1f} s x {bw:.0f} Hz around {f_c:+.0f} Hz")

        # Long, wide event: the margin follows the event
        span, f_c, bw = fit(4.0, peak_hz - 100.0, peak_hz + 100.0, pad=1.0)
        ok &= _check("long event determines the margin itself",
                     abs(span - 12.0) < 1e-6 and abs(bw - 600.0) < 1e-6,
                     f"{span:.1f} s x {bw:.0f} Hz for an extent of 4 s and "
                     "200 Hz, pad 1.0")

        # -- Floor from the wide window
        # ------------------------------------- Here the true floor is the
        # same over all bins; whatever makes the estimate scatter over the
        # bins is pure estimation error.  Estimated from a short section it
        # is clearly larger - and on the surface it looks like structure.
        short_floor = noise_floor(tmp, centre, 200.0, peak_hz, span=4.0)
        long_floor = noise_floor(tmp, centre, 200.0, peak_hz, span=55.0)
        ok &= _check("wide window estimates the floor more steadily",
                     long_floor.std() < 0.7 * short_floor.std(),
                     f"{long_floor.std():.2f} dB instead of {short_floor.std():.2f} dB "
                     "of scatter over the bins")

        # The point that matters: here the true floor is known - the noise
        # was generated at -95 dB, and the quantile correction aims at
        # exactly that. So the estimation error can be measured directly
        # instead of being suspected.  It acts in *both* directions: a bin
        # whose floor came out too low sticks out too high, one with too
        # high a floor disappears - on the surface both look like structure.
        long_hz = float(freqs[long_bin])
        long_centre = t0 + 505 / row_rate
        short_t, short_p, short_f = window(tmp, long_centre, 4.0, MIN_BW, long_hz)
        own_floor = np.quantile(short_p, 0.25, axis=0) - 10.0 * np.log10(
            -np.log(1.0 - 0.25))
        wide_floor = noise_floor(tmp, long_centre, MIN_BW, long_hz)
        true_db = -95.0
        error_short = float(np.abs(own_floor - true_db).mean())
        error_wide = float(np.abs(wide_floor - true_db).mean())
        ok &= _check("wide floor is closer to the true value",
                     error_wide < 0.6 * error_short,
                     f"{error_wide:.2f} dB of error instead of "
                     f"{error_short:.2f} dB against the known {true_db:.0f} dB")
        # The bin of the event is no special case here: its floor is not
        # raised measurably by the event although that occupies a quarter of
        # the rows - the 25 percent quantile still lies below it.
        k = int(np.abs(short_f - long_hz).argmin())
        ok &= _check("the event does not shift its own floor",
                     abs(own_floor[k] - true_db) < 2.0,
                     f"{own_floor[k] - true_db:+.2f} dB with "
                     f"{len(long_rows)}/{len(short_t)} occupied rows")

        zu = render(Path(tmp) / "zu.png", short_t, short_p, short_f,
                    title="zugeschnitten", t_zero=long_centre, floor=wide_floor)
        ok &= _check("Image from the cropped window",
                     zu.exists() and zu.stat().st_size > 20_000,
                     f"{len(short_t)} rows x {len(short_f)} bins, "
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
        top_png = render(Path(tmp) / "achsen.png", probe_t, probe, probe_f,
                      view=(90.0, -90.0), dark=True, zoom=1.0,
                      floor=np.full(60, -95.0, dtype=np.float32))
        from PIL import Image
        a = np.array(Image.open(top_png).convert("RGB")).astype(int)
        # The peak is the upper end of the color table - light yellow.  The
        # white axes drop out because of their share of blue.
        def summit(picture):
            b = np.array(Image.open(picture).convert("RGB")).astype(int)
            hot = (b[:, :, 0] > 200) & (b[:, :, 2] < 150)
            ys, xs = np.where(hot)
            return xs.max() - xs.min() + 1, ys.max() - ys.min() + 1

        px_x, px_y = summit(top_png)
        ok &= _check("the time axis shows the time",
                     px_y > 3 * px_x,
                     f"30 rows x 3 bins appear as {px_x} x {px_y} px "
                     "- vertical, so along the time")

        # And is the scale right?  A row should be drawn as long as a bin is
        # wide.  A fixed aspect ratio met that only by chance: for an echo
        # with a Doppler span it was off by a factor of 2, and the same
        # event looked longer or wider than it is, depending on the window.
        # This is tested with a spot that is square in measurement cells -
        # with the narrow stripe above, the smoothing of the edges matters
        # too much.
        quad = np.full((40, 60), -95.0, dtype=np.float32)
        quad[10:30, 20:40] += 25.0          # 20 rows x 20 bins
        flat_quad = render(Path(tmp) / "massstab.png", probe_t, quad, probe_f,
                        view=(90.0, -90.0), dark=True, zoom=1.0,
                        floor=np.full(60, -95.0, dtype=np.float32))
        qb, qh = summit(flat_quad)
        ok &= _check("a row is drawn as long as a bin is wide",
                     abs(qb / qh - 1.0) < 0.12,
                     f"20 rows x 20 bins appear as {qb} x {qh} px "
                     f"({qb/qh:.2f} instead of 1.00)")

        from .report.plot3d import REF_ELEV, VIEW
        ok &= _check("Default looks from above at an angle",
                     50.0 <= VIEW[0] <= 80.0,
                     f"{VIEW[0]:.0f} degrees of elevation")
        ok &= _check("Reference angle stays separate from the default angle",
                     REF_ELEV != VIEW[0],
                     f"stretching is calculated against {REF_ELEV:.0f} "
                     f"degrees, shown from {VIEW[0]:.0f} degrees")

        # Flat and steep must both give an image - and a different one.
        flat_png = render(Path(tmp) / "flach.png", short_t, short_p, short_f,
                       t_zero=long_centre, floor=wide_floor, view=(34.0, -62.0))
        steep_png = render(Path(tmp) / "steil.png", short_t, short_p, short_f,
                       t_zero=long_centre, floor=wide_floor, view=(75.0, -62.0))
        from PIL import Image
        with Image.open(flat_png) as a, Image.open(steep_png) as b:
            differs = a.size != b.size or np.any(
                np.array(a.convert("RGB")) != np.array(b.convert("RGB"))
                if a.size == b.size else True)
        ok &= _check("Viewing angle takes effect", differs,
                     f"flat {Image.open(flat_png).size}, steep "
                     f"{Image.open(steep_png).size}")
    return ok


def test_heading() -> bool:
    """Direction to the transmitter - against cases that can be checked by
    hand.
    """
    from .adsb.geometry import Site, bearing_deg, great_circle_m, heading

    # Pure north-south and east-west cases can be followed without
    # calculation
    north_deg = bearing_deg(Site(50.0, 8.0), Site(51.0, 8.0))
    south_deg = bearing_deg(Site(50.0, 8.0), Site(49.0, 8.0))
    east_deg = bearing_deg(Site(0.0, 0.0), Site(0.0, 1.0))
    ok = _check("Course to the north is 0 degrees", abs(north_deg) < 1e-6, f"{north_deg:.4f}")
    ok &= _check("Course to the south is 180 degrees", abs(south_deg - 180.0) < 1e-6,
                 f"{south_deg:.4f}")
    ok &= _check("Course to the east is 90 degrees", abs(east_deg - 90.0) < 1e-6,
                 f"{east_deg:.4f}")
    # One degree of latitude is about 111.2 km
    d = great_circle_m(Site(50.0, 8.0), Site(51.0, 8.0))
    ok &= _check("One degree of latitude is about 111 km",
                 abs(d / 1000.0 - 111.2) < 0.5, f"{d/1000.0:.1f} km")

    # Duesseldorf -> GRAVES: against the published transmitter coordinates
    h = heading(Site(51.23, 6.79), Site(47.3480, 5.5151))
    ok &= _check("GRAVES is to the south-southwest",
                 190.0 < h.azimuth < 195.0 and h.compass == "SSW",
                 f"{h.azimuth:.1f} degrees ({h.compass})")
    ok &= _check("Distance is right", 435.0 < h.distance_km < 447.0,
                 f"{h.distance_km:.0f} km")
    # Scattering point: 100 km up, halfway along, with earth curvature
    ok &= _check("Elevation of the scattering point is plausible",
                 20.0 < h.elevation < 27.0,
                 (f"{h.elevation:.1f} degrees at a height of "
                  f"{h.height_km:.0f} km"))
    # Without curvature the angle would be clearly larger - this is the test
    # that it is calculated at all
    import math
    flat_deg = math.degrees(math.atan2(100.0, h.distance_km / 2.0))
    ok &= _check("Curvature of the Earth is taken into account",
                 flat_deg - h.elevation > 1.0,
                 f"calculated flat {flat_deg:.1f} degrees, with curvature "
                 f"{h.elevation:.1f} degrees - over 220 km of ground "
                 "distance the curvature lowers the point by a good degree")

    # The bearing must change with the location: if the receiver is further
    # east, the transmitter lies further west as seen from it, so the
    # bearing grows from SSW towards SW.
    from_east = heading(Site(51.23, 12.0), Site(47.3480, 5.5151))
    ok &= _check("From further east it points further west",
                 from_east.azimuth > h.azimuth + 5.0
                 and from_east.compass == "SW",
                 f"{from_east.azimuth:.1f} degrees ({from_east.compass}) "
                 f"instead of {h.azimuth:.1f} degrees ({h.compass})")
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

    ok = _check("Without the safeguard the noise floor locks in",
                off_delta < -3.0,
                f"bin is {off_delta:+.1f} dB below the rest of the band")
    ok &= _check("and the bin keeps reporting events",
                 off_events >= 3, f"{off_events} events in 120 s from pure "
                                  "noise")
    ok &= _check("With the safeguard the noise floor stays right",
                 on_delta > -3.1,
                 f"bin is {on_delta:+.1f} dB below the rest of the band")
    ok &= _check("and it stays quiet", on_events <= 2,
                 f"{on_events} events in 120 s")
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

    ok = _check("Narrowband echo is detected", len(got_narrow) >= 1,
                f"{len(got_narrow)} event(s)")
    if got_narrow:
        ok &= _check("and not rejected as interference",
                     all(e.kind != "noise" for e in got_narrow),
                     f"classified as {got_narrow[0].kind}")
    ok &= _check("Broadband impulse is detected", len(got_wide) >= 1,
                 f"{len(got_wide)} event(s)")
    if got_wide:
        ok &= _check("and rejected as broadband interference",
                     all(e.kind == "noise" for e in got_wide),
                     f"classified as {got_wide[0].kind}")
    # The rest of the time must report no impulses
    ok &= _check("Pure noise triggers no broadband alarm",
                 not any(e.kind == "noise" for e in narrow),
                 f"{sum(1 for e in narrow if e.kind == 'noise')} false "
                 "alarms in 30 s")

    # Right after the start: the filter must be armed from the first row in
    # which the detector reports anything.  It used to begin collecting its
    # baseline only then and was blind for two seconds, so that an impulse
    # in this gap counted as meteors.
    first = int(round(row_rate * 8.0))
    early = []
    for delay in range(0, int(3 * row_rate), 4):
        det = Detector(freqs, row_rate, cfg.detect)
        burst = range(first + delay, first + delay + 3)
        for i in range(first + int(8 * row_rate)):
            power = 10.0 * np.log10(rng.exponential(1.0, len(freqs))) - 90.0
            if i in burst:
                power += 6.0
                power[peak_bin] += 12.0
            early += det.feed(SpectrumFrame(power.astype(np.float32),
                                            9000.0 + i / row_rate, freqs))
        early += det.flush()
    early = [e for e in early if abs(e.peak_freq - freqs[peak_bin]) < 10]
    missed = sum(1 for e in early if e.kind != "noise")
    ok &= _check("The broadband filter works right after the start",
                 len(early) >= 5 and missed == 0,
                 f"{len(early)} impulses in the first 3 s, {missed} taken "
                 "for something else")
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
        ok = _check("Only meteors counted", counts.total == expected,
                    f"{counts.total} of {expected} expected, interference "
                    "and aircraft left out")
        ok &= _check("Hourly grid is right", counts.matrix.shape == (3, 24),
                     f"{counts.matrix.shape}")
        match = all(int(counts.matrix[d, h]) == planned[(d, h)]
                    for d in range(3) for h in range(24))
        ok &= _check("Counts per hour are right", match)

        part = counts.month_slice(2026, 8)
        ok &= _check("Month is filled to its full length",
                     len(part.days) == 31 and part.total == expected,
                     f"{len(part.days)} days, {part.total} events")
        # observed is day x hour: without an archive, days with events count
        # as observed throughout, so 3 days of 24 hours.
        ok &= _check("Hours not observed are marked",
                     int(part.observed.sum()) == 3 * 24,
                     f"{int(part.observed.sum())} of {31*24} hours observed")

        png = write_colorgram(root / "c.png", part)
        dat = write_monthly(root / monthly_filename(2026, 8), part)
        csv = write_hourly(root / "h.csv", part)
        ok &= _check("All output files written",
                     all(p.exists() and p.stat().st_size > 0
                         for p in (png, dat, csv)),
                     f"{dat.name}, {png.name}, {csv.name}")
        rows = dat.read_text().strip().splitlines()
        ok &= _check("Monthly file has header, 31 days and total",
                     len(rows) == 33 and rows[0].startswith("Day;"),
                     f"{len(rows)} rows")

        # Half an hour with 3 meteors is a rate of 6, six minutes are too
        # little for any rate, and a whole hour stays as it is.
        day = part.days[4]                      # August 5
        half, short, whole = 3, 7, 11           # 3 meteors planned in each
        seen = {(day, half): 0.5, (day, short): 0.1, (day, whole): 1.0}
        normalized = part.with_coverage(seen)
        rates = normalized.rates[4]
        ok &= _check("Rates are normalized to the observing time",
                     rates[half] == 6.0 and rates[whole] == 3.0,
                     f"{rates[half]:.1f}/h from half an hour, "
                     f"{rates[whole]:.1f}/h from a whole one")
        idle = part.days[19]                    # August 20, no event
        with_idle = counts.with_coverage(
            {**seen, (idle, 5): 1.0}).month_slice(2026, 8)
        ok &= _check("A day observed without a meteor counts as observed",
                     bool(with_idle.observed[19, 5])
                     and with_idle.rates[19, 5] == 0.0
                     and with_idle.total == expected)
        ok &= _check("Too little observation gives no rate, not zero",
                     np.isnan(rates[short])
                     and int(np.isfinite(normalized.rates).sum()) == 2)
        table = write_hourly(root / "r.csv", normalized).read_text().splitlines()
        row = 1 + 4 * 24
        ok &= _check("The hourly file contains count and rate",
                     table[0] == "date;hour;count;coverage;rate"
                     and table[row + half] == "2026-08-05;03;3;0.500;6.00"
                     and table[row + short] == "2026-08-05;07;3;0.100;",
                     table[row + half])
        ok &= _check("The monthly file keeps the raw counts",
                     write_monthly(root / "r.txt", normalized).read_text()
                     == dat.read_text())
        write_colorgram(root / "r.png", normalized, rates=True)
        ok &= _check("The colorgramme can show the rates",
                     (root / "r.png").stat().st_size > 0
                     and (root / "r.png").read_bytes() != png.read_bytes())
    return ok


def test_statusline() -> bool:
    """A narrow window leaves out the unimportant, never a warning."""
    from .ui.statusline import SEPARATOR, fit

    parts = [(1, "time"), (3, "noise 9.5"), (9, "blocks"), (0, "NO DATA")]
    full = SEPARATOR.join(t for _, t in parts)
    ok = _check("With enough space everything is shown",
                fit(parts, len(full), len) == full)
    ok &= _check("The least important part goes first",
                 fit(parts, len(full) - 1, len)
                 == SEPARATOR.join(("time", "noise 9.5", "NO DATA")))
    ok &= _check("A warning stays even without any space",
                 fit(parts, 0, len) == "NO DATA")

    def measure(text: str) -> float:            # a space is narrower
        return sum(0.5 if c == " " else 1.0 for c in text)

    def shown(value: float) -> list[bool]:
        line = [(1, f"noise {value:6.1f} dB"), (2, "blocks")]
        return ["blocks" in fit(line, w / 2, measure) for w in range(20, 80)]

    ok &= _check("Changing digits do not make a part flicker",
                 shown(9.5) == shown(10.5))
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
        ok = _check("Only the reported day",
                    len(report.rows) == 7,
                    f"{len(report.rows)} events (5 meteors + 2 rejected)")

        # A day with reception but without any event gets a report, a day
        # without reception does not.
        from .record.noiselog import SCHEMA as NOISE_SCHEMA
        from .app import main

        quiet_db = root / "quiet.db"
        db = sqlite3.connect(quiet_db)
        db.executescript(SCHEMA)
        db.executescript(NOISE_SCHEMA)
        for minute in range(180):
            t = day.replace(day=20, hour=minute // 60, minute=minute % 60)
            db.execute(
                "INSERT INTO noise (utc,t,rows,floor_db,quiet_db,loud_db,"
                "impulses,line_db,line_hz,bins) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (t.isoformat(), t.timestamp(), 700, -91.5, -92.0, -91.0,
                 0.0, 3.0, 100.0, 819))
        db.commit()
        db.close()
        config = root / "quiet.toml"
        config.write_text("[archive]\nenabled = false\n")
        for date_ in ("2026-08-20", "2026-08-21"):
            with contextlib.redirect_stdout(io.StringIO()):
                main(["--config", str(config), "--daily", str(quiet_db),
                      "--daily-date", date_, "--report-out", str(root / "q")])
        made = sorted(p.name for p in (root / "q").glob("*.html"))
        ok &= _check("Reception without events gives a report, "
                     "no reception none",
                     made == ["daily_2026-08-20.html"], ", ".join(made))
        text = (root / "q" / "daily_2026-08-20.html").read_text("utf-8")
        ok &= _check("The empty day has a rate of zero and 3 h of observation",
                     "0.0<em> /h</em>" in text and "3.0<em> h</em>" in text
                     and 'class="two"' not in text)
        ok &= _check("Meteors and rejected events separated",
                     len(report.meteors) == 5 and len(report.rejected) == 2,
                     f"{len(report.meteors)} meteors, "
                     f"{len(report.rejected)} rejected")
        ok &= _check("Strongest echo found",
                     report.best is not None and report.best.snr_db == 30.0,
                     f"{report.best.snr_db:.1f} dB")

        # The rate is normalized to the observing time, not to 24 hours
        report.coverage = np.zeros(24)
        report.coverage[3:8] = 1.0
        ok &= _check("Rate is normalized to the observing time",
                     abs(report.rate - 1.0) < 1e-9,
                     (f"{report.rate:.2f}/h for 5 meteors in 5 h of "
                      "observing time"))
        report.coverage[3] = 0.5
        rate = report.hourly_rate
        ok &= _check("Half an hour counts double",
                     abs(rate[3] - 2.0) < 1e-9 and np.isnan(rate[12]),
                     f"hour 03: {rate[3]:.1f}/h from 1 meteor in 30 min")

        out = write(root / "report.html", report, Station(), max_shots=3)
        text = out.read_text(encoding="utf-8")
        ok &= _check("Report written",
                     out.exists() and out.stat().st_size > 10_000,
                     f"{out.stat().st_size / 1024:.0f} kB")
        ok &= _check("Station is in the header",
                     "Testfunker" in text and "JO31JF" in text
                     and "51.23" in text)
        ok &= _check("Logo is embedded", "data:image/png;base64," in text)
        # Favicon: both edge lengths drawn individually.  If a single large
        # version were embedded, the browser would do the scaling - and the
        # enlargement of the head, which meteorscan.ui.icon applies below 64
        # pixels, would be lost.
        icons = re.findall(r'<link rel="icon"[^>]*sizes="(\d+)x\d+"[^>]*'
                           r'href="data:image/png;base64,([A-Za-z0-9+/=]+)"',
                           text)
        icon_sizes = [int(g) for g, _ in icons]
        ok &= _check("Favicon is in the header",
                     icon_sizes == [16, 32],
                     ", ".join(f"{g} px: {len(d)/1024:.1f} kB"
                               for g, d in zip(icon_sizes, [d for _, d in icons])))
        ok &= _check("the sizes are drawn individually",
                     len({d for _, d in icons}) == len(icons),
                     "no version used twice")
        # An icon of one's own that leads nowhere must not cost the report -
        # then the meteor is drawn, just as without one.
        broken = write(root / "kaputticon.html", report, Station(),
                       icon=str(root / "gibtsnicht.png"))
        ok &= _check("an unusable icon path does not break the report",
                     '<link rel="icon"' in broken.read_text(encoding="utf-8"),
                     "the meteor is drawn")
        # A single file: nothing is fetched from outside when opening it.
        # Counted is exactly that - every src= and the href= of a <link>. A
        # general ban on <link> would be too coarse since the favicon is in
        # the header as a data: address; and the href= of an <a> does not
        # belong here: the website of the operator in the header is a link
        # target that is loaded only on a click, not on display.
        loaded = (re.findall(r'src="([^"]*)"', text)
                   + re.findall(r'<link\b[^>]*?href="([^"]*)"', text))
        extern = [a for a in loaded if not a.startswith("data:")]
        ok &= _check("Report is self-contained",
                     not extern and "@import" not in text,
                     f"{len(loaded)} loaded sources, all embedded"
                     if not extern else f"external: {extern[:3]}")
        # Look at the gallery only: the event table keeps showing all
        gallery = text.split('class="gallery"')[1].split("<h2>")[0]
        shots = gallery.count('class="shot"')
        ok &= _check("Screenshots limited and the strongest selected",
                     shots == 3 and "30.0 dB" in gallery
                     and "11.0 dB" not in gallery,
                     f"{shots} of 5 recordings embedded, the weakest ones "
                     "left out")
        # The altitude is attached to the line with the coordinates and has
        # no field of its own: without a place there is nothing it could be
        # attached to.  And because the default is None and not 0.0, a
        # station at the coast may keep its zero without every other one
        # getting "0 m".
        from .config import StationConfig
        from .report.daily import _station_block
        with_alt = _station_block(StationConfig(name="A", lat=51.23, lon=6.79,
                                           alt=40.0))
        without_alt = _station_block(StationConfig(name="A", lat=51.23, lon=6.79))
        null = _station_block(StationConfig(name="A", lat=53.55, lon=8.58,
                                            alt=0.0))
        below_sea = _station_block(StationConfig(name="A", lat=52.0, lon=4.6,
                                             alt=-4.0))
        homeless = _station_block(StationConfig(name="A", alt=40.0))
        ok &= _check("The altitude is in the coordinate line",
                     "6.79°E · 40 m" in with_alt,
                     with_alt.split("<br>")[-1])
        ok &= _check("Without an entry it is left out",
                     "m" not in without_alt.split("<br>")[-1] and "6.79°E" in without_alt,
                     "the default None produces no '0 m'")
        ok &= _check("Sea level and below are kept",
                     "· 0 m" in null and "· -4 m" in below_sea,
                     "0 m on the coast, -4 m in the polder")
        ok &= _check("Without a location it disappears too",
                     "m" not in homeless and "40" not in homeless,
                     "an altitude alone is no location")

        # Without a limit every event belongs in the gallery - that is the
        # default; ``max_shots`` is only the emergency brake for big days.
        full_html = write(root / "alle.html", report, Station())
        full_text = full_html.read_text(encoding="utf-8")
        full_gallery = full_text.split('class="gallery"')[1].split("<h2>")[0]
        all_shots = full_gallery.count('class="shot"')
        ok &= _check("Without a cap all recordings are included",
                     all_shots == 5 and "11.0 dB" in full_gallery,
                     f"{all_shots} of 5, also the weakest echo")
        ok &= _check("Images are built only when scrolled to",
                     full_gallery.count('loading="lazy"') == all_shots,
                     "loading=\"lazy\" on every recording")

        # The number must be below the image *and* in the table: it is the
        # way back to the event, for example for --plot3d.
        ok &= _check("Event number is below the image",
                     all(f"#{i}" in gallery
                         for i in (3, 4, 5)),   # the three strongest
                     "the three recordings shown carry their number")
        last_table = text.split("<table>")[-1]
        in_table = last_table.count('class="eid"')
        ok &= _check("and in the table of events",
                     in_table == len(report.rows),
                     f"{in_table} numbers for {len(report.rows)} events")
        ok &= _check("All events in the table",
                     text.count("<tr>") >= 7,
                     f"{text.count('<tr>')} table rows")
        ok &= _check("Large view is built in",
                     'id="lightbox"' in text and "lb-close" in text
                     and "<script>" in text and "ArrowRight" in text,
                     "overlay, X button, Esc and arrow keys")
        # Gallery and overlay share the same image - otherwise the report
        # would be twice as large as necessary
        ok &= _check("Images embedded only once",
                     text.count("data:image/jpeg;base64,") == shots,
                     f"{text.count('data:image/jpeg;base64,')} image data "
                     f"for {shots} recordings")
        # The download button takes its address from the image next to it in
        # the browser; if it were in the HTML, every image would be in the
        # file twice.
        ok &= _check("Tools on every recording",
                     gallery.count("js-info") == shots
                     and gallery.count("js-play") == shots
                     and gallery.count("js-dl") == shots
                     and gallery.count("js-wav") == shots
                     and gallery.count('href="#"') == 2 * shots
                     and text.count("data:audio/wav;base64,") == shots,
                     f"{shots}x metadata, sound and downloads - without a "
                     "second copy of image or sound")
        ok &= _check("Metadata is only in the recording",
                     gallery.count('class="facts"') == shots
                     and "143.0500 MHz" in gallery
                     and "hop 1024" in gallery,
                     "transmit frequency and FFT from meta.json")
        ok &= _check("Large view can be browsed",
                     "lb-prev" in text and "lb-next" in text
                     and "lb-facts" in text and "lb-play" in text,
                     "arrows, metadata and sound in the overlay")

        # The sound is cropped and given a lower sample rate.  Without that
        # a report with 60 recordings would be 20 MB heavier.
        import re
        import wave as wavemod
        tones = re.findall(r'data:audio/wav;base64,([A-Za-z0-9+/=]+)"', text)
        ok &= _check("Sound on every recording", len(tones) == shots,
                     f"{len(tones)} sounds for {shots} recordings")
        if tones:
            with wavemod.open(io.BytesIO(base64.b64decode(tones[0]))) as fh:
                rate, frames = fh.getframerate(), fh.getnframes()
            seconds = frames / rate
            ok &= _check("Sound trimmed and resampled",
                         rate == 8000 and abs(seconds - 3.4) < 0.05,
                         f"{rate} Hz, {seconds:.2f} s out of 10 s at 12 kHz "
                         "(event plus 1.5 s before and after)")

        quiet = write(root / "ohneton.html", report, Station(), max_shots=3,
                      audio=False)
        text2 = quiet.read_text(encoding="utf-8")
        ok &= _check("Sound can be left out",
                     "data:audio/wav" not in text2
                     and quiet.stat().st_size < out.stat().st_size,
                     f"{quiet.stat().st_size / 1024:.0f} kB instead of "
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
        for snr, duration_s, k in cases:
            start = day.timestamp() + k * 300.0
            # Plenty of surroundings: the floor estimate reaches for 60 s.
            for i in range(int(row_rate * 140)):
                power = (-95.0 + 4.34 * np.log(rng.random(bins))
                         ).astype(np.float32)
                t = start - 70.0 + i / row_rate
                if abs(t - start) < 0.5:
                    power[210] += snr
                writer.push(SpectrumFrame(power, t, freqs))
                # Do not outrun the writer: under load it would drop rows.
                while writer._queue.qsize() > 512:
                    time.sleep(0.002)
            folder = root / "shots" / f"e{k}"
            folder.mkdir(parents=True)
            Image.new("RGB", (80, 50), (30, 20, 60)).save(folder / "spectro.png")
            stamp = datetime.fromtimestamp(start, tz=timezone.utc)
            db.execute(
                "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                "path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (stamp.isoformat(), start, duration_s, "underdense", snr,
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
        ok = _check("exactly the strong events get a view",
                    got == want,
                    f"{sorted(got)} of {len(cases)} events "
                    f"({', '.join(f'{c:.4g}' for c, _, _ in cases)} dB, "
                    "threshold 16.0)")
        borderline = next(r for r in report.meteors
                     if abs(r.snr_db - cases[2][0]) < 1e-6)
        ok &= _check("the threshold applies to the displayed value",
                     borderline.id in got,
                     f"#{borderline.id} with {borderline.snr_db:.4f} dB is "
                     f"{borderline.snr_db:.1f} dB on the card")
        if links:
            data = links[0][1]
            ok &= _check("it is in the report exactly once",
                         html.count(data) == 1,
                         f"{len(data)/1024:.0f} kB base64")
            # The point of it: included, not shown.
            imgs = re.findall(r'<img[^>]+base64,([A-Za-z0-9+/=]+)"', html)
            ok &= _check("and is displayed nowhere", data not in imgs,
                         f"{len(imgs)} visible images in the report")
            ok &= _check("the file name states day and event",
                         "2026-05-09" in links[0][0]
                         and links[0][0].startswith("spatial_"),
                         links[0][0])

        # Second trigger: the duration, combined as an or.  It has to fetch
        # events that the SNR leaves behind - otherwise it would just be a
        # second notation for the same selection.
        def _cubes(file_name: str, **kw: float) -> set[int]:
            seite = write(root / file_name, report, audio=False, **kw)
            return {int(n.rsplit("_", 1)[1].split(".")[0])
                    for n in re.findall(r'download="(spatial_[^"]+)"',
                                        seite.read_text(encoding="utf-8"))}

        by_id = {r.id: r for r in report.meteors}
        time_only = _cubes("zeit.html", plot3d_min_snr=0.0,
                            plot3d_min_ms=1000.0)
        expected_time = {r.id for r in report.meteors if round(r.duration, 2) >= 1.0}
        ok &= _check("the duration alone triggers the view",
                     bool(time_only) and time_only == expected_time,
                     ", ".join(f"#{i} {by_id[i].duration:.3f} s at "
                               f"{by_id[i].snr_db:.1f} dB"
                               for i in sorted(time_only)))
        ok &= _check("and picks up events that the SNR leaves behind",
                     bool(time_only - got),
                     f"{sorted(time_only - got)} are too weak for 16.0 dB "
                     "but long enough")
        borderline_t = next(r for r in report.meteors
                       if abs(r.duration - 0.996) < 1e-6)
        ok &= _check("here too the threshold applies to the displayed value",
                     borderline_t.id in time_only,
                     f"#{borderline_t.id} with {borderline_t.duration:.3f} s is "
                     f"{borderline_t.duration:.2f} s on the card")

        both_limits = _cubes("beide.html", plot3d_min_snr=16.0,
                         plot3d_min_ms=1000.0)
        ok &= _check("both together are an OR, not an AND",
                     both_limits == got | time_only and both_limits != got
                     and both_limits != time_only,
                     f"{sorted(both_limits)} = {sorted(got)} or {sorted(time_only)}")
        # Exactly one event may be left over: weak and short.
        ok &= _check("what misses both thresholds gets nothing",
                     len(report.meteors) - len(both_limits) == 1,
                     f"#{sorted({r.id for r in report.meteors} - both_limits)[0]} "
                     "is too weak and too short")

        # Switched off means switched off - for that, *both* thresholds now
        # have to be 0.
        switched_off = write(root / "aus.html", report, audio=False,
                    plot3d_min_snr=0.0, plot3d_min_ms=0.0)
        ok &= _check(("only 0 for both switches off the three-dimensional "
                      "view"),
                     "spatial_" not in switched_off.read_text(encoding="utf-8"),
                     f"{switched_off.stat().st_size/1024:.0f} kB instead of "
                     f"{out.stat().st_size/1024:.0f} kB")

        # Without an archive there is no data - then no icon either.
        no_archive = collect(db_path, day.date(), None)
        empty_html = write(root / "ohne.html", no_archive, audio=False,
                     plot3d_min_snr=16.0, plot3d_min_ms=1000.0)
        ok &= _check("without an archive the gallery has no icon",
                     "spatial_" not in empty_html.read_text(encoding="utf-8"),
                     "the data for it exists only in the archive")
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
                # Wait for the writer instead of for a fixed time: a slow
                # computer drops rows that it never would in real time.
                while writer._queue.qsize() > 512:
                    time.sleep(0.002)
        writer.close()
        table = from_archive(tmp)

    ok = _check("Only the recorded hours appear",
                set(table) == {(date(2026, 8, 21), 20), (date(2026, 8, 21), 22)},
                ", ".join(f"{d} {h:02d}h" for d, h in sorted(table)))
    got20 = table.get((date(2026, 8, 21), 20), 0.0)
    got22 = table.get((date(2026, 8, 21), 22), 0.0)
    ok &= _check("A partly observed hour is counted with the right share",
                 abs(got20 - 0.25) < 0.01 and abs(got22 - 0.75) < 0.01,
                 f"hour 20: {got20:.3f} (expected 0.250), hour 22: "
                 f"{got22:.3f} (expected 0.750)")
    ok &= _check("The gap counts as not observed",
                 (date(2026, 8, 21), 21) not in table,
                 "hour 21 is missing, as it should be")
    return ok


def test_adsb_geometry() -> bool:
    """Bistatic Doppler against analytically known cases."""
    from .adsb import Site, bistatic_doppler, wavelength
    from .adsb.geometry import enu_to_ecef, geodetic_to_ecef

    lam = wavelength(143_050_000.0)
    ok = _check("Wavelength is right", abs(lam - 2.0957) < 0.001,
                f"{lam:.4f} m at 143.050 MHz")

    # Transmitter and receiver at the same place: the case reduces to the
    # ordinary Doppler, f = -2 v_r / lambda - which can be checked exactly.
    site = Site(50.0, 8.0, 0.0)
    overhead = geodetic_to_ecef(50.0, 8.0, 10_000.0)
    climbing = enu_to_ecef(50.0, 8.0, 0.0, 0.0, 100.0)
    got = bistatic_doppler(site, site, overhead, climbing, lam)
    expected = -2.0 * 100.0 / lam
    ok &= _check("Vertical climb above the location",
                 abs(got - expected) < 0.1,
                 f"{got:.1f} Hz, expected {expected:.1f} Hz")

    level = enu_to_ecef(50.0, 8.0, 250.0, 0.0, 0.0)
    got = bistatic_doppler(site, site, overhead, level, lam)
    ok &= _check("Horizontal pass exactly above the location",
                 abs(got) < 0.1, f"{got:.2f} Hz, expected 0")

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
    ok &= _check("Flight along the baseline produces no Doppler",
                 abs(got) < 5.0, f"{got:+.1f} Hz at 250 m/s on the line")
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
        ok = _check("aircraft.json is read", found == 3, (f"{found} "
                                                               "aircraft"))

        planes = source.at(now)
        plane = planes[0]
        ok &= _check("Units are converted",
                     abs(plane.alt - 10_668.0) < 1.0
                     and abs(plane.speed - 231.5) < 0.5,
                     f"{plane.alt:.0f} m altitude, {plane.speed:.1f} m/s")
        ok &= _check("Call sign is taken over", plane.label == "DLH123",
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
        ok &= _check("Aircraft is just behind the geometric horizon",
                     -0.5 < angle < 0.0, f"elevation {angle:+.2f} degrees")
        ok &= _check(("Without the refraction allowance it would be "
                      "discarded"),
                     strict.doppler(beyond, now) is None)
        ok &= _check("With the allowance it is considered",
                     matcher.doppler(beyond, now) is not None,
                     f"Doppler {matcher.doppler(beyond, now):+.1f} Hz")
        predicted = matcher.doppler(plane, now)
        ok &= _check("The distant aircraft drops below the horizon",
                     matcher.doppler(planes[1], now) is None,
                     "Sydney cannot be seen from here")
        if predicted is None:
            return _check("Prediction for the nearby aircraft", False,
                          "no line of sight") and ok

        def event_at(freq: float) -> Event:
            return Event(t_start=now, t_end=now + 0.5, peak_snr_db=20.0,
                         peak_freq=freq, peak_time=now + 0.2,
                         f_min=freq - 2.0, f_max=freq + 2.0,
                         doppler_slope=0.0, bandwidth_hz=6.0, n_frames=6)

        hit = matcher.match(event_at(predicted))
        ok &= _check("A matching event is assigned to the aircraft",
                     hit is not None and hit.label == "DLH123",
                     f"predicted {predicted:+.1f} Hz")
        miss = matcher.match(event_at(predicted + 300.0))
        ok &= _check("An event on another frequency is not assigned",
                     miss is None,
                     f"{predicted + 300.0:+.1f} Hz stays unassigned")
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
    ok = _check("Oscillator error is estimated from aircraft echoes",
                estimate is not None and abs(estimate - truth) < 2.0,
                f"{estimate:+.1f} Hz against a true {truth:+.1f} Hz, spread "
                f"{cal.spread_hz:.1f} Hz")
    ok &= _check("One false match does not upset the estimate",
                 abs(cal.offset_hz - truth) < 2.0,
                 "median instead of mean")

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
    ok &= _check("Without correction the echo appears too low by the error",
                 abs(uncorrected - (doppler - error)) < 1.5,
                 f"{uncorrected:+.1f} Hz, expected {doppler - error:+.1f} Hz")
    ok &= _check("With --lo-offset it is back in the right place",
                 abs(corrected - doppler) < 1.5,
                 f"{corrected:+.1f} Hz, expected {doppler:+.1f} Hz")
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

    ok = _check("Default remains GRAVES",
                StationConfig().beacon == "GRAVES",
                "whoever sets nothing gets what they had")

    # The bearing is labeled with the name passed.  It used to say "GRAVES"
    # there unconditionally - even on the way to Dourbes.
    rx = Site(51.23, 6.79, 40.0)
    graves = heading(rx, Site(47.3480, 5.5151, 220.0))
    brams = heading(rx, Site(50.0970, 4.5880, 200.0))
    ok &= _check("The bearing carries the configured name",
                 brams.text("BRAMS").startswith("BRAMS")
                 and graves.text("GRAVES").startswith("GRAVES"),
                 f"{brams.text('BRAMS')}")
    ok &= _check("and the directions really differ",
                 abs(brams.azimuth - graves.azimuth) > 30
                 and abs(brams.distance_km - graves.distance_km) > 200,
                 f"GRAVES {graves.azimuth:.0f} degrees / "
                 f"{graves.distance_km:.0f} km, BRAMS {brams.azimuth:.0f} "
                 f"degrees / {brams.distance_km:.0f} km")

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

        def header(**kw) -> str:
            html_file = write(root / "k.html", report, audio=False, **kw)
            text = html_file.read_text(encoding="utf-8")
            return re.search(r"<small>(.*?)</small>", text).group(1)

        old_header = header(beacon="GRAVES", signal_freq=143_050_000.0)
        new_header = header(beacon="BRAMS", signal_freq=49_970_000.0)
        ok &= _check("The report header names the configured beacon",
                     "GRAVES 143.050 MHz" in old_header
                     and "BRAMS 49.970 MHz" in new_header,
                     new_header)
        ok &= _check(("The previous header stays the same, character by "
                      "character"),
                     old_header.endswith("GRAVES 143.050 MHz"),
                     "existing reports look the same when created again")
        # Without a name none is invented - then there is only the date.
        empty_header = header(beacon="", signal_freq=0.0,
                    station=StationConfig(beacon=""))
        ok &= _check("Without a beacon the line has no beacon",
                     "MHz" not in empty_header and "GRAVES" not in empty_header,
                     empty_header)
        # The name may also come from [station], not only as an argument.
        from_cfg = header(station=StationConfig(beacon="BRAMS"),
                       signal_freq=49_970_000.0)
        ok &= _check("It may also come from [station]",
                     "BRAMS 49.970 MHz" in from_cfg, from_cfg)

        # The beacon is also in the database per event - otherwise two
        # beacons in one file could not be told apart.
        from .record.recorder import MIGRATIONS
        import sqlite3 as sq
        old_db_path = root / "e.db"
        con = sq.connect(old_db_path)
        columns = {z[1] for z in con.execute("PRAGMA table_info(events)")}
        # The column must come at the *start*, not with the first event:
        # otherwise a schema change depends on a meteor coming along.
        import tempfile as tf

        from .config import RecordConfig
        from .record.recorder import Recorder
        with tf.TemporaryDirectory() as empty_header:
            rcfg = RecordConfig()
            rcfg.directory = str(Path(empty_header) / "ev")
            rec = Recorder(rcfg, 12000.0, np.linspace(-600, 600, 64), 11.7,
                           meta={"beacon": "GRAVES"})
            rec.start()
            html_file = Path(rcfg.directory) / "events.db"
            con2 = sq.connect(html_file)
            same_columns = {z[1] for z in con2.execute("PRAGMA table_info(events)")}
            con2.close()
            rec.close()
            ok &= _check("The database is created at startup, not with the "
                         "first event",
                         html_file.is_file() and "beacon" in same_columns,
                         "otherwise a quiet night would have delayed the "
                         "migration for hours")

        ok &= _check("The event table knows the beacon",
                     "beacon" in columns and "beacon" in MIGRATIONS,
                     "as a column and as a migration for existing files")
        # Old database: the column is missing, the report must read it
        # anyway.
        con.execute("ALTER TABLE events RENAME TO alt")
        con.execute("CREATE TABLE events AS SELECT id, utc, t_start, duration,"
                    " kind, peak_snr_db, peak_freq, f_min, f_max,"
                    " doppler_slope, bandwidth_hz, n_frames, path FROM alt")
        con.commit()
        without_column = {z[1] for z in con.execute("PRAGMA table_info(events)")}
        con.close()
        old_report = collect(old_db_path, t.date(), None)
        ok &= _check("A database without the column is still read",
                     "beacon" not in without_column and len(old_report.rows) == 1
                     and old_report.beacons == [],
                     f"{len(old_report.rows)} event read, beacon unknown "
                     "instead of guessed")
        ok &= _check("Then the configuration applies again",
                     "GRAVES 143.050 MHz" in header(
                         station=StationConfig(beacon="GRAVES"),
                         signal_freq=143_050_000.0),
                     "what is not in the data comes from [station]")

        starter = make_desktop_entry(
            root / "x.desktop", python="/usr/bin/python3",
            comment="Meteor scatter reception: BRAMS 49.970 MHz")
        exec_row = next(z for z in starter.read_text().splitlines()
                     if z.startswith("Comment="))
        ok &= _check("The Linux launcher no longer claims anything wrong",
                     "BRAMS" in exec_row and "143" not in exec_row, exec_row)

        starter = make_desktop_entry(
            root / "y.desktop", python="/opt/py thon/python3",
            workdir=root, log="scanner 100%.log", awake=True)
        exec_row = next(z for z in starter.read_text(encoding="utf-8")
                     .splitlines() if z.startswith("Exec="))
        ok &= _check("Exec line follows the Freedesktop rule: only double "
                     "quotes outside, percent doubled",
                     ' sh -c "exec ' in exec_row and exec_row.endswith('2>&1"')
                     and "100%%.log" in exec_row, exec_row)
    return ok


def test_beacon_column() -> bool:
    """The beacon per event: write, migrate, show in the report."""
    import sqlite3
    import tempfile
    from datetime import datetime, timezone

    from .config import StationConfig
    from .record.recorder import SCHEMA
    from .report.daily import collect, write

    def db_with(new_db_path, entries):
        db = sqlite3.connect(new_db_path)
        db.executescript(SCHEMA)
        t = datetime(2026, 5, 9, 2, 0, tzinfo=timezone.utc)
        for i, (beacon_name, snr) in enumerate(entries):
            db.execute(
                "INSERT INTO events (utc,t_start,duration,kind,peak_snr_db,"
                "peak_freq,f_min,f_max,doppler_slope,bandwidth_hz,n_frames,"
                "path,beacon) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (t.isoformat(), t.timestamp() + i, 0.4, "underdense", snr,
                 5.0, 3.0, 7.0, 0.0, 2.0, 5, "", beacon_name))
        db.commit()
        db.close()
        return collect(new_db_path, t.date(), None)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def header(rep, **kw) -> str:
            import re
            html_file = write(root / "k.html", rep, audio=False, **kw)
            return re.search(r"<small>(.*?)</small>",
                             html_file.read_text(encoding="utf-8")).group(1)

        pure = db_with(root / "rein.db", [("GRAVES", 18.0), ("GRAVES", 15.0)])
        ok = _check("A beacon in the data is in the header",
                    pure.beacons == ["GRAVES"]
                    and "GRAVES 143.050 MHz" in header(
                        pure, station=StationConfig(beacon="GRAVES"),
                        signal_freq=143_050_000.0),
                    "GRAVES 143.050 MHz")

        # The case that was invisible without the column.
        mixed = db_with(root / "misch.db",
                       [("GRAVES", 18.0), ("BRAMS", 16.0), ("GRAVES", 14.0)])
        mixed_header = header(mixed, station=StationConfig(beacon="GRAVES"),
                        signal_freq=143_050_000.0)
        ok &= _check("Two beacons are both named",
                     mixed.beacons == ["BRAMS", "GRAVES"]
                     and "BRAMS + GRAVES" in mixed_header,
                     mixed_header)
        # The frequency is only in the configuration, not per event - with
        # two beacons it would be wrong for half of the rows.
        ok &= _check("Then the frequency is left out",
                     "MHz" not in mixed_header,
                     "it would be wrong for one of the two beacons")

        import re
        mixed_html = (root / "k.html").read_text(encoding="utf-8")
        ok &= _check("And the report says that it counts them together",
                     "This day contains events from" in mixed_html
                     and "BRAMS and GRAVES" in mixed_html,
                     "rate and course of the day then say nothing about a "
                     "single beacon")

        # What is in the data takes precedence over the configuration.
        other_header = header(pure, station=StationConfig(beacon="BRAMS"),
                      signal_freq=49_970_000.0)
        ok &= _check("The data overrides the configuration",
                     "GRAVES" in other_header and "BRAMS" not in other_header
                     and "MHz" not in other_header,
                     "GRAVES was recorded, BRAMS is configured - the "
                     "report names what was recorded")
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
    weak = []
    for role in ("text", "muted", "accent"):
        for background in ("bg", "surface"):
            d = contrast(getattr(DARK, role), getattr(DARK, background))
            h = contrast(getattr(LIGHT, role), getattr(LIGHT, background))
            if d >= 4.5 and h < 4.5:
                weak.append(f"{role}/{background} {h:.2f}:1")
    for art in DARK.kinds:
        d, h = (contrast(DARK.kinds[art], DARK.bg),
                contrast(LIGHT.kinds[art], LIGHT.bg))
        if d >= 4.5 and h < 4.5:
            weak.append(f"class {art} {h:.2f}:1")
    ok = _check("Light keeps up wherever dark achieves 4.5:1",
                not weak,
                "accent light {contrast(LIGHT.accent, LIGHT.bg):.2f}:1 "
                "against {contrast(DARK.accent, DARK.bg):.2f}:1 dark"
                if not weak else ", ".join(weak))
    # The accent of the dark scheme *must* fail on white - otherwise the
    # second palette would not be needed at all, nor would this test.
    ok &= _check("Hence an accent of its own for light",
                 contrast(DARK.accent, LIGHT.bg) < 3.0
                 and LIGHT.accent != DARK.accent,
                 f"{DARK.accent} on white only "
                 f"{contrast(DARK.accent, LIGHT.bg):.2f}:1")

    # Eight hues, two versions each - and none may fall below the bar that
    # also applies to the base palette.  The stricter of the two backgrounds
    # is the tile surface, not the page background.
    from .report.theme import ACCENTS, accent_name
    thin = []
    for tone in ACCENTS:
        for mode_name in ("dark", "light"):
            pal, _ = resolve(mode_name, tone)
            for background, surface_name in ((pal.bg, "page"), (pal.surface, "tile")):
                if contrast(pal.accent, background) < 4.5:
                    thin.append(f"{tone}/{mode_name}/{surface_name} "
                                 f"{contrast(pal.accent, background):.2f}:1")
            if contrast(pal.on_accent, pal.accent) < 4.5:
                thin.append(f"{tone}/{mode_name} text on the accent")
    ok &= _check("All eight colors work in both schemes",
                 not thin,
                 f"{len(ACCENTS)} colors x 2 versions, weakest value "
                 f"{min(contrast(resolve(m, t)[0].accent, resolve(m, t)[0].surface) for t in ACCENTS for m in ('dark', 'light')):.2f}:1"
                 if not thin else ", ".join(thin))
    ok &= _check("Orange stays bit for bit what it was",
                 resolve("dark", "orange")[0].accent == "#ff7300"
                 and resolve("light", "orange")[0].accent == "#b85000",
                 "existing reports look the same when created again")
    ok &= _check("German names are accepted",
                 accent_name("blau") == "blue"
                 and accent_name("GREY") == "gray"
                 and accent_name("Violett") == "violet",
                 "blau -> blue, GREY -> gray")
    ok &= _check("Unknown color is refused",
                 _raises(lambda: accent_name("neon"), ValueError),
                 "instead of silently falling back to orange")
    # The text *on* the accent is determined anew, not kept: what is right
    # on orange is not right on violet.
    light_on = {resolve("dark", t)[0].on_accent for t in ACCENTS}
    ok &= _check("The text on the accent follows it",
                 len(light_on) >= 1 and all(
                     contrast(resolve(m, t)[0].on_accent,
                              resolve(m, t)[0].accent) >= 4.5
                     for t in ACCENTS for m in ("dark", "light")),
                 ("the one of the two base colors with more contrast is "
                  "chosen"))

    for mode_name in MODES:
        css = stylesheet(mode_name)
        background, counterpart = resolve(mode_name)
        ok &= _check(f"Style sheet {mode_name}: palette is on :root",
                     css.startswith(":root {")
                     and f"--bg: {background.bg};" in css
                     and ("prefers-color-scheme" in css) == (counterpart is not None),
                     f"{len(css)} characters"
                     + (", with media query" if counterpart else ""))
    ok &= _check("Unknown scheme is refused",
                 _raises(lambda: stylesheet("neon"), ValueError),
                 "instead of silently falling back to dark")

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

        number = {}
        for mode_name in MODES:
            html_file = write(root / f"{mode_name}.html", report, StationConfig(),
                          audio=False, theme=mode_name)
            text = html_file.read_text(encoding="utf-8")
            number[mode_name] = len(re.findall(
                r'<img[^>]*alt="(?:Hourly counts|Duration against SNR)"', text))
        ok &= _check("With auto every chart is contained twice",
                     number["dark"] == number["light"] == 2 and number["auto"] == 4,
                     f"dark {number['dark']}, light {number['light']}, auto "
                     f"{number['auto']} - a raster image cannot follow a "
                     "media query")
        # The accent must reach the style sheet *and* the charts.  The noise
        # chart did not get it at first: it derived its palette from a mere
        # light/dark switch.
        blue = write(root / "blau.html", report, StationConfig(),
                     audio=False, theme="dark", accent="blue")
        btext = blue.read_text(encoding="utf-8")
        ok &= _check("The accent is in the style sheet",
                     "--accent: #429eff;" in btext
                     and "#ff7300" not in btext.split("</style>")[0],
                     "no orange left")

        auto = (root / "auto.html").read_text(encoding="utf-8")
        ok &= _check("and is switched by classes",
                     'class="only-light"' in auto
                     and 'class="only-dark"' in auto
                     and ".only-light { display: none; }" in auto,
                     "without a preference the dark version applies")
        # No color burned into the body: with auto only the browser decides
        # which palette applies.
        body_html = auto.split("</style>")[1]
        fixed = [f for f in re.findall(r'style="[^"]*?(#[0-9a-fA-F]{3,8})', body_html)]
        ok &= _check("No fixed color in the body",
                     not fixed, f"{len(fixed)} found" if fixed
                     else "Class colors appear as var(--kind-...)")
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

    picture = render()
    ok = _check("Logo has the intended height",
                picture.height == HEIGHT and picture.mode == "RGBA"
                and 2.5 < picture.width / picture.height < 5.0,
                f"{picture.width}x{picture.height}, aspect ratio "
                f"{picture.width / picture.height:.2f}")

    px = np.asarray(picture).astype(np.int16)
    rgb, alpha = px[..., :3], px[..., 3]
    ok &= _check("The background is transparent",
                 alpha[0, 0] == 0 and alpha[-1, -1] == 0
                 and float((alpha == 0).mean()) > 0.5,
                 f"{100 * float((alpha == 0).mean()):.0f} % of the area "
                 "free - the report shows through")

    # Two colors: "meteor" light, "scan" in the accent.  Tested via the
    # pixels set, not via coordinates - those shift with every font, the
    # colors do not.
    opaque = alpha > 200
    warm = opaque & (rgb[..., 0] > 200) & (rgb[..., 2] < 90)
    cold = opaque & (rgb[..., 2] > 180)
    ok &= _check("Both colors occur",
                 warm.sum() > 200 and cold.sum() > 200,
                 f"{int(warm.sum())} pixels in the accent {DARK.accent}, "
                 f"{int(cold.sum())} in the text color {DARK.text}")
    # The meteor is on the left, the accent within the word on the right -
    # between them is the light text.  If orange were found at one end only,
    # either the mark or the colored part of the word would be lost.
    warm_columns = np.nonzero(warm.any(0))[0]
    light_px = np.nonzero(cold.any(0))[0]
    ok &= _check("Mark on the left, colored part of the word on the right",
                 warm_columns.min() < light_px.min() and warm_columns.max() > light_px.max(),
                 f"accent from column {warm_columns.min()} to {warm_columns.max()}, "
                 f"text from {light_px.min()} to {light_px.max()}")

    # The header is 44 pixels high in the report.  There the mark still has
    # to be something - in the first drafts it turned into a smear.
    small_logo = picture.resize((round(picture.width * 44 / picture.height), 44),
                        Image.LANCZOS)
    kp = np.asarray(small_logo).astype(np.int16)
    visible = int(((kp[..., 3] > 128) & (kp[..., 0] > 200)
                    & (kp[..., 2] < 90)).sum())
    ok &= _check("At 44 pixels the accent remains visible",
                 visible > 40,
                 f"{visible} pixels still carry it")

    # A light background needs a version of its own: the text color of the
    # dark report reaches 1.23:1 on white.
    light_px = np.asarray(render(theme=LIGHT)).astype(np.int16)
    opaque_px = light_px[..., 3] > 200
    dark_text = opaque_px & (light_px[..., :3].max(-1) < 140)
    ok &= _check("The light version writes in dark",
                 int(dark_text.sum()) > 200,
                 f"{int(dark_text.sum())} dark pixels - legible on "
                 f"white, where {DARK.text} would disappear")

    with tempfile.TemporaryDirectory() as tmp:
        dark_logo, light_logo = write_pair(Path(tmp) / "logo.png")
        ok &= _check("Both files are created side by side",
                     dark_logo.is_file() and light_logo.is_file()
                     and light_logo.name == "logo-light.png",
                     f"{dark_logo.name} and {light_logo.name}")
        ok &= _check("and can be embedded",
                     all((_logo(f) or "").startswith("data:image/png;")
                         for f in (dark_logo, light_logo)),
                     f"{dark_logo.stat().st_size / 1024:.0f} kB and "
                     f"{light_logo.stat().st_size / 1024:.0f} kB")
        # The naming rule is the whole mechanism: if the report does not
        # find the sibling image, it silently stays with the dark logo.
        from .report.daily import _logo_for
        ok &= _check("The light palette finds the sibling image",
                     _logo_for(dark_logo, LIGHT) == _logo(light_logo)
                     and _logo_for(dark_logo, DARK) == _logo(dark_logo),
                     "logo-light.png beside logo.png")
        lonely = Path(tmp) / "allein.png"
        write_pair(lonely)[1].unlink()
        ok &= _check("Without a sibling image the one image is used",
                     _logo_for(lonely, LIGHT) == _logo(lonely),
                     "no silent error but the operator's decision")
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
    ok = _check("Icon has the requested size",
                small.size == (32, 32) and large.size == (256, 256)
                and large.mode == "RGBA",
                "32 and 256 pixels, with alpha channel")
    # Rounded square: the corner must be transparent, otherwise there is a
    # block in the dock instead of an icon.
    corners = [large.getpixel(xy)[3] for xy in
               ((1, 1), (254, 1), (1, 254), (254, 254))]
    ok &= _check("The corners are transparent",
                 max(corners) == 0 and large.getpixel((128, 128))[3] == 255,
                 f"corner alpha {max(corners)}, center alpha 255")

    # The head of the meteor sits at 66.5 % of the edge and is the brightest
    # spot of the image - and it is orange, not pink: orange added to blue
    # was the bug of the first version. The core itself is white-hot; the
    # color is in the fringe next to it - that is where the pink was in the
    # first version.
    head = large.getpixel((int(0.695 * 256), int(0.665 * 256)))
    core = large.getpixel((int(0.665 * 256), int(0.665 * 256)))
    grey = np.asarray(large.convert("L"), dtype=np.float32)
    brightest = np.unravel_index(int(np.argmax(grey)), grey.shape)
    ok &= _check("The meteor's head is the brightest spot",
                 abs(brightest[0] - 0.665 * 256) < 14
                 and abs(brightest[1] - 0.665 * 256) < 14,
                 f"brightest point at {brightest[1]}, {brightest[0]} pixels")
    ok &= _check("The head glows warm, not pink",
                 min(core) > 240 and head[0] > 240 and head[2] < 80
                 and head[0] > head[2] + 150,
                 f"core white, fringe RGB {head[0]}, {head[1]}, {head[2]}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # An image of one's own must replace the meteor and be fitted
        own = root / "eigen.png"
        Image.new("RGBA", (400, 100), (0, 255, 0, 255)).save(own)
        custom = render(256, own)
        mid = custom.getpixel((128, 128))
        ok &= _check("An image of your own replaces the drawing",
                     mid[1] > 200 and mid[0] < 60,
                     f"center RGB {mid[0]}, {mid[1]}, {mid[2]} - the "
                     "template, not the meteor")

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
        ok &= _check("ICNS container is consistent",
                     magic == b"icns" and total == len(raw)
                     and set(entries) == set(ICNS_TYPES),
                     f"{len(entries)} entries, stated length {total} = file "
                     f"size {len(raw)}")
        sizes = {tag: Image.open(io.BytesIO(blob)).size
                 for tag, blob in entries.items()}
        ok &= _check("Every entry is a PNG of the stated size",
                     all(sizes[tag] == (edge, edge)
                         for tag, edge in ICNS_TYPES.items()),
                     ", ".join(f"{tag.decode()}={edge}"
                               for tag, edge in ICNS_TYPES.items()))

        ico = write_ico(root / "icon.ico")
        with Image.open(ico) as im:
            have = sorted(im.info["sizes"])
        ok &= _check("ICO carries the Windows sizes",
                     (16, 16) in have and (256, 256) in have,
                     f"{len(have)} sizes from {have[0][0]} to {have[-1][0]}")

        # The application bundle: structure, permissions and the right
        # interpreter
        app = make_app(root, config="/pfad/config.toml", workdir=root,
                       python="/somewhere/.venv/bin/python", url="example.org")
        launcher = app / "Contents" / "MacOS" / "meteor-scanner"
        plist = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        ok &= _check("Application bundle is complete",
                     launcher.is_file() and os.access(launcher, os.X_OK)
                     and (app / "Contents" / "Resources" / "icon.icns").is_file()
                     and plist["CFBundleExecutable"] == "meteor-scanner"
                     and plist["CFBundleIconFile"] == "icon",
                     "start script executable, icon and Info.plist in place")
        script = launcher.read_text(encoding="utf-8")
        # The interpreter must not be resolved: in a venv bin/python points
        # to the system Python, and that does not know the packages.
        ok &= _check("The start script uses the interpreter unchanged",
                     "/somewhere/.venv/bin/python -m meteorscan" in script
                     and script.startswith("#!/bin/sh")
                     and f"cd {root.resolve()}" in script
                     and "exec " in script,
                     "venv path, change of directory and exec")
        # Bake options into the start script: what does not control the
        # building itself should apply again later when clicked.
        from .app import _passthrough, apply_args, build_parser
        from .config import Config as Cfg

        cases = {
            "The value after --make-app is not taken along":
                (["--config", "c.toml", "--make-app", ".", "--source", "rtl"],
                 ["--source", "rtl"]),
            "An option directly after it is kept":
                (["--make-app", "--source", "rtl", "--gain", "40"],
                 ["--source", "rtl", "--gain", "40"]),
            "Also in the form --option=value":
                (["--config=c.toml", "--make-app=~/Desktop", "--headless"],
                 ["--headless"]),
            "Negative values remain values":
                (["--make-app", ".", "--offset", "-2000", "--no-detect"],
                 ["--offset", "-2000", "--no-detect"]),
            "Log and keep-awake only control the build":
                (["--make-app", ".", "--make-app-log", "scanner.log",
                  "--make-app-awake", "--source", "rtl"],
                 ["--source", "rtl"]),
        }
        for label, (argv, want) in cases.items():
            ok &= _check(label, _passthrough(argv) == want,
                         " ".join(want) or "nichts")

        app2 = make_app(root / "mit", config="/path/c.toml", workdir=root,
                        python="/somewhere/python", extra=("--source", "rtl"))
        script2 = (app2 / "Contents" / "MacOS" / "meteor-scanner").read_text()
        ok &= _check("The options are in the start script",
                     script2.rstrip().endswith(
                         '--config /path/c.toml --source rtl "$@"'),
                     "first the configuration, then the options, then "
                     "whatever is added at startup")

        # Log and wake lock: the order in the script is what matters.
        # Redirect first, then bind the wake lock to the own identifier,
        # then exec - only that way does the lock apply to the scanner and
        # not to a shell that is long gone.
        app3 = make_app(root / "nacht", config="/path/c.toml", workdir=root,
                        python="/somewhere/python", log="scanner.log", awake=True,
                        extra=("--source", "rtl"))
        script3 = (app3 / "Contents" / "MacOS" / "meteor-scanner").read_text()
        rows = [line for line in script3.splitlines()
                if line and not line.startswith("#")]
        log_path = f"{root.resolve()}/scanner.log"
        ok &= _check("Log is appended to, with a separator line per start",
                     f"printf" in rows[1] and log_path in rows[1]
                     and rows[2] == f"exec >> {log_path} 2>&1",
                     "printf mark and exec redirection before the start")
        ok &= _check("A relative log path is made absolute",
                     script3.count(log_path) == 2
                     and " scanner.log" not in script3.replace(log_path, ""),
                     f"{log_path}")
        ok &= _check("Keep-awake is tied to its own process ID",
                     rows[3] == "caffeinate -is -w $$ &"
                     and rows[4].startswith("exec /somewhere/python"),
                     "caffeinate before the exec, tied to $$ - the ID "
                     "survives the exec")

        plain3 = make_app(root / "schlicht", workdir=root,
                          python="/somewhere/python")
        script4 = (plain3 / "Contents" / "MacOS" / "meteor-scanner").read_text()
        ok &= _check("Without the options the script stays plain",
                     "caffeinate" not in script4 and ">>" not in script4
                     and len(script4.splitlines()) == 4,
                     "four lines, no redirection, no keep-awake")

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
        own_cfg = Cfg()
        own_cfg.record.directory = "brams/events"
        ok &= _check(("Without an argument the reports follow the "
                      "configuration"),
                     events_db(own_cfg, "") == str(Path("brams/events")
                                                 / "events.db"),
                     events_db(own_cfg, ""))
        ok &= _check("An explicit argument overrides it",
                     events_db(own_cfg, "woanders.db") == "woanders.db",
                     "--daily PATH remains PATH")
        ok &= _check("Without a configuration everything stays as it was",
                     events_db(Cfg(), "") == str(Path("events") / "events.db"),
                     "events/events.db as before")
        # The option must remain distinguishable from "not given at all": it
        # is triggered via ``is not None``, and "" is not None.
        empty_args = parser.parse_args(["--daily"])
        no_args = parser.parse_args([])
        ok &= _check(("\"--daily\" without a value can be told from \"not "
                      "at all\""),
                     empty_args.daily == "" and no_args.daily is None,
                     "the empty text triggers it, None does not")

        ok &= _check("Signal source: configuration overrides the default, "
                     "--source overrides both",
                     from_file.source == "rtl" and overridden.source == "sim"
                     and plain.source == "sim",
                     "rtl from the file, sim by option, sim without either")

        # Half a coordinate: the report silently leaves the line out, and it
        # used to travel on as rx_lon=None into the geometry. Both must be
        # noticed before someone goes looking for it.
        import contextlib
        import io as _io

        def _apply(**site_args):
            cfg = Cfg()
            for k, v in site_args.items():
                setattr(cfg.station, k, v)
            out_buf = _io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                apply_args(cfg, parser.parse_args([]))
            return out_buf.getvalue(), cfg

        only_lat, c_lat = _apply(lat=51.23)
        only_lon, c_lon = _apply(lon=6.79)
        full_out, c_full = _apply(lat=51.23, lon=6.79)
        empty_args, c_empty = _apply()
        ok &= _check("Half a coordinate is reported",
                     "lon is missing" in only_lat and "lat is missing" in only_lon,
                     "in both directions, stating which one is missing")
        ok &= _check("Complete and entirely empty report nothing",
                     not full_out.strip() and not empty_args.strip(),
                     "no noise in the normal case")
        ok &= _check("ADS-B does not inherit half a coordinate",
                     c_lat.adsb.rx_lat is None and c_lon.adsb.rx_lat is None
                     and c_full.adsb.rx_lat == 51.23
                     and c_full.adsb.rx_lon == 6.79,
                     "rx_lat stays empty instead of travelling on with "
                     "rx_lon=None")

        ok &= _check("Bundle identifier from the station address",
                     plist["CFBundleIdentifier"] == "org.example.meteorscan"
                     and _identifier("") == "org.meteorscan.scanner",
                     f"{plist['CFBundleIdentifier']} from example.org")

        # Background service of the web interface: name from one's own
        # address, call with --serve, only written, not loaded
        from .bundle import make_web_service
        svc, label = make_web_service(root / "dienst", config="/path/c.toml",
                                      workdir=root, url="example.org",
                                      python="/somewhere/.venv/bin/python")
        text = svc.read_bytes()
        if svc.suffix == ".plist":
            unit = plistlib.loads(text)
            args_ = unit["ProgramArguments"]
            fine = (unit["Label"] == label and unit["KeepAlive"] is True
                    and unit["StandardOutPath"].endswith("web.log"))
        else:
            args_ = text.decode().split("ExecStart=")[1].split("\n")[0].split()
            fine = b"Restart=always" in text
        ok &= _check("Background service for the web interface",
                     label == "org.example.meteorscan.web" and fine
                     and args_[-1] == "--serve" and "/path/c.toml" in args_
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

        ok &= _check("Sections lie on the minute grid",
                     all(t % 60.0 == 0 for t in stamps),
                     f"{len(stamps)} sections")
        ok &= _check("partial first section is discarded",
                     len(stamps) == 5 and min(counts) > cfg.min_rows * row_rate,
                     f"{len(stamps)} of 6 kept, smallest {min(counts)} rows")
        # The true noise floor: mean of the band median.  The quantile mean
        # lies systematically below the expected value of the exponential
        # distribution, so it is tested against the data itself, not against
        # -95.
        truth = float(np.median(base, axis=1).mean())
        err = max(abs(f - truth) for f in floors)
        ok &= _check("Noise floor matches the band median", err < 0.1,
                     f"largest deviation {err:.3f} dB from {truth:.2f}")

        # A second pass over the same data must not double anything.
        sweep(base)
        again = db.execute("SELECT COUNT(*) FROM noise").fetchone()[0]
        ok &= _check("second run overwrites instead of duplicating",
                     again == len(stamps), f"{again} rows")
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
    ok &= _check("a meteor does not shift the noise floor", shift < 0.01,
                 f"{shift:.4f} dB for a 40 dB echo across three bins")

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
    ok &= _check("Broadband impulses are counted",
                 all(5.0 < r < 9.0 for r in impulses),
                 "per minute " + ", ".join(f"{r:.1f}" for r in impulses))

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
        ok &= _check("Series is read completely", len(series) == 4 * 120,
                     f"{len(series)} sections, {series.hours:.1f} h")

        drift = series.drift_db_per_day()
        ok &= _check("Drift is found", abs(drift - 0.4) < 0.05,
                     f"{drift:+.3f} instead of +0.400 dB/day, despite the "
                     "gap on the third day")

        hot = series.hot_bins()
        line_hz = float(freqs[600])
        ok &= _check("Interference line is found",
                     bool(hot) and abs(hot[0][0] - line_hz) < 2.0,
                     f"{hot[0][0]:+.1f} Hz in {hot[0][1]} of {len(series)} "
                     "sections" if hot else "nothing found")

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
        ok &= _check("pure noise reports no interference line",
                     not plain.hot_bins(),
                     "strongest excess on average "
                     f"{plain.line_db.mean():.2f} dB - that is the base "
                     "that a fixed dB threshold would wrongly report")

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
        ok &= _check("Database without the bin column remains readable",
                     len(old_series) == len(series)
                     and not old_series.hot_bins(),
                     f"{len(old_series)} sections kept, interference lines "
                     "are not guessed without a bin number")

        # Cut out a day and check the grid
        one = series.day(datetime.fromtimestamp(start, tz=timezone.utc).date())
        ok &= _check("Day section hits the day", len(one) == 120,
                     f"{len(one)} sections")
        days, grid = series.grid()
        ok &= _check("Grid leaves the gap empty",
                     len(days) == 5 and np.isnan(grid[2]).all()
                     and np.isfinite(grid[0, :2]).all(),
                     f"{len(days)} days, third day "
                     f"{int(np.isnan(grid[2]).sum())}/24 empty")

        # Drawing must run through without an exception - both ways: with
        # the grid (several days) and without it (one day).
        import io as _io
        for label, data in (("several days", series), ("one day", one)):
            buf = _io.BytesIO()
            noisereport.write(buf, data, fmt="png")
            ok &= _check(f"Chart is created ({label})",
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
                # Do not outrun the writer: under load it would drop rows.
                while writer._queue.qsize() > 512:
                    time.sleep(0.002)
        writer.close()

        # Only the second day
        t0 = day0 + 86400.0
        added, seconds = noisereport.scan_archive(archive, db_path, cfg,
                                                  t0=t0, t1=t0 + 86400.0)
        series = noisereport.load(db_path)
        inside = ((series.t >= t0) & (series.t < t0 + 86400.0)).all()
        ok &= _check("Time window limits the run",
                     added > 100 and inside,
                     f"{added} sections, {seconds/3600:.1f} h calculated, "
                     "all within the requested day")

        # Second run over the same period: nothing left to do
        again, seconds_again = noisereport.scan_archive(
            archive, db_path, cfg, t0=t0, t1=t0 + 86400.0)
        ok &= _check("covered hours are skipped",
                     again == 0 and seconds_again == 0.0,
                     f"{again} sections, {seconds_again:.0f} s calculated - "
                     "without this every daily report would cost the whole "
                     "archive")

        # ... but with refresh it is calculated, and the result is the same
        before = noisereport.load(db_path)
        noisereport.scan_archive(archive, db_path, cfg, t0=t0,
                                 t1=t0 + 86400.0, refresh=True)
        after = noisereport.load(db_path)
        same = (len(before) == len(after)
                and float(np.max(np.abs(before.floor_db - after.floor_db)))
                == 0.0)
        ok &= _check("refresh delivers the same values", same,
                     f"{len(after)} sections, deviation 0.000 dB")

        # The first day is still missing - the window left it out
        first = noisereport.load(db_path).between(day0, day0 + 7200.0)
        ok &= _check("the other day was left untouched", first.empty,
                     "no section outside the window")

        # Without a window it is added, and the levels differ the way they
        # were written.
        noisereport.scan_archive(archive, db_path, cfg)
        both = noisereport.load(db_path)
        low = both.between(day0, day0 + 7200.0).floor_db
        high = both.between(t0, t0 + 7200.0).floor_db
        gap = float(np.median(high) - np.median(low))
        ok &= _check("both days in the series, each with its own level",
                     len(low) > 100 and abs(gap - 6.0) < 0.1,
                     f"{gap:+.2f} dB difference, +6.00 was written")

        db = sqlite3.connect(db_path)
        doubled = db.execute("SELECT COUNT(*) - COUNT(DISTINCT t) "
                             "FROM noise").fetchone()[0]
        db.close()
        ok &= _check("no duplicate sections", doubled == 0,
                     f"{len(both)} sections, {doubled} duplicates")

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
    ok = _check("The ping has the intended length",
                len(w) == int(LENGTH * RATE)
                and abs(np.abs(w).max() - PEAK) < 1e-9,
                f"{1000 * len(w) / RATE:.0f} ms, peak {np.abs(w).max():.2f}")
    # A jump at the start or end *is* the click.  Both ends must be at zero,
    # and no step may stand out.
    max_step = float(np.abs(np.diff(w)).max())
    ok &= _check("It begins and ends at zero",
                 abs(w[0]) < 1e-12 and abs(w[-1]) < 1e-12,
                 f"beginning {w[0]:+.0e}, end {w[-1]:+.0e} - no click")
    # The largest step of a clean oscillation is that of the fastest partial
    # at full level: 2*pi*f/RATE times the amplitude.
    step_limit = 2 * np.pi * 2 * TONE / RATE * PEAK * 1.3
    ok &= _check("No jump in the curve",
                 max_step < step_limit,
                 f"largest step {max_step:.4f}, at most {step_limit:.4f} by "
                 "calculation")

    spectrum_ = np.abs(np.fft.rfft(w * np.hanning(len(w))))
    frq = np.fft.rfftfreq(len(w), 1.0 / RATE)

    def level_at(target_hz: float) -> float:
        i = int(np.argmin(np.abs(frq - target_hz)))
        return 20 * np.log10(spectrum_[max(0, i - 6):i + 6].max() / spectrum_.max())

    ok &= _check("Fundamental and octave are in the right place",
                 abs(level_at(TONE)) < 0.1
                 and abs(level_at(2 * TONE) - OVERTONE_DB) < 2.0,
                 f"{TONE:.0f} Hz {level_at(TONE):+.1f} dB, {2 * TONE:.0f} Hz "
                 f"{level_at(2 * TONE):+.1f} dB (intended {OVERTONE_DB:+.0f})")
    # The decay turns the beep into a stroke.
    i = int(DECAY * RATE)
    ending_db = 20 * np.log10(np.abs(w[i - 100:i + 100]).max() / np.abs(w).max())
    ok &= _check("It decays instead of standing still",
                 -12.0 < ending_db < -4.0,
                 f"after one time constant ({1000 * DECAY:.0f} ms) "
                 f"{ending_db:+.1f} dB")

    with tempfile.TemporaryDirectory() as tmp:
        wav_path = write_wav(Path(tmp) / "ping.wav")
        with wave.open(str(wav_path), "rb") as fh:
            form = (fh.getnchannels(), fh.getsampwidth(),
                    fh.getframerate(), fh.getnframes())
        ok &= _check("The file is a usable WAV",
                     form == (1, 2, RATE, len(w)),
                     f"{form[0]} channel, {8 * form[1]} bit, {form[2]} Hz, "
                     f"{form[3]} values, {wav_path.stat().st_size / 1024:.0f} "
                     "kB")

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
        "off = a.play();\n"
        "a.enabled = True;\n"
        "on = a.play();\n"
        "b = [bell_icon(x).pixmap(BELL, BELL).toImage() for x in (True, False)];\n"
        "print('RESULT' + json.dumps({'made': a.available, 'error': a.error,"
        " 'off': off, 'on': on, 'differs': b[0] != b[1],"
        " 'edge': b[0].size().width()}))")
    proc = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, timeout=120)
    result_rows = [z for z in proc.stdout.splitlines() if z.startswith("RESULT")]
    if not result_rows:
        ok &= _check("Qt part can be checked", False,
                     (proc.stderr or "no output")[-160:])
    else:
        r = json.loads(result_rows[0][len("RESULT"):])
        ok &= _check("Without an audio device at most the sound fails",
                     proc.returncode == 0,
                     f"created: {r['made']}, error: {r['error'] or 'none'}")
        ok &= _check("Switched off, it stays silent",
                     r["off"] is False and r["on"] is r["made"],
                     "play() reports whether it really played")
        ok &= _check("The bell distinguishes its states",
                     r["differs"] is True and r["edge"] == 64,
                     "on and off are not the same image - the switched-off "
                     "state is struck through, not just paler")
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
    ok0 = _check("Headless, the alert sound stays unloaded", still == 0,
                 f"{still} sound modules after 'import meteorscan.app'")

    headless = count("import meteorscan.app")
    report = count("import meteorscan.report.daily, meteorscan.ui.icon")
    web = count("import meteorscan.web")
    gui = count("from meteorscan.ui import MainWindow")

    ok = ok0 and _check("Headless run does without Qt", headless == 0,
                f"{headless} Qt modules after 'import meteorscan.app'")
    ok &= _check("Report and icon as well", report == 0,
                 f"{report} Qt modules - matplotlib and PIL are enough")
    ok &= _check("The web interface as well", web == 0,
                 f"{web} Qt modules after 'import meteorscan.web'")
    ok &= _check("The window still loads Qt", gui > 20,
                 f"{gui} Qt modules as soon as MainWindow is fetched")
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

    ok = _check("Home network is recognized",
                all(lan_client(a) for a in ("192.168.1.5", "10.0.0.2",
                                            "127.0.0.1", "::1",
                                            "::ffff:192.168.178.20",
                                            "fe80::1%en0")),
                "192.168/16, 10/8, loopback, IPv4 in IPv6, link-local")
    ok &= _check("Outside senders are refused",
                 not any(lan_client(a) for a in ("8.8.8.8", "2a00:1450::1",
                                                 "kein-ip")))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "config.toml").write_text("secret = 1\n")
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
            "\n===== 2026-08-24 =====\n[watchdog] Restarting the source\n"
            "\n===== today =====\nRTL-SDR #0 running\n")

        cfg = Config()
        cfg.archive.enabled = True
        station = Station(cfg, root)
        st = station.status()
        ok &= _check("Status counts only meteors of today",
                     st["total_today"] == (3 if rows[3][0].date() == now.date()
                                           else 2) and st["last_hour"] == 2,
                     f"today {st['total_today']}, last hour "
                     f"{st['last_hour']}, aircraft not counted")
        ok &= _check("Fresh archive means: receiving", st["live"],
                     f"file is {st['archive']['age']:.0f} s old")
        ok &= _check("Old watchdog restart is not counted",
                     st["watchdog"] == 0 and st["log"] == ["RTL-SDR #0 running"],
                     "only the section since the last start")
        old = time.time() - 120
        os.utime(current, (old, old))
        ok &= _check("Stale archive means: stopped",
                     not station.status()["live"], "120 s without a new row")
        hours = station.hourly(day)
        ok &= _check("Hourly rate for the live view",
                     sum(hours) == st["total_today"],
                     f"{sum(hours)} meteors spread over 24 hours")

        job = ReportJob(lambda tag: [sys.executable, "-c",
                                     f"print('report {tag}')"])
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
            ok &= _check("Status page is served",
                         code == 200 and b"Overdense" in page
                         and b"spectro.png" in page, f"HTTP {code}")
            # The same large view as in the daily report: frame, script and
            # cards with metadata and sound that the script serves.
            ok &= _check("Start page opens images in the large view",
                         b'id="lightbox"' in page and b"lb-next" in page
                         and b"js-info" in page and b"facts-table" in page
                         and b'<audio preload="none" src="/file/' in page
                         and b"js-wav" in page and b"lb-wav" in page,
                         "as in the daily report")
            ok &= _check("Start page shows only the last 24 hours",
                         b"#5</span>" not in page and b"#1</span>" in page,
                         "meteor from 30 h ago only under Days")
            ok &= _check("Rejected events are not in the gallery",
                         b"Aircraft" not in page
                         and all(e["kind"] != "aircraft"
                                 for e in station.events()),
                         "same selection as in the daily report")
            code, _, page = get(f"/day/{day}")
            # The tile for rejected events at the top rightly names the
            # aircraft; only the section between the headings is checked.
            gallery, _, rest = (page.partition(b"<h2>Meteors</h2>")[2]
                                .partition(b"<h2>Rejected</h2>"))
            ok &= _check("Day view separates meteors and rejected events",
                         code == 200 and b"Aircraft" not in gallery
                         and b"Aircraft" in rest,
                         "aircraft only in the table below")
            day_rows = station.days()
            ok &= _check(("List of days counts meteors and rejected events "
                          "separately"),
                         day_rows and day_rows[0][2] == 1, f"{day_rows[:1]}")
            code, _, data = get("/status.json")
            ok &= _check("Status as JSON",
                         code == 200 and "live" in json.loads(data))
            rel = f"/file/events/{day}/120000_000/audio.wav"
            code, hdr, data = get(rel, {"Range": "bytes=10-19"})
            ok &= _check("Audio with byte range (for Safari)",
                         code == 206 and data == wav[10:20]
                         and hdr.get("Content-Range") ==
                         f"bytes 10-19/{len(wav)}", f"HTTP {code}")
            blocked = [get(p)[0] for p in (
                "/file/config.toml", "/file/events/../config.toml",
                "/file/events/%2e%2e/config.toml",
                f"/file/events/{day}/120000_000/iq.npz",
                "/file/events/events.db")]
            ok &= _check("Configuration, raw data and database stay closed",
                         blocked == [404] * 5, f"{blocked}")
            code, _, _ = get("/reports", method="POST", body="day=today",
                             headers={"Content-Type":
                                      "application/x-www-form-urlencoded"})
            ok &= _check("Report only from its own form", code == 403,
                         "refused without Origin")
            code, _, _ = get("/reports", method="POST", body="day=today",
                             headers={"Origin": "http://boese.example",
                                      "Content-Type":
                                      "application/x-www-form-urlencoded"})
            ok &= _check("A foreign page may not start a report",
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
            ok &= _check("Report from its own form runs",
                         code == 200 and last.get("ok")
                         and last.get("text") == ["report 2026-08-24"],
                         f"{last.get('text')}")
            # Statistics: the same selection as everywhere (aircraft not
            # counted), charts as real PNG, table as an attachment. The
            # archive in the test project is a broken file without a sidecar
            # file - the page must stand anyway.
            from_day = (now - timedelta(days=2)).date().isoformat()
            q = f"?start={from_day}&end={day}"
            code, _, page = get("/statistics" + q)
            ok &= _check("Statistics page is there",
                         code == 200 and b'href="/statistics"' in page
                         and b"timeline.png" in page
                         and b"colorgramme.png" in page
                         and b"days.png" in page, f"HTTP {code}")
            from .web.stats import Window
            r = station_pages_charts(server).range(Window(
                date.fromisoformat(from_day), date.fromisoformat(day)))
            want = sum(1 for t, k, _ in rows
                       if k != "aircraft" and t.date().isoformat() >= from_day)
            ok &= _check("Statistics count only meteors",
                         int(r.total.sum()) == want,
                         (f"{int(r.total.sum())} of {want}, without the "
                          "aircraft"))
            pngs = [get(f"/statistics/{n}.png" + q) for n in
                    ("timeline", "days", "colorgramme", "distributions")]
            ok &= _check("Statistics charts are PNG",
                         all(c == 200 and d[:4] == b"\x89PNG"
                             for c, _, d in pngs),
                         ", ".join(f"{len(d) // 1000} kB" for _, _, d in pngs))
            code, head, data = get("/statistics/days.png" + q + "&dl=1")
            ok &= _check("Chart can be downloaded",
                         "attachment" in head.get("Content-Disposition", ""),
                         head.get("Content-Disposition", ""))
            code, head, data = get("/statistics/hours.csv" + q)
            lines = data.decode().splitlines()
            ok &= _check("Hourly table as CSV",
                         code == 200 and len(lines) == 1 + 3 * 24
                         and lines[0].startswith("date;hour_utc;")
                         and "attachment" in head.get("Content-Disposition",
                                                      ""),
                         f"{len(lines) - 1} hours")
            code, head, data = get("/statistics/events.csv" + q)
            lines = data.decode().splitlines()
            ok &= _check("List of events as CSV",
                         code == 200 and len(lines) == 1 + want
                         and "aircraft" not in data.decode(),
                         f"{len(lines) - 1} meteors, without the aircraft")
            # The test project has no noise series: then no image, but a
            # sentence instead of a broken frame.
            code, _, _ = get("/statistics/noise.png" + q)
            ok &= _check("Without a noise series no noise chart",
                         code == 404 and b"No noise series" in page,
                         f"HTTP {code}")
            # Rejected: empty table, filled table, no table
            ok &= _check("Without rejected events a sentence",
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
            ok &= _check("Rejected events with chart and CSV",
                         b"1 rejected" in page2 and c_img == 200
                         and img_[:4] == b"\x89PNG"
                         and len(csv_.decode().splitlines()) == 2,
                         f"HTTP {c_img}, {c_csv}")
            c_z, _, img_z = get("/statistics/series.png" + q)
            ok &= _check("SNR and duration as a time series",
                         c_z == 200 and img_z[:4] == b"\x89PNG"
                         and b"series.png" in page2, f"HTTP {c_z}")
            db = sqlite3.connect(events / "events.db")
            db.execute("DROP TABLE rejected")
            db.commit()
            db.close()
            _, _, page3 = get("/statistics" + q)
            ok &= _check(("Old scanner without the table: note instead of "
                          "error"),
                         b"at its next start" in page3)

            # Comparison of years: with only one year a sentence instead of
            # a chart with one line; with two a real image.
            code, _, _ = get("/statistics/years.png" + q)
            ok &= _check("Comparison of years waits for the second year",
                         code == 404 and b"is so far available from" in page,
                         f"HTTP {code}")
            from .web.stats import chart_years, shift_year
            charts = station_pages_charts(server)
            win = Window(date.fromisoformat(from_day), date.fromisoformat(day))
            w = [(2025, charts.range(win)), (2026, charts.range(win))]
            img = chart_years(w, charts.theme, "viridis", "Test")
            from .web.stats import events
            ok &= _check("Comparison of years draws several years",
                         img[:4] == b"\x89PNG"
                         and shift_year(date(2024, 2, 29), 2025)
                         == date(2025, 2, 28),
                         "Feb 29 becomes Feb 28 in a common year")
            month_name = day[:7]
            code, head, data = get(f"/statistics/rmob.txt?month={month_name}")
            rows_ = data.decode().splitlines()
            y_, m_ = int(month_name[:4]), int(month_name[5:])
            day_rows = (date(y_ + m_ // 12, m_ % 12 + 1, 1)
                    - date(y_, m_, 1)).days
            ok &= _check("RMOB monthly file for download",
                         code == 200 and len(rows_) == day_rows + 2
                         and f'RMOB{m_:02d}{y_:04d}.TXT' in
                         head.get("Content-Disposition", "")
                         and b"RMOB monthly file" in page,
                         f"{day_rows} days plus header and total")
            code, _, _ = get("/statistics/rmob.txt?month=2026-13")
            ok &= _check("Nonsensical month is refused", code == 404)
            code, _, _ = get("/statistics/../config.toml")
            code2, _, _ = get("/statistics/secret.png")
            ok &= _check("Statistics serve only their own charts",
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
            ok &= _check("Time narrows down to full hours", got == want,
                         "night across midnight, swapped, unreadable"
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
            ok &= _check("Time applies to numbers, charts and CSV",
                         code == 200 and n_r == n_e
                         and sum(n_r) == int(full.total.sum())
                         and 0 < n_r[0]
                         and len(data.decode().strip().splitlines())
                         == parts[0].hours + 1
                         and set(pics) == {b"\x89PNG"}
                         and b'name="start_hour"' in pageh
                         and parts[0].query.replace("&", "&amp;").encode()
                         in pageh,
                         f"{n_r} of {int(full.total.sum())} meteors")
            ok &= _check("Period is put right",
                         (a, b) == (date(2026, 12, 1), date(2026, 12, 10))
                         and (d - c).days + 1 == MAX_DAYS and m
                         and k and (f - e).days == 6,
                         "swapped, too long, unreadable")
            ok &= _check("Nonsensical day is not executed",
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
        ok &= _check("Previous day is written once after 00:15 UTC",
                     started == ["2026-12-12"], f"{started}")
        started.clear()
        sched = Scheduler(station, fake, "", 30)
        for minute in (0, 10, 31):
            sched.tick(t.replace(hour=20, minute=minute))
        ok &= _check("report_every = 30 recalculates today every 30 min",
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
    ok = _check("Simulator writes to events-sim/ and archive-sim/",
                cfg.record.directory == SIM_EVENTS
                and cfg.archive.directory == SIM_ARCHIVE,
                f"{cfg.record.directory}, {cfg.archive.directory}")
    cfg, args = setup("--events", "probe", "--archive", "probe-archiv")
    sim_paths(cfg, args)
    ok &= _check("Explicit --events/--archive overrides",
                 cfg.record.directory == "probe"
                 and cfg.archive.directory == "probe-archiv")
    cfg, args = setup("--daily")
    ok &= _check("Report still reads the real database",
                 events_db(cfg, "") == str(Path("events") / "events.db"),
                 "even if the configuration names no source")
    return ok


def test_showers() -> bool:
    """Radiant model: geometry, calendar, and a shower put in and found."""
    from datetime import datetime, timezone

    from .report import showers

    ok = True
    tx, rx = (47.348, 5.5151), (51.23, 6.79)
    geminids = next(s for s in showers.SHOWERS if s.code == "GEM")

    # IMO calendar 2026: maximum on December 14 at 14 h UT.  Almanac:
    # sidereal time in Greenwich on 2000-01-01 at 12 h UT is 280.46 deg.
    when = datetime(2026, 12, 14, 14, tzinfo=timezone.utc).timestamp()
    lon = float(showers.solar_longitude([when])[0])
    ok &= _check("Solar longitude matches the published maximum",
                 abs(lon - geminids.peak) < 0.05, f"{lon:.2f} deg")
    noon = datetime(2000, 1, 1, 12, tzinfo=timezone.utc).timestamp()
    ok &= _check("Sidereal time",
                 abs(float(showers.sidereal_angle([noon])[0]) - 280.4606)
                 < 1e-3)

    # No echo without a trail: the radiant must be up somewhere between.
    # The Geminids sink to only 8 deg below the horizon here.
    curve = np.array(showers.diurnal_curve(geminids.ra, geminids.dec, geminids.population,
                                           tx, rx))
    theta = np.arange(len(curve)) * 360.0 / len(curve)
    mid = showers._unit(49.35, 6.1)
    height = np.array([mid @ showers._unit(geminids.dec, geminids.ra - a)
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
    stream = 14.0 * showers.expected(geminids, t, tx, rx) * cover
    y = rng.poisson(3.0 * cover + stream)
    got = showers.fit(geminids, t, y, cover, used, tx, rx)
    ok &= _check("A shower put in is found again",
                 got.clear and abs(got.share - stream.sum())
                 < 3.0 * got.share_error,
                 f"{got.share:.0f} +- {got.share_error:.0f}, "
                 f"put in {stream.sum():.0f}")
    ok &= _check("Background and shower add up to the counts",
                 abs(((got.background + got.stream) * cover)[used].sum()
                     - y.sum()) < 0.01 * y.sum())
    false = sum(showers.fit(geminids, t, rng.poisson(5.0 * cover), cover, used,
                            tx, rx).clear for _ in range(40))
    ok &= _check("Pure chance is not called a shower", false == 0,
                 f"{false} of 40 runs")
    summer = showers.hours(datetime(2026, 6, 25, tzinfo=timezone.utc), 72)
    ok &= _check("The right shower is picked, or none",
                 showers.strongest(t) is geminids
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
    print("Self-test of the signal chain")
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
               test_statusline(),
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
    print("Result:", "all tests passed" if ok else "FAILED")
    return 0 if ok else 1

"""Event detection in the spectrogram.

Three stages:

1. **Noise floor per bin.** A global threshold is no good - the noise
   floor is tilted across the band and drifts with the temperature.  For
   each bin a low quantile over a sliding window is estimated; it stays
   stable even if something transmits in a bin all the time.
2. **Hysteresis.** An event starts only above ``threshold_on`` but is
   followed down to ``threshold_off``.  Otherwise every ping falls apart
   into several fragments.
3. **Tracking.** Contiguous bins of a row are chained over time into
   tracks - with linear prediction, so that even quickly moving Doppler
   (head echo) remains a single track.
"""
from __future__ import annotations

import collections
import itertools
import math
from dataclasses import dataclass, field

import numpy as np

from ..config import DetectConfig
from ..dsp.spectrogram import SpectrumFrame


@dataclass
class Event:
    """A completed event."""
    t_start: float
    t_end: float
    peak_snr_db: float
    peak_freq: float
    peak_time: float
    f_min: float
    f_max: float
    #: Slope of the Doppler in Hz/s (regression line over the track).
    doppler_slope: float
    bandwidth_hz: float
    n_frames: int
    kind: str = "unknown"
    #: Identifier of the matched aircraft, if ADS-B is switched on.
    aircraft: str = ""
    #: (time, peak frequency, SNR) per row.
    trace: list[tuple[float, float, float]] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.t_end - self.t_start

    def as_dict(self) -> dict:
        return {
            "t_start": self.t_start, "t_end": self.t_end,
            "duration": self.duration, "kind": self.kind,
            "peak_snr_db": self.peak_snr_db, "peak_freq": self.peak_freq,
            "peak_time": self.peak_time, "f_min": self.f_min,
            "f_max": self.f_max, "doppler_slope": self.doppler_slope,
            "bandwidth_hz": self.bandwidth_hz, "n_frames": self.n_frames,
            "aircraft": self.aircraft,
        }


@dataclass
class _Segment:
    lo: int
    hi: int            # exclusive
    peak_bin: int
    peak_snr: float
    peak_freq: float
    f_lo: float
    f_hi: float


@dataclass
class _Track:
    ident: int
    samples: list[tuple[float, float, float]]   # (t, f, snr)
    last_frame: int
    last_lo: float
    last_hi: float
    triggered: bool                              # was ever above threshold_on

    @property
    def last_freq(self) -> float:
        return self.samples[-1][1]

    def predict(self) -> float:
        """Estimate the next frequency linearly from the last two points."""
        if len(self.samples) < 2:
            return self.last_freq
        (t0, f0, _), (t1, f1, _) = self.samples[-2], self.samples[-1]
        dt = t1 - t0
        if dt <= 0:
            return f1
        return f1 + (f1 - f0)


class Detector:
    def __init__(self, freqs: np.ndarray, row_rate: float,
                 cfg: DetectConfig | None = None) -> None:
        self.cfg = cfg or DetectConfig()
        self.freqs = np.asarray(freqs, dtype=np.float64)
        self.row_rate = float(row_rate)
        self.bin_width = float(abs(freqs[1] - freqs[0])) if len(freqs) > 1 else 1.0

        n_hist = max(8, int(round(self.cfg.noise_window * row_rate)))
        self._hist = np.zeros((n_hist, len(self.freqs)), dtype=np.float32)
        self._hist_n = 0
        self._hist_pos = 0
        self.noise_db = np.zeros(len(self.freqs), dtype=np.float32)
        #: Raw quantile without correction to the mean - substitute for
        #: occupied bins.
        self._q_raw = np.zeros(len(self.freqs), dtype=np.float32)
        #: First, rough estimate - from here on occupied bins are masked.
        self._min_hist = max(4, int(round(row_rate * 2.0)))
        #: From here on the estimate counts as reliable and detection
        #: starts.
        self._warmup = max(self._min_hist, int(round(row_rate * 8.0)))
        self._have_noise = False
        self.ready = False

        # The quantile of an exponentially distributed power signal lies
        # below its mean; the difference is known and is removed, so that
        # the stated SNR refers to the mean noise level.
        q = min(max(self.cfg.noise_quantile, 0.01), 0.99)
        self._quantile = q
        self._quantile_offset = -10.0 * math.log10(-math.log(1.0 - q))

        self._tracks: list[_Track] = []
        self._ids = itertools.count(1)
        self._frame_idx = 0
        #: (time, frequency) of completed events, for the repeat offender
        #: filter.
        self._history: collections.deque[tuple[float, float]] = collections.deque()
        #: Completed events still waiting for stragglers.
        self._merge_buf: list[Event] = []
        #: Band median of the latest rows, to recognize broadband impulses.
        self._band: collections.deque[float] = collections.deque()
        self._band_len = max(3, int(self.cfg.broadband_window * row_rate))
        #: This many rows are enough for a usable baseline.  Without this
        #: earlier start, half a minute would be unprotected after every
        #: start - and in a replay after every archive file.
        self._band_min = max(3, int(round(row_rate * 2.0)))
        #: Times of recognized broadband impulses.
        self._impulses: collections.deque[float] = collections.deque()

    # -- Noise floor -------------------------------------------------------
    def _update_noise(self, power_db: np.ndarray) -> None:
        row = power_db
        if self._have_noise:
            # Keep occupied bins out of the noise statistics.  Otherwise a
            # longer lasting echo raises its own noise floor and switches
            # itself off after a few seconds.  The substitute is the raw
            # quantile - substituted values then pull the estimate down
            # instead of up, which is the safe direction.
            hot = (power_db - self.noise_db) > self.cfg.threshold_off
            if hot.any():
                row = power_db.copy()
                row[hot] = self._q_raw[hot]
        self._hist[self._hist_pos] = row
        self._hist_pos = (self._hist_pos + 1) % len(self._hist)
        self._hist_n = min(self._hist_n + 1, len(self._hist))

        if self._hist_n < self._min_hist:
            return
        if self._have_noise and self._frame_idx % self.cfg.noise_update:
            return
        block = self._hist[:self._hist_n]
        q = np.quantile(block, self._quantile, axis=0).astype(np.float32)
        self._q_raw = self._guard(q)
        self.noise_db = (self._q_raw + self._quantile_offset).astype(np.float32)
        self._have_noise = True
        self.ready = self._hist_n >= self._warmup

    def _guard(self, q: np.ndarray) -> np.ndarray:
        """No bin may slip far below its neighbors.

        Substituting occupied bins has a stable wrong state: once the noise
        floor of a bin is too low, something there always counts as
        occupied, the low substitute fills the statistics and keeps the
        noise floor down.  The bin then reports events endlessly.  A single
        corrupted second at the start is enough to trigger this.

        The noise floor is smooth over frequency - measured, a bin deviates
        by at most 0.5 dB from the median of its neighbors.  A lower bound
        made of exactly this median breaks the state up without ever
        touching a healthy bin.
        """
        width = self.cfg.noise_guard_bins
        if width < 3 or self.cfg.noise_guard_db <= 0 or len(q) < width:
            return q
        from scipy.ndimage import median_filter
        lower = median_filter(q, size=width, mode="nearest") - self.cfg.noise_guard_db
        return np.maximum(q, lower).astype(np.float32)

    # -- Segmentation ------------------------------------------------------
    def _segments(self, snr: np.ndarray) -> list[_Segment]:
        mask = snr > self.cfg.threshold_off
        if not mask.any():
            return []
        self._close_gaps(mask)
        edges = np.diff(mask.astype(np.int8))
        starts = list(np.nonzero(edges == 1)[0] + 1)
        stops = list(np.nonzero(edges == -1)[0] + 1)
        if mask[0]:
            starts.insert(0, 0)
        if mask[-1]:
            stops.append(len(mask))

        out: list[_Segment] = []
        half = self.bin_width / 2.0
        for lo, hi in zip(starts, stops):
            peak = lo + int(np.argmax(snr[lo:hi]))
            out.append(_Segment(lo=lo, hi=hi, peak_bin=peak,
                                peak_snr=float(snr[peak]),
                                peak_freq=float(self.freqs[peak]),
                                f_lo=float(self.freqs[lo]) - half,
                                f_hi=float(self.freqs[hi - 1]) + half))
        return out

    def _close_gaps(self, mask: np.ndarray) -> None:
        """Close short gaps within a signal (in place)."""
        gap = self.cfg.merge_gap_bins
        if gap <= 0:
            return
        idx = np.flatnonzero(mask)
        if len(idx) < 2:
            return
        for a, b in zip(idx[:-1], idx[1:]):
            if 1 < b - a <= gap + 1:
                mask[a + 1:b] = True

    # -- Main loop ---------------------------------------------------------
    def feed(self, frame: SpectrumFrame) -> list[Event]:
        self._update_noise(frame.power_db)
        self._frame_idx += 1
        if not self.ready:
            # As long as the noise floor is only roughly estimated, any
            # threshold would produce nonsensical tracks that then live on
            # for minutes.  Measure first, then detect.  The rough estimate
            # already runs along and masks occupied bins, so that a signal
            # present from the very beginning does not spoil the statistics.
            # The broadband filter collects its baseline in this time, so
            # that it is armed from the first row that can report anything.
            if self._have_noise:
                self._note_impulse(frame.power_db - self.noise_db,
                                   frame.timestamp)
            return []
        snr = frame.power_db - self.noise_db
        self._note_impulse(snr, frame.timestamp)
        segments = self._segments(snr)

        used: set[int] = set()
        for track in self._tracks:
            idx = self._match(track, segments, used, frame.timestamp)
            if idx is None:
                continue
            seg = segments[idx]
            used.add(idx)
            track.samples.append((frame.timestamp, seg.peak_freq, seg.peak_snr))
            track.last_frame = self._frame_idx - 1
            track.last_lo, track.last_hi = seg.f_lo, seg.f_hi
            track.triggered |= seg.peak_snr >= self.cfg.threshold_on

        for i, seg in enumerate(segments):
            if i in used or seg.peak_snr < self.cfg.threshold_on:
                continue
            if len(self._tracks) >= self.cfg.max_tracks:
                break
            # No second track for the same signal: if the segment lies
            # within the range of a track that is still open, it belongs to
            # that one.
            tol = self.cfg.track_tol_hz
            if any(seg.f_lo - tol <= t.last_hi and seg.f_hi + tol >= t.last_lo
                   for t in self._tracks):
                continue
            self._tracks.append(_Track(
                ident=next(self._ids),
                samples=[(frame.timestamp, seg.peak_freq, seg.peak_snr)],
                last_frame=self._frame_idx - 1, last_lo=seg.f_lo,
                last_hi=seg.f_hi, triggered=True))

        self._close_stale()
        return self._release(frame.timestamp)

    def _match(self, track: _Track, segments: list[_Segment], used: set[int],
               now: float) -> int | None:
        """Find the matching segment for a track."""
        predicted = track.predict()
        gap = self._frame_idx - 1 - track.last_frame     # rows since last hit
        # The tolerance grows with the gap and with the Doppler rate so far
        step = abs(predicted - track.last_freq)
        tol = min((self.cfg.track_tol_hz + 0.5 * step) * (1 + gap),
                  self.cfg.max_jump_hz)
        best, best_dist = None, tol
        for i, seg in enumerate(segments):
            if i in used:
                continue
            if seg.f_lo - tol <= predicted <= seg.f_hi + tol:
                dist = abs(seg.peak_freq - predicted)
                if dist < best_dist or best is None:
                    best, best_dist = i, dist
        return best

    def _close_stale(self) -> None:
        alive: list[_Track] = []
        for track in self._tracks:
            if self._frame_idx - 1 - track.last_frame <= self.cfg.gap_frames:
                alive.append(track)
                continue
            event = self._finish(track)
            if event is not None:
                self._merge_buf.append(event)
        self._tracks = alive

    def flush(self) -> list[Event]:
        """Close all open tracks (end of the program)."""
        for track in self._tracks:
            event = self._finish(track)
            if event is not None:
                self._merge_buf.append(event)
        self._tracks = []
        return self._release(float("inf"))

    # -- Merging -----------------------------------------------------------
    def _connected(self, a: Event, b: Event) -> bool:
        gap = self.cfg.merge_gap_s
        if a.t_start - gap > b.t_end or b.t_start - gap > a.t_end:
            return False
        tol = self.cfg.merge_tol_hz
        return not (a.f_min - tol > b.f_max or b.f_min - tol > a.f_max)

    def _groups(self, events: list[Event]) -> list[list[Event]]:
        """Group parts that belong together (simple union-find)."""
        parent = list(range(len(events)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(events)):
            for j in range(i + 1, len(events)):
                if self._connected(events[i], events[j]):
                    parent[find(i)] = find(j)
        buckets: dict[int, list[Event]] = {}
        for i, ev in enumerate(events):
            buckets.setdefault(find(i), []).append(ev)
        return list(buckets.values())

    def _note_impulse(self, snr: np.ndarray, timestamp: float) -> None:
        """If the whole band rises, it was no meteor.

        A meteor echo occupies few of more than eight hundred bins; the
        median over all bins does not notice it.  A switching operation, an
        ignition spark or a power supply, on the other hand, raises every
        cell of the row at the same time.  The comparison is against the
        baseline of the last seconds, so that a slowly moving noise floor is
        not mistaken for an impulse.
        """
        band = float(np.median(snr))
        if len(self._band) >= self._band_min:
            base = float(np.median(self._band))
            if band > base + self.cfg.broadband_db:
                self._impulses.append(timestamp)
            cutoff = timestamp - self.cfg.merge_window - self.cfg.broadband_window
            while self._impulses and self._impulses[0] < cutoff:
                self._impulses.popleft()
        self._band.append(band)
        if len(self._band) > self._band_len:
            self._band.popleft()

    def _hit_by_impulse(self, event: Event) -> bool:
        row = 1.0 / self.row_rate
        return any(event.t_start - row <= t <= event.t_end + row
                   for t in self._impulses)

    def _release(self, now: float) -> list[Event]:
        """Emit finished groups, keep holding back those still in progress."""
        if not self._merge_buf:
            return []
        out: list[Event] = []
        keep: list[Event] = []
        for group in self._groups(self._merge_buf):
            newest = max(e.t_end for e in group)
            if newest > now - self.cfg.merge_window:
                keep.extend(group)      # more may still be added
                continue
            if len(group) == 1:
                event = group[0]
            else:
                samples: list[tuple[float, float, float]] = []
                for part in group:
                    samples.extend(part.trace)
                samples.sort(key=lambda s: s[0])
                merged = self._build(samples, max(e.bandwidth_hz for e in group))
                event = merged if merged is not None else group[0]
            # This order is on purpose: the broadband finding is the most
            # certain one, it comes from a measurement over the whole band.
            if self._hit_by_impulse(event):
                event.kind = "noise"
            elif self._is_repeat(event):
                event.kind = "carrier"
            else:
                event.kind = classify(event)
            self._history.append((event.t_end, event.peak_freq))
            out.append(event)
        self._merge_buf = keep
        return out

    def _finish(self, track: _Track) -> Event | None:
        if not track.triggered or len(track.samples) < 1:
            return None
        return self._build(track.samples, track.last_hi - track.last_lo)

    def _build(self, samples: list[tuple[float, float, float]],
               bandwidth: float) -> Event | None:
        times = np.array([s[0] for s in samples])
        freqs = np.array([s[1] for s in samples])
        snrs = np.array([s[2] for s in samples])

        # A single row is as long as the FFT window; the duration of a track
        # is the distance between the rows plus the duration of one row.
        row = 1.0 / self.row_rate
        duration = float(times[-1] - times[0]) + row
        if duration < self.cfg.min_duration:
            return None

        peak = int(np.argmax(snrs))
        if len(times) >= 2 and times[-1] > times[0]:
            slope = float(np.polyfit(times - times[0], freqs, 1)[0])
        else:
            slope = 0.0

        event = Event(
            t_start=float(times[0]) - row / 2.0,
            t_end=float(times[-1]) + row / 2.0,
            peak_snr_db=float(snrs[peak]), peak_freq=float(freqs[peak]),
            peak_time=float(times[peak]),
            f_min=float(freqs.min()), f_max=float(freqs.max()),
            doppler_slope=slope,
            bandwidth_hz=float(bandwidth),
            n_frames=len(samples),
            trace=[(float(t), float(f), float(s)) for t, f, s in samples])
        return event

    def _is_repeat(self, event: Event) -> bool:
        """Does something keep turning up on this frequency?  Then it is
        interference.
        """
        cutoff = event.t_end - self.cfg.repeat_window
        while self._history and self._history[0][0] < cutoff:
            self._history.popleft()
        near = sum(1 for _, f in self._history
                   if abs(f - event.peak_freq) <= self.cfg.repeat_tol_hz)
        return near >= self.cfg.repeat_min


def classify(event: Event) -> str:
    """Rough classification by duration, Doppler span and Doppler rate.

    A heuristic, no claim to completeness - the aircraft filter is later
    backed up by ADS-B.
    """
    span = event.f_max - event.f_min
    slope = abs(event.doppler_slope)
    if event.duration > 15.0 and span < 5.0:
        return "carrier"          # stationary interference or beacon
    if event.duration > 15.0 and span > 60.0:
        return "aircraft"         # long, smooth pass
    if event.duration < 0.6 and slope > 300.0:
        return "head_echo"
    if event.duration < 1.5:
        return "underdense"
    return "overdense"

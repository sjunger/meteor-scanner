"""Evaluation of the long-term noise floor series.

The series answers three questions that events alone cannot answer:

* **Is the station drifting?**  A noise floor rising over weeks means a
  loss of sensitivity - water in the cable, a dying preamplifier, a new
  source of interference in the neighborhood.  The count drops without
  anything having happened in the sky.
* **When is it quiet?**  The diurnal curve shows which hours are burdened
  by homemade noise.
* **What happened that night?**  A jump in the curve dates an outage to the
  minute.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np


@dataclass
class NoiseSeries:
    """The series as column vectors - the way it is drawn."""
    t: np.ndarray            # Unix time, start of the section
    floor_db: np.ndarray
    quiet_db: np.ndarray
    loud_db: np.ndarray
    impulses: np.ndarray
    line_db: np.ndarray
    line_hz: np.ndarray
    bins: np.ndarray
    rows: np.ndarray
    gain: np.ndarray         # NaN where nothing is stored
    interval: float = 60.0

    def __len__(self) -> int:
        return len(self.t)

    @property
    def empty(self) -> bool:
        return len(self.t) == 0

    @property
    def hours(self) -> float:
        """Time actually measured, not the span."""
        return float(len(self.t) * self.interval / 3600.0)

    @property
    def span(self) -> tuple[datetime, datetime]:
        return (datetime.fromtimestamp(float(self.t[0]), tz=timezone.utc),
                datetime.fromtimestamp(float(self.t[-1]) + self.interval,
                                       tz=timezone.utc))

    def day(self, target: date) -> "NoiseSeries":
        start = datetime(target.year, target.month, target.day,
                         tzinfo=timezone.utc).timestamp()
        return self.between(start, start + 86400.0)

    def between(self, t0: float, t1: float) -> "NoiseSeries":
        sel = (self.t >= t0) & (self.t < t1)
        return NoiseSeries(*(getattr(self, f)[sel] for f in
                             ("t", "floor_db", "quiet_db", "loud_db",
                              "impulses", "line_db", "line_hz", "bins",
                              "rows", "gain")),
                           interval=self.interval)

    def last_days(self, days: float) -> "NoiseSeries":
        if self.empty:
            return self
        end = float(self.t[-1]) + self.interval
        return self.between(end - days * 86400.0, end)

    # -- Key figures -------------------------------------------------------
    @property
    def median_db(self) -> float:
        return float(np.median(self.floor_db))

    @property
    def quietest(self) -> tuple[float, datetime]:
        k = int(np.argmin(self.floor_db))
        return (float(self.floor_db[k]),
                datetime.fromtimestamp(float(self.t[k]), tz=timezone.utc))

    @property
    def loudest(self) -> tuple[float, datetime]:
        k = int(np.argmax(self.floor_db))
        return (float(self.floor_db[k]),
                datetime.fromtimestamp(float(self.t[k]), tz=timezone.utc))

    def drift_db_per_day(self) -> float:
        """Slope of the noise floor in dB per day - over the daily medians.

        Not over the values per minute: a single disturbed afternoon
        contributes a thousand points, a quiet night just as many, and the
        line then follows what was measured longer instead of what changed.
        The median per day gives every day the same weight and survives an
        outage in the afternoon unharmed.
        """
        days, grid = self.grid()
        if len(days) < 3:
            return 0.0
        import warnings
        with warnings.catch_warnings():
            # A day without observing time is a whole row of NaN; nanmedian
            # warns about it, and here the warning is the answer, not the
            # problem - the day is dropped right afterwards.
            warnings.simplefilter("ignore", RuntimeWarning)
            daily = np.nanmedian(grid, axis=1)
        good = np.isfinite(daily)
        if good.sum() < 3:
            return 0.0
        index = np.arange(len(days), dtype=float)[good]
        return float(np.polyfit(index, daily[good], 1)[0])

    def gain_changes(self) -> list[tuple[datetime, float, float]]:
        """Where the gain changed.

        At these points a jump in the noise floor is a change of equipment
        and no statement about interference - without this warning it would
        be read as drift.
        """
        out: list[tuple[datetime, float, float]] = []
        valid = ~np.isnan(self.gain)
        if valid.sum() < 2:
            return out
        idx = np.flatnonzero(valid)
        for a, b in zip(idx[:-1], idx[1:]):
            if self.gain[a] != self.gain[b]:
                out.append((datetime.fromtimestamp(float(self.t[b]),
                                                   tz=timezone.utc),
                            float(self.gain[a]), float(self.gain[b])))
        return out

    def hot_bins(self, sigma: float = 5.0,
                 min_count: int = 6) -> list[tuple[float, int, float]]:
        """Frequencies that hold the largest excess suspiciously often.

        ``line_db`` alone is no good as an indicator of interference: the
        maximum over eight hundred frequency bins lies about 3 dB above the
        noise floor even with pure noise, and measured over the existing
        archive its distribution was a smooth bell exactly there - a fixed
        dB threshold would have reported noise as an interference line.

        What separates an interference line from noise is not its height but
        that it stays in place: it is always in the same bin.  Counted over
        many sections, the maximum of a noisy band is uniformly distributed,
        hence Poisson distributed with ``lambda = sections / bins``; a bin
        that lies clearly above that has a reason.  On the own archive (1333
        sections, 819 bins, lambda = 1.6) the most frequent bin came to 7
        hits with a threshold of 9.7 - correctly recognized as nothing.
        """
        if len(self) < 30:
            return []
        bins = float(np.median(self.bins))
        # NaN means: a series from a version that did not record the number
        # of bins yet.  Without it there is no telling how often a bin may
        # hold the maximum purely by chance - then better report nothing
        # than guess.  ``not (bins >= 2)`` also catches NaN; ``bins < 2``
        # alone would be wrong for NaN.
        if not (bins >= 2):
            return []
        values, counts = np.unique(np.round(self.line_hz, 1),
                                   return_counts=True)
        lam = len(self) / bins
        limit = max(min_count, lam + sigma * np.sqrt(lam))
        out = []
        for value, count in zip(values, counts):
            if count >= limit:
                sel = np.round(self.line_hz, 1) == value
                out.append((float(value), int(count),
                            float(np.median(self.line_db[sel]))))
        return sorted(out, key=lambda row: -row[1])

    def hourly(self) -> tuple[np.ndarray, np.ndarray]:
        """Median and spread per hour of the day, over all days."""
        hour = ((self.t // 3600) % 24).astype(int)
        med = np.full(24, np.nan)
        spread = np.full(24, np.nan)
        for h in range(24):
            sel = self.floor_db[hour == h]
            if len(sel):
                med[h] = np.median(sel)
                spread[h] = np.percentile(sel, 90) - np.percentile(sel, 10)
        return med, spread

    def grid(self) -> tuple[list[date], np.ndarray]:
        """Days x 24 hours, cell value = median of the noise floor.

        The same arrangement as the colorgramme of the events - laid over
        each other, the two show whether a weak night was due to the sky or
        to the receiver.
        """
        if self.empty:
            return [], np.zeros((0, 24))
        stamps = [datetime.fromtimestamp(float(x), tz=timezone.utc)
                  for x in self.t]
        first, last = stamps[0].date(), stamps[-1].date()
        days = [first + timedelta(days=i)
                for i in range((last - first).days + 1)]
        index = {d: i for i, d in enumerate(days)}
        total = np.zeros((len(days), 24))
        count = np.zeros((len(days), 24))
        for stamp, value in zip(stamps, self.floor_db):
            total[index[stamp.date()], stamp.hour] += value
            count[index[stamp.date()], stamp.hour] += 1
        with np.errstate(invalid="ignore"):
            grid = np.where(count > 0, total / np.maximum(count, 1), np.nan)
        return days, grid


#: Columns of the series, in the order of the fields of
#: :class:`NoiseSeries`.
COLUMNS = ("t", "floor_db", "quiet_db", "loud_db", "impulses", "line_db",
           "line_hz", "bins", "rows", "gain")


def load(db_path: str | Path, interval: float = 60.0) -> NoiseSeries:
    """Read the series from the event database.

    Missing columns are filled with NULL instead of letting the query fail.
    A database from an older version should keep its series - it is the one
    thing that cannot be repeated.  The first draft caught the schema error
    and returned an *empty* series: a database with 1341 sections then
    looked as if nothing had ever been measured, and the daily report left
    the section out without a comment.
    """
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(path)
    db = sqlite3.connect(path)
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(noise)")}
        if not have:
            rows = []                 # table does not exist yet
        else:
            select = ", ".join(c if c in have else f"NULL AS {c}"
                               for c in COLUMNS)
            rows = db.execute(
                f"SELECT {select} FROM noise ORDER BY t").fetchall()
    finally:
        db.close()
    if not rows:
        empty = np.zeros(0)
        return NoiseSeries(*[empty] * len(COLUMNS), interval=interval)
    cols = list(zip(*rows))
    arrays = [np.asarray([np.nan if v is None else v for v in col],
                         dtype=float) for col in cols]
    return NoiseSeries(*arrays, interval=interval)


def _file_buckets(path: Path, interval: float,
                  min_rows: float) -> set[float] | None:
    """Which sections this archive file will yield - without reading it.

    Only the column of time stamps is read; the power values stay untouched.
    Measured, that takes 8 ms instead of 18 ms for one hour - and answers
    the question whether a file is already covered *exactly* instead of
    approximately.

    The first draft instead estimated from start and end how many sections
    to expect and let a shortfall of 2 percent pass.  That missed the point
    with real dropouts: two hours with gaps never counted as covered and
    were calculated anew with every daily report.  Here the same rule
    applies as for writing - a section counts if it has enough rows -, and
    thus expectation and result agree.
    """
    import numpy as np

    from ..archive.format import read_sidecar, record_dtype

    meta = read_sidecar(path)
    dtype = record_dtype(int(meta["bins"]))
    rows = path.stat().st_size // dtype.itemsize
    if rows == 0:
        return None
    data = np.memmap(path, dtype=dtype, mode="r", shape=(rows,))
    times = np.asarray(data["t"], dtype=np.float64)
    needed = min_rows * float(meta["row_rate"])
    buckets = np.floor(times / interval) * interval
    values, counts = np.unique(buckets, return_counts=True)
    return {float(v) for v, c in zip(values, counts) if c >= needed}


def _known_buckets(db_path: str | Path) -> set[float]:
    """Time grid that is already in the series."""
    path = Path(db_path)
    if not path.exists():
        return set()
    db = sqlite3.connect(path)
    try:
        if not list(db.execute("PRAGMA table_info(noise)")):
            return set()
        return {row[0] for row in db.execute("SELECT t FROM noise")}
    finally:
        db.close()


def scan_archive(target: str | Path, db_path: str | Path,
                 cfg=None, progress=None, t0: float | None = None,
                 t1: float | None = None,
                 refresh: bool = False) -> tuple[int, float]:
    """Obtain the series from the spectrogram archive afterwards.

    Those who already have the archive need not wait for the series: the
    same calculation works over stored rows just as well.  The time grid is
    fixed, so the run adds missing sections and overwrites existing ones
    with the same value - it can be repeated at will.

    ``t0``/``t1`` limit the period; ``refresh`` also recalculates what is
    already in the series.  Otherwise whatever is already fully covered is
    skipped - without that, every daily report would cost a pass through the
    whole archive although only the last hour has changed.

    One reservation remains: the archive stores in steps of 0.5 dB.
    Averaged over seven hundred rows that disappears in the dither, but live
    operation is still the more thorough way - there the full resolution is
    available.
    """
    from ..archive.reader import ArchiveReader, find_archives
    from ..config import NoiseConfig
    from ..record.noiselog import NoiseLog

    cfg = cfg or NoiseConfig()
    paths = find_archives(target)
    known = set() if refresh else _known_buckets(db_path)
    written = 0
    seconds = 0.0
    for path in paths:
        want = _file_buckets(path, cfg.interval, cfg.min_rows)
        if not want:
            continue
        first, last = min(want), max(want) + cfg.interval
        if (t0 is not None and last <= t0) or (t1 is not None and first >= t1):
            continue
        if not refresh and want <= known:
            continue
        reader = ArchiveReader(path)
        if reader.rows == 0:
            continue
        times, power = reader.spectrogram()
        log = NoiseLog(db_path, reader.freqs, reader.row_rate, cfg,
                       gain=reader.meta.get("gain"))
        # Row by row through the same intake as in operation.  The band
        # median could be calculated for the whole file in one go, but two
        # ways to the same number are two opportunities to get different
        # numbers - and the series should not show which source a point
        # comes from.
        for i in range(len(times)):
            log.feed(float(times[i]), power[i])
        log.close()
        written += log.written
        seconds += reader.duration
        if progress is not None:
            progress(path, reader.rows, log.written,
                     log.last.floor_db if log.last else float("nan"))
    return written, seconds



# ------------------------------------------------------------------- Chart

from ..i18n import tr
from .theme import DARK, LIGHT, Theme

ACCENT = DARK.accent
GREY = DARK.muted
PAPER = DARK.surface
INK = DARK.bg


def _gaps(series: NoiseSeries, factor: float = 2.5):
    """Time axis with gaps - as gaps, that is.

    Without this, matplotlib draws a straight line across a night without a
    receiver and suggests a gentle transition where in truth nothing was
    measured.  A NaN is inserted that interrupts the line.
    """
    t = series.t.astype(float)
    if len(t) < 2:
        return t, {name: getattr(series, name).astype(float)
                   for name in ("floor_db", "quiet_db", "loud_db",
                                "impulses", "line_db")}
    holes = np.flatnonzero(np.diff(t) > factor * series.interval) + 1
    t_out = np.insert(t.astype(float), holes, t[holes - 1] + series.interval)
    out = {}
    for name in ("floor_db", "quiet_db", "loud_db", "impulses", "line_db"):
        out[name] = np.insert(getattr(series, name).astype(float), holes,
                              np.nan)
    return t_out, out


def _dates(t: np.ndarray):
    """Unix seconds to matplotlib date numbers (UTC)."""
    import matplotlib.dates as mdates
    return mdates.date2num([datetime.fromtimestamp(float(x), tz=timezone.utc)
                            for x in t])


def figure(series: NoiseSeries, title: str = "", colormap: str = "sdr",
           dark: bool = True, theme: "Theme | None" = None):
    """The chart as a ``Figure``.

    On top the course, below it the impulse rate - both on the same time
    axis, so that a jump in the noise floor can be matched to interference
    at once.  From two days on a grid of days x hours is added; only there
    can a diurnal variation be told from a one-off event.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    from ..ui import colormaps

    if series.empty:
        raise ValueError("the noise floor series is empty")

    days, grid = series.grid()
    wide = len(days) >= 2
    # The colors come from the common palette, not from values of its own:
    # otherwise the noise chart would fall out of line with the others in
    # the report as soon as someone adjusts one of the two. ``theme`` comes
    # from the report and carries its accent color; the standalone call
    # (--noise) only knows light or dark.
    if theme is None:
        theme = DARK if dark else LIGHT
    dark = theme.dark
    paper, ink, grey = theme.surface, theme.bg, theme.muted
    edge_color = theme.line
    raster = "#ffffff14" if dark else "#00000014"

    height = 6.6 if wide else 4.2
    fig = plt.figure(figsize=(10.5, height), dpi=110)
    if wide:
        gs = fig.add_gridspec(3, 2, height_ratios=(3.0, 1.1, 2.6),
                              width_ratios=(3.2, 1.0), hspace=0.42,
                              wspace=0.22)
        ax = fig.add_subplot(gs[0, :])
        imp = fig.add_subplot(gs[1, :], sharex=ax)
        heat = fig.add_subplot(gs[2, 0])
        cycle = fig.add_subplot(gs[2, 1])
        axes = [ax, imp, heat, cycle]
    else:
        gs = fig.add_gridspec(2, 1, height_ratios=(3.0, 1.1), hspace=0.16)
        ax = fig.add_subplot(gs[0])
        imp = fig.add_subplot(gs[1], sharex=ax)
        heat = cycle = None
        axes = [ax, imp]

    fig.patch.set_facecolor(paper)
    for a in axes:
        a.set_facecolor(ink)
        for spine in a.spines.values():
            spine.set_color(edge_color)
        a.tick_params(colors=grey, labelsize=8)
        a.xaxis.label.set_color(grey)
        a.yaxis.label.set_color(grey)
        a.title.set_color(grey)

    # -- Course ------------------------------------------------------------
    t, col = _gaps(series)
    x = _dates(t)
    ax.fill_between(x, col["quiet_db"], col["loud_db"], color=theme.accent,
                    alpha=0.22, linewidth=0,
                    label=tr("quietest to loudest row (10 % .. 90 %)"))
    ax.plot(x, col["floor_db"], color=theme.accent, linewidth=1.1,
            label=tr("Noise floor per minute"))
    ax.set_ylabel("Noise Floor [dBFS]")
    ax.grid(color=raster, linewidth=0.6)
    ax.set_axisbelow(True)

    for stamp, before, after in series.gain_changes():
        ax.axvline(mdates.date2num(stamp), color="#4cc9f0", linewidth=1.0,
                   linestyle="--")
        ax.annotate(tr("Gain {before:.0f} -> {after:.0f} dB", before=before,
                       after=after),
                    xy=(mdates.date2num(stamp), 1.0),
                    xycoords=("data", "axes fraction"),
                    xytext=(3, -10), textcoords="offset points",
                    fontsize=7, color="#4cc9f0")

    # Placed above the axes, not inside: the curve uses the upper edge, and
    # a legend there hides exactly the peaks of interest.
    legend = ax.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0, 1.0, 0.1),
                       mode="expand", borderaxespad=0.0, ncols=2,
                       fontsize=7.5, framealpha=0.0)
    for text in legend.get_texts():
        text.set_color(grey)

    # -- Impulses ----------------------------------------------------------
    imp.fill_between(x, 0.0, col["impulses"], color=grey, alpha=0.6,
                     linewidth=0)
    imp.set_ylabel(tr("Impulses\n"
                      "per minute"), fontsize=8)
    imp.set_ylim(bottom=0)
    imp.grid(color=raster, linewidth=0.6)
    imp.set_axisbelow(True)

    span = float(series.t[-1] - series.t[0])
    locator = mdates.AutoDateLocator(minticks=4, maxticks=9)
    imp.xaxis.set_major_locator(locator)
    imp.xaxis.set_major_formatter(mdates.DateFormatter(
        "%H:%M" if span < 2 * 86400 else tr("%d %b")))
    imp.set_xlabel("UTC")
    ax.tick_params(labelbottom=False)

    # -- Grid of days x hours ----------------------------------------------
    if wide:
        # The lower end of the waterfall table is black - and a black cell
        # "very quiet" cannot be told from the gray cell "not measured".  So
        # leave out the darkest part of the table and fit the scale to the
        # actual range: a day with a span of 1 dB should get the same spread
        # of colors as a week with 8 dB.
        cmap = ListedColormap(colormaps.lut(colormap)[48:] / 255.0)
        cmap = cmap.with_extremes(bad="#4a4a52")
        masked = np.ma.masked_invalid(grid)
        finite = grid[np.isfinite(grid)]
        lo, hi = (np.percentile(finite, [2, 98]) if len(finite) > 4
                  else (np.nanmin(grid), np.nanmax(grid)))
        if hi - lo < 0.5:               # a very quiet period
            lo, hi = lo - 0.25, hi + 0.25
        image = heat.imshow(masked, aspect="auto", cmap=cmap,
                            vmin=lo, vmax=hi, interpolation="nearest",
                            extent=[0, 24, len(days), 0])
        heat.set_xticks(np.arange(0, 25, 3))
        heat.set_xlabel(tr("Hour (UTC)"))
        # Over months every row turns into a label, and they then lie on top
        # of each other.  Keep about 16 at most.
        every = max(1, int(np.ceil(len(days) / 16)))
        heat.set_yticks(np.arange(0, len(days), every) + 0.5)
        heat.set_yticklabels([d.strftime(tr("%d %b")) for d in days[::every]],
                             fontsize=7)
        heat.grid(color="#ffffff20", linewidth=0.4)
        bar = fig.colorbar(image, ax=heat, pad=0.02)
        bar.set_label("Noise Floor [dBFS]", color=grey, fontsize=8)
        bar.ax.tick_params(colors=grey, labelsize=7)
        bar.outline.set_edgecolor(edge_color)
        if masked.mask.any():
            heat.text(0.995, -0.20, tr("gray = not measured"),
                      transform=heat.transAxes, ha="right", va="top",
                      fontsize=7, color="#4a4a52")

        med, spread = series.hourly()
        hours = np.arange(24)
        cycle.fill_between(hours, med - spread / 2, med + spread / 2,
                           color=theme.accent, alpha=0.20, linewidth=0)
        cycle.plot(hours, med, color=theme.accent, linewidth=1.2)
        cycle.set_xlim(0, 23)
        cycle.set_xticks(np.arange(0, 24, 6))
        cycle.set_xlabel(tr("Hour (UTC)"))
        cycle.set_title(tr("Diurnal curve"), fontsize=8.5)
        cycle.grid(color=raster, linewidth=0.6)
        cycle.set_axisbelow(True)

    if title:
        fig.suptitle(title, fontsize=10, color=grey)
    fig.subplots_adjust(left=0.085, right=0.985, top=0.90 if title else 0.95,
                        bottom=0.09)
    return fig


def write(path, series: NoiseSeries, title: str = "", colormap: str = "sdr",
          fmt: str | None = None, dark: bool = True):
    """``path`` may also be an open buffer - then ``fmt="png"``."""
    import matplotlib.pyplot as plt
    fig = figure(series, title, colormap, dark)
    fig.savefig(path, format=fmt, facecolor=fig.get_facecolor())
    plt.close(fig)
    return path

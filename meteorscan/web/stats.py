"""Statistics over a freely chosen period.

The charts all come from the same numbers: meteors per hour and class, plus
the observing time per hour from the spectrogram archive.  Without observing
time, an hour without a receiver would look like an hour without meteors -
so it is carried along everywhere: gray in the timeline and in the
colorgramme, and when the days are laid over each other the rates are
normalized to it.

matplotlib is loaded only when drawing; the web interface thus starts as
quickly as before and needs the memory only if someone opens the statistics.
"""
from __future__ import annotations

import io
import sqlite3
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from ..i18n import tr
from ..report.counts import METEOR_KINDS, HourlyCounts


def read_only_uri(path: str | Path) -> str:
    """SQLite address that opens the database for reading only.

    ``as_uri`` also takes care of drive letters on Windows and of characters
    such as ``?`` or ``#`` in a folder name.
    """
    return Path(path).absolute().as_uri() + "?mode=ro"

#: Longest period the page calculates.  A year of colorgramme is 366 rows -
#: nobody reads more anyway, and the query stays short.
MAX_DAYS = 400

#: Below this share an hour counts as not observed.  Extrapolating an hourly
#: rate from a few minutes produces outliers.
MIN_COVERAGE = 0.2

#: What can be downloaded, with file extension and content type.
CHARTS = ("timeline", "days", "colorgramme", "distributions", "noise", "years",
          "series", "rejected", "shower")

#: Comparison with a shower: longest period, fewest hours of observation
#: and fewest meteors.  With less, background and shower cannot be told
#: apart; beyond a month the background itself changes.
SHOWER_MAX_DAYS = 31
SHOWER_MIN_HOURS = 48.0
SHOWER_MIN_METEORS = 50

#: What the classifier rejects, in the order of display.
REJECTED_KINDS = ("aircraft", "carrier", "noise")

#: Longest period that can be compared over years - beyond that the windows
#: of the individual years overlap each other.
MAX_COMPARE = 366


@dataclass(frozen=True)
class Window:
    """Time window from one full hour to another, in UTC.

    ``h0`` is the hour with which the first day begins, ``h1`` the one
    before which the last day ends: 24 means until midnight.  Finer than
    hours is not possible, because count and observing time are available
    per hour.
    """
    first: date
    last: date
    h0: int = 0
    h1: int = 24

    @property
    def start(self) -> datetime:
        return (datetime.combine(self.first, datetime.min.time(),
                                 timezone.utc) + timedelta(hours=self.h0))

    @property
    def end(self) -> datetime:
        return (datetime.combine(self.last, datetime.min.time(),
                                 timezone.utc) + timedelta(hours=self.h1))

    @property
    def whole_days(self) -> bool:
        return self.h0 == 0 and self.h1 == 24

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    @property
    def hours(self) -> int:
        return self.days * 24 - self.h0 - (24 - self.h1)

    @property
    def utc(self) -> tuple[str, str]:
        """Limits for the text comparison with the column ``utc``."""
        return (f"{self.start:%Y-%m-%dT%H}", f"{self.end:%Y-%m-%dT%H}")

    @property
    def mask(self) -> np.ndarray:
        """Days x 24: which hours lie in the window."""
        out = np.zeros(self.days * 24, dtype=bool)
        out[self.h0:self.h0 + self.hours] = True
        return out.reshape(-1, 24)

    @property
    def query(self) -> str:
        q = f"start={self.first.isoformat()}&end={self.last.isoformat()}"
        return q if self.whole_days else f"{q}&start_hour={self.h0}&end_hour={self.h1}"

    @property
    def stem(self) -> str:
        """Period in the file name."""
        a, b = self.first.isoformat(), self.last.isoformat()
        return (f"{a}_{b}" if self.whole_days
                else f"{a}T{self.h0:02d}_{b}T{self.h1:02d}")

    def label(self, fmt: str = "") -> str:
        fmt = fmt or tr("%Y-%m-%d")
        a, b = self.first.strftime(fmt), self.last.strftime(fmt)
        if self.whole_days:
            return a if a == b else f"{a} – {b}"
        if a == b:
            return f"{a}, {self.h0:02d}:00 – {self.h1:02d}:00"
        return f"{a} {self.h0:02d}:00 – {b} {self.h1:02d}:00"

    def in_year(self, year: int) -> "Window":
        """The same window, shifted so that it ends in ``year``."""
        delta = year - self.last.year
        return Window(shift_year(self.first, self.first.year + delta),
                      shift_year(self.last, year), self.h0, self.h1)


@dataclass
class Range:
    """Counts per day x hour, separated by class, plus observing time."""
    window: Window
    days: list[date]
    #: class -> matrix (days x 24)
    per_kind: dict[str, np.ndarray]
    #: Share of each day and hour that was recorded, 0 to 1
    coverage: np.ndarray

    @property
    def first(self) -> date:
        return self.window.first

    @property
    def last(self) -> date:
        return self.window.last

    @property
    def total(self) -> np.ndarray:
        out = np.zeros((len(self.days), 24), dtype=int)
        for matrix in self.per_kind.values():
            out += matrix
        return out

    @property
    def observed(self) -> np.ndarray:
        return self.coverage >= MIN_COVERAGE

    @property
    def hours_observed(self) -> float:
        return float(self.coverage.sum())

    def counts(self) -> HourlyCounts:
        """For the colorgramme from the daily report."""
        return HourlyCounts(self.days, self.total, METEOR_KINDS,
                            self.coverage)

    def rate(self) -> np.ndarray:
        """Extrapolated to the full hour; NaN where not observed."""
        with np.errstate(divide="ignore", invalid="ignore"):
            out = self.total / self.coverage
        out[~self.observed] = np.nan
        return out

    def csv(self) -> str:
        kinds = list(METEOR_KINDS)
        lines = ["date;hour_utc;" + ";".join(kinds)
                 + ";meteors;observed_fraction;rate_per_hour"]
        rate = self.rate()
        total = self.total
        inside = self.window.mask
        for i, day in enumerate(self.days):
            for hour in range(24):
                if not inside[i, hour]:
                    continue
                r = rate[i, hour]
                lines.append(
                    f"{day.isoformat()};{hour:02d};"
                    + ";".join(str(int(self.per_kind[k][i, hour]))
                               for k in kinds)
                    + f";{int(total[i, hour])};{self.coverage[i, hour]:.3f};"
                    + ("" if np.isnan(r) else f"{r:.2f}"))
        return "\n".join(lines) + "\n"


class Coverage:
    """Observing time per hour from the archive, cached per file.

    Completed hours no longer change; only a file whose size or time stamp
    has changed is read again - in operation, thus only the current hour.
    """

    def __init__(self, archive_dir: Path) -> None:
        self.archive_dir = archive_dir
        self._files: dict[Path, tuple[int, int, dict]] = {}
        self._lock = threading.Lock()

    def table(self, first: date, last: date) -> dict:
        from ..report.coverage import from_archive

        out: dict = {}
        day = first
        while day <= last:
            folder = self.archive_dir / day.isoformat()
            for path in sorted(folder.glob("*.bin")) if folder.is_dir() else ():
                try:
                    st = path.stat()
                except OSError:
                    continue
                key = (st.st_mtime_ns, st.st_size)
                with self._lock:
                    hit = self._files.get(path)
                if hit is None or hit[:2] != key:
                    try:
                        part = from_archive(path)
                    except Exception:        # half-written sidecar file
                        continue
                    with self._lock:
                        self._files[path] = (*key, part)
                else:
                    part = hit[2]
                for k, v in part.items():
                    out[k] = min(1.0, out.get(k, 0.0) + v)
            day += timedelta(days=1)
        return out


def load(db_path: Path, coverage: Coverage, window: Window) -> Range:
    first, last = window.first, window.last
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    index = {d: i for i, d in enumerate(days)}
    per_kind = {k: np.zeros((len(days), 24), dtype=int) for k in METEOR_KINDS}
    db = sqlite3.connect(read_only_uri(db_path), uri=True, timeout=2.0)
    try:
        marks = ",".join("?" * len(METEOR_KINDS))
        rows = db.execute(
            "SELECT substr(utc, 1, 10), CAST(substr(utc, 12, 2) AS INTEGER),"
            f" kind, COUNT(*) FROM events WHERE kind IN ({marks})"
            " AND utc >= ? AND utc < ? GROUP BY 1, 2, 3",
            (*METEOR_KINDS, *window.utc)).fetchall()
    finally:
        db.close()
    for day, hour, kind, n in rows:
        i = index.get(date.fromisoformat(day))
        if i is not None:
            per_kind[kind][i, hour] = n

    table = coverage.table(first, last)
    cov = np.zeros((len(days), 24), dtype=float)
    for i, day in enumerate(days):
        for hour in range(24):
            cov[i, hour] = table.get((day, hour), 0.0)
    cov[~window.mask] = 0.0
    # An event proves reception even if the archive is missing (older runs
    # without an archive, deleted hours).  Then at least treat the hour as
    # observed instead of showing meteors on a gray background.
    total = sum(per_kind.values())
    cov[(total > 0) & (cov < MIN_COVERAGE)] = 1.0
    return Range(window, days, per_kind, cov)


def events(db_path: Path, window: Window) -> dict:
    """Parameters of all meteors in the period, one array per column."""
    marks = ",".join("?" * len(METEOR_KINDS))
    db = sqlite3.connect(read_only_uri(db_path), uri=True, timeout=2.0)
    try:
        rows = db.execute(
            "SELECT utc, kind, peak_snr_db, duration, peak_freq,"
            " doppler_slope, bandwidth_hz, id, path FROM events"
            f" WHERE kind IN ({marks}) AND utc >= ? AND utc < ?"
            " ORDER BY utc",
            (*METEOR_KINDS, *window.utc)).fetchall()
    finally:
        db.close()
    cols = list(zip(*rows)) if rows else [()] * 9
    return {"utc": list(cols[0]), "kind": np.array(cols[1], dtype=object),
            "snr": np.array(cols[2], dtype=float),
            "duration": np.array(cols[3], dtype=float),
            "freq": np.array(cols[4], dtype=float),
            "slope": np.array(cols[5], dtype=float),
            "bandwidth": np.array(cols[6], dtype=float),
            "id": list(cols[7]), "path": list(cols[8])}


def rejected(db_path: Path, window: Window) -> dict | None:
    """Rejected events in the period; ``None`` as long as there is no table.

    The table is created only by a scanner of a newer version - until its
    restart, "no table" is something else than "nothing rejected".
    """
    db = sqlite3.connect(read_only_uri(db_path), uri=True, timeout=2.0)
    try:
        have = db.execute("SELECT name FROM sqlite_master WHERE type='table'"
                          " AND name='rejected'").fetchone()
        if not have:
            return None
        rows = db.execute(
            "SELECT utc, kind, peak_snr_db, duration, peak_freq,"
            " doppler_slope, bandwidth_hz, reason, aircraft FROM rejected"
            " WHERE utc >= ? AND utc < ? ORDER BY utc",
            window.utc).fetchall()
        since = db.execute("SELECT min(utc) FROM rejected").fetchone()[0]
    finally:
        db.close()
    cols = list(zip(*rows)) if rows else [()] * 9
    return {"utc": list(cols[0]), "kind": np.array(cols[1], dtype=object),
            "snr": np.array(cols[2], dtype=float),
            "duration": np.array(cols[3], dtype=float),
            "freq": np.array(cols[4], dtype=float),
            "slope": np.array(cols[5], dtype=float),
            "bandwidth": np.array(cols[6], dtype=float),
            "reason": np.array(cols[7], dtype=object),
            "aircraft": list(cols[8]), "since": since}


def rejected_csv(rj: dict) -> str:
    lines = ["utc;kind;reason;snr_db;duration_s;peak_freq_hz;"
             "doppler_drift_hz_s;bandwidth_hz;aircraft"]
    for i in range(len(rj["utc"])):
        lines.append(f"{rj['utc'][i]};{rj['kind'][i]};{rj['reason'][i]};"
                     f"{rj['snr'][i]:.2f};{rj['duration'][i]:.3f};"
                     f"{rj['freq'][i]:.2f};{rj['slope'][i]:.2f};"
                     f"{rj['bandwidth'][i]:.2f};{rj['aircraft'][i]}")
    return "\n".join(lines) + "\n"


def _hour_grid(utc: list, first: date, last: date) -> np.ndarray:
    """Index of the hour in the period for each time stamp (ISO text)."""
    start = datetime.combine(first, datetime.min.time(), timezone.utc)
    out = np.empty(len(utc), dtype=int)
    for i, u in enumerate(utc):
        t = datetime.fromisoformat(u)
        out[i] = int((t - start).total_seconds() // 3600)
    return out


def events_csv(ev: dict) -> str:
    lines = ["utc;id;kind;snr_db;duration_s;peak_freq_hz;"
             "doppler_drift_hz_s;bandwidth_hz;folder"]
    for i in range(len(ev["utc"])):
        lines.append(f"{ev['utc'][i]};{ev['id'][i]};{ev['kind'][i]};"
                     f"{ev['snr'][i]:.2f};{ev['duration'][i]:.3f};"
                     f"{ev['freq'][i]:.2f};{ev['slope'][i]:.2f};"
                     f"{ev['bandwidth'][i]:.2f};{ev['path'][i]}")
    return "\n".join(lines) + "\n"


def noise_series(db_path: Path, window: Window):
    """Noise floor series for the period only.

    Not via ``report.noise.load``: that reads the whole table, which grows
    by 1440 rows a day.
    """
    from ..report.noise import COLUMNS, NoiseSeries

    db = sqlite3.connect(read_only_uri(db_path), uri=True, timeout=2.0)
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(noise)")}
        if not have:
            return None
        select = ", ".join(c if c in have else f"NULL AS {c}" for c in COLUMNS)
        rows = db.execute(f"SELECT {select} FROM noise WHERE t >= ? AND t < ?"
                          " ORDER BY t",
                          (window.start.timestamp(),
                           window.end.timestamp())).fetchall()
    finally:
        db.close()
    if not rows:
        return None
    arrays = [np.asarray([np.nan if v is None else v for v in col],
                         dtype=float) for col in zip(*rows)]
    return NoiseSeries(*arrays)


# -- Charts
# ------------------------------------------------------------------

_draw = threading.Lock()


#: Fill color of the underdense in the statistics charts.  The class color
#: of the report is almost white (light: almost black) - right for text and
#: small circles, but as a large bar area it is glaring and overwhelms the
#: overdense above it.  Both tones keep 4.5:1 on their background.
UNDERDENSE_FILL = {True: "#6f8fbd", False: "#4a6da0"}


def kind_color(theme, kind: str) -> str:
    """Color of a class in the statistics charts."""
    if kind == "underdense":
        return UNDERDENSE_FILL[theme.dark]
    return theme.kinds.get(kind, theme.text)


def _figure(width: float, height: float, theme):
    """Figure without pyplot - the server draws from several threads."""
    from matplotlib.figure import Figure

    fig = Figure(figsize=(width, height), dpi=110)
    fig.patch.set_facecolor(theme.surface)
    return fig


def _style(ax, theme) -> None:
    ax.set_facecolor(theme.bg)
    for spine in ax.spines.values():
        spine.set_color(theme.line)
    ax.tick_params(colors=theme.muted, labelsize=8)
    ax.xaxis.label.set_color(theme.muted)
    ax.yaxis.label.set_color(theme.muted)
    ax.title.set_color(theme.muted)
    ax.grid(axis="y", color="#ffffff14" if theme.dark else "#00000014",
            linewidth=0.6)
    ax.set_axisbelow(True)


def _legend(ax, theme, **kw) -> None:
    legend = ax.legend(fontsize=8, framealpha=0.0, **kw)
    for text in legend.get_texts():
        text.set_color(theme.muted)


def _save(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    return buf.getvalue()


def _span(r: Range) -> str:
    return r.window.label()


def _shade_gaps(ax, r: Range, theme) -> None:
    """Hours without observation as gray areas.

    Contiguous pieces as one band, otherwise a week of downtime falls apart
    into 168 stripes.  What is still in the future does not count.
    """
    start = datetime.combine(r.first, datetime.min.time(), timezone.utc)
    now = datetime.now(timezone.utc)
    gap = ~r.observed.reshape(-1) & r.window.mask.reshape(-1)
    gap &= np.array([start + timedelta(hours=h) < now
                     for h in range(len(gap))])
    edges = np.flatnonzero(np.diff(np.concatenate([[0], gap, [0]])))
    for n, (i, j) in enumerate(zip(edges[::2], edges[1::2])):
        ax.axvspan(start + timedelta(hours=int(i)),
                   start + timedelta(hours=int(j)),
                   color="#ffffff10" if theme.dark else "#0000000d",
                   linewidth=0, label=tr("not observed") if not n else None)


def chart_timeline(r: Range, theme) -> bytes:
    """Linear course: each hour a bar, stacked by class."""
    from ..report.daily import kind_label

    fig = _figure(10.0, 4.0, theme)
    ax = fig.add_subplot()
    _style(ax, theme)
    start = datetime.combine(r.first, datetime.min.time(), timezone.utc)
    hours = [start + timedelta(hours=h) for h in range(len(r.days) * 24)]
    x = hours
    width = 1.0 / 24.0
    # A fine gap separates the hours - over many days it would be wider than
    # the bar and eat it up.
    edge = 0.5 if len(r.days) <= 7 else 0.0
    bottom = np.zeros(len(hours))
    for kind in METEOR_KINDS:
        values = r.per_kind[kind].reshape(-1).astype(float)
        if not values.any():
            continue
        ax.bar(x, values, bottom=bottom, width=width, align="edge",
               linewidth=edge, edgecolor=theme.bg,
               facecolor=kind_color(theme, kind),
               label=kind_label(kind))
        bottom += values

    _shade_gaps(ax, r, theme)
    ax.set_ylim(0, max(1.0, float(bottom.max()) * 1.12))
    ax.set_ylabel(tr("Meteors per hour"))
    _time_axis(ax, r)
    ax.set_xlabel("UTC")
    ax.set_title(tr("Meteors per hour, {r} – {bottom} meteors in "
                    "{hours_observed:.1f} h of observation", r=_span(r),
                    bottom=int(bottom.sum()), hours_observed=r.hours_observed),
                 fontsize=10)
    if ax.get_legend_handles_labels()[0]:
        _legend(ax, theme, loc="upper left", ncols=4)
    fig.subplots_adjust(left=0.07, right=0.97,
                        top=0.9, bottom=0.17)
    return _save(fig)


def chart_overlay(r: Range, theme, colormap: str = "viridis") -> bytes:
    """Days over each other: one line per day over the time of day.

    Normalized to the observing time - otherwise an hour observed only in
    part would appear as a dip.  The thick line is the mean over all days,
    from the sum of the meteors divided by the sum of the observing time,
    not from the mean of the rates: that way every measured minute counts
    the same.
    """
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import ListedColormap, Normalize
    from ..ui import colormaps

    fig = _figure(10.0, 4.2, theme)
    ax = fig.add_subplot()
    _style(ax, theme)
    rate = r.rate()
    seen = [i for i in range(len(r.days)) if r.observed[i].any()]
    # Leave out the lower fifth of the color table: it is almost black and
    # would disappear as a line on the dark background.
    lut = colormaps.lut(colormap) / 255.0
    cmap = ListedColormap(lut[50:] if theme.dark else lut[:-30])
    # Colored in the order of the observed days, not by the calendar: if
    # August and December are in one period, all August days would otherwise
    # have almost the same color.
    norm = Normalize(0, max(1, len(seen) - 1))
    x = np.arange(24) + 0.5
    few = len(seen) <= 10
    for k, i in enumerate(seen):
        ax.plot(x, rate[i], color=cmap(norm(k)), linewidth=1.1, alpha=0.85,
                marker="o", markersize=2.5,
                label=r.days[i].strftime(tr("%d %b")) if few else None)

    with np.errstate(divide="ignore", invalid="ignore"):
        cov = np.where(r.observed, r.coverage, 0.0).sum(axis=0)
        cnt = np.where(r.observed, r.total, 0).sum(axis=0)
        mean = np.where(cov > 0, cnt / cov, np.nan)
    # If no hour is shared by two days (a single night), the mean would be
    # the same line once more and only cover the days.
    averaged = bool((r.observed.sum(axis=0) > 1).any())
    if averaged:
        ax.plot(x, mean, color=theme.accent, linewidth=2.8,
                label=tr("Mean (normalized to observing time)"), zorder=5)

    ax.set_xlim(0, 24)
    ax.set_xticks(np.arange(0, 25, 2))
    top = np.nanmax(rate) if np.isfinite(rate).any() else 1.0
    ax.set_ylim(0, max(1.0, float(top)) * 1.12)
    ax.set_xlabel(tr("Hour (UTC)"))
    ax.set_ylabel(tr("Meteors per hour (scaled)"))
    ax.set_title(tr("Diurnal curve, {seen} days overlaid, {r}", seen=len(seen),
                    r=_span(r)),
                 fontsize=10)
    if few:
        if ax.get_legend_handles_labels()[0]:
            _legend(ax, theme, loc="upper left", ncols=6)
    else:
        if averaged:
            _legend(ax, theme, loc="upper left")
        bar = fig.colorbar(ScalarMappable(norm=norm, cmap=cmap), ax=ax,
                           pad=0.015, fraction=0.04)
        ticks = np.unique(np.linspace(0, len(seen) - 1,
                                      min(6, len(seen))).round())
        bar.set_ticks(ticks)
        bar.set_ticklabels([r.days[seen[int(t)]].strftime(tr("%d %b %y"))
                            for t in ticks])
        bar.ax.tick_params(colors=theme.muted, labelsize=8)
        bar.outline.set_edgecolor(theme.line)
    fig.subplots_adjust(left=0.07, right=0.97 if few else 0.99,
                        top=0.9, bottom=0.13)
    return _save(fig)


def chart_colorgram(r: Range, theme, colormap: str = "viridis") -> bytes:
    from ..report.colorgram import write

    buf = io.BytesIO()
    write(buf, r.counts(), colormap=colormap, fmt="png", dark=theme.dark,
          accent=theme.accent,
          row_height=0.28 if len(r.days) <= 31 else 0.16,
          title=tr("Colorgramme {r} – {total} meteors", r=_span(r),
                   total=int(r.total.sum())))
    return buf.getvalue()


def shower_fit(r: Range, tx, rx):
    """``(Fit, reason)`` - one of the two is ``None``."""
    from ..report import showers

    if tx is None or rx is None:
        return None, tr("The comparison needs the position of the station "
                        "([station] lat and lon).")
    if r.window.days > SHOWER_MAX_DAYS:
        return None, tr("The comparison with a shower needs a period of at "
                        "most {days} days.", days=SHOWER_MAX_DAYS)
    start = datetime.combine(r.first, datetime.min.time(), timezone.utc)
    t = showers.hours(start, len(r.days) * 24)
    used = r.observed.reshape(-1)
    shower = showers.strongest(t[used])
    if shower is None:
        return None, tr("None of the showers in the list was near its "
                        "maximum while the station was observing.")
    if (r.hours_observed < SHOWER_MIN_HOURS
            or r.total.sum() < SHOWER_MIN_METEORS):
        return None, tr("The {name} were active, but telling them from the "
                        "background takes at least {hours:.0f} h of "
                        "observation and {meteors} meteors. A longer period "
                        "with quiet days before or after helps most.",
                        name=shower.name, hours=SHOWER_MIN_HOURS,
                        meteors=SHOWER_MIN_METEORS)
    fit = showers.fit(shower, t, r.total.reshape(-1), r.coverage.reshape(-1),
                      used, tx, rx)
    if fit is None:
        return None, tr("The radiant of the {name} yields no echoes at this "
                        "station.", name=shower.name)
    return fit, None


def chart_shower(r: Range, fit, theme) -> bytes:
    """Counted rate against background plus shower.

    Top over the whole period, bottom folded over the time of day.  Folded
    are only days on which the shower reaches a quarter of its maximum -
    quiet days would dilute exactly the curve that is to be seen.
    """
    from ..report import showers

    fig = _figure(10.0, 6.6, theme)
    top, low = fig.subplots(2, 1, gridspec_kw={"height_ratios": [1.15, 1]})
    for ax in (top, low):
        _style(ax, theme)
    bars = UNDERDENSE_FILL[theme.dark]
    start = datetime.combine(r.first, datetime.min.time(), timezone.utc)
    n = len(r.days) * 24
    edges = [start + timedelta(hours=h) for h in range(n)]
    middle = [e + timedelta(minutes=30) for e in edges]
    inside = r.window.mask.reshape(-1)
    rate = r.rate().reshape(-1)
    model = np.where(inside, fit.background + fit.stream, np.nan)
    ground = np.where(inside, fit.background, np.nan)

    top.bar(edges, np.nan_to_num(rate), width=1.0 / 24.0, align="edge",
            color=bars, linewidth=0, zorder=2, label=tr("Counted"))
    _shade_gaps(top, r, theme)
    top.fill_between(middle, ground, model, color=theme.accent, alpha=0.3,
                     linewidth=0, zorder=1)
    top.plot(middle, model, color=theme.accent, linewidth=1.8, zorder=4,
             label=tr("Model: background + {name}", name=fit.shower.name))
    top.plot(middle, ground, color=theme.text, linewidth=1.2, zorder=4,
             linestyle="--", label=tr("Background alone"))
    high = max(1.0, float(np.nanmax(rate)), float(np.nanmax(model)))
    top.set_ylim(0, high * 1.22)
    top.set_ylabel(tr("Meteors per hour (scaled)"))
    _time_axis(top, r)
    top.set_title(tr("{name}: {share:.0f} ± {error:.0f} of {total} meteors, "
                     "{span}", name=fit.shower.name, share=fit.share,
                     error=fit.share_error, total=fit.total, span=_span(r)),
                  fontsize=10)
    _legend(top, theme, loc="upper left", ncols=4)

    t = showers.hours(start, n)
    activity = fit.shower.activity(showers.solar_longitude(t))
    daily = activity.reshape(-1, 24).max(axis=1) >= 0.25
    use = r.observed & daily[:, None]
    cov = np.where(use, r.coverage, 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        seen = np.where(use, r.total, 0).sum(axis=0)
        hours = cov.sum(axis=0)
        mean = np.where(hours > 0, seen / hours, np.nan)
        error = np.where(hours > 0, np.sqrt(np.maximum(seen, 1)) / hours,
                         np.nan)
        total = np.where(hours > 0, ((fit.background + fit.stream)
                         .reshape(-1, 24) * cov).sum(axis=0) / hours, np.nan)
        quiet = np.where(hours > 0, (fit.background.reshape(-1, 24)
                         * cov).sum(axis=0) / hours, np.nan)
    x = np.arange(24) + 0.5
    low.bar(x, np.nan_to_num(mean), width=0.92, color=bars,
            linewidth=0, zorder=2)
    low.errorbar(x, mean, yerr=error, fmt="none", ecolor=theme.text,
                 elinewidth=1.0, capsize=2.5, zorder=3)
    low.fill_between(x, quiet, total, color=theme.accent, alpha=0.3,
                     linewidth=0, zorder=1)
    low.plot(x, total, color=theme.accent, linewidth=1.8, zorder=4)
    low.plot(x, quiet, color=theme.text, linewidth=1.2, linestyle="--",
             zorder=4)
    low.set_xlim(0, 24)
    low.set_xticks(np.arange(0, 25, 2))
    peak = np.nanmax(np.concatenate([mean + error, total, [1.0]]))
    low.set_ylim(0, float(peak) * 1.08)
    low.set_xlabel(tr("Hour (UTC)"))
    low.set_ylabel(tr("Meteors per hour (scaled)"))
    low.set_title(tr("Time of day, mean of the {days} days with the shower "
                     "active", days=int((use.any(axis=1)).sum())), fontsize=10)
    fig.subplots_adjust(left=0.07, right=0.97, top=0.94, bottom=0.08,
                        hspace=0.42)
    return _save(fig)


#: From here on, durations are collected in a single bar of the histogram.
DURATION_LIMIT = 2.5


def chart_distributions(ev: dict, theme, span: str) -> bytes:
    """What the period consists of: SNR, duration, Doppler, duration against
    SNR.

    The histograms are stacked by class - a shower with many bright, long
    echoes then shifts not only the sum but visibly the share of the
    overdense.
    """
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    from ..report.daily import kind_label

    fig = _figure(10.0, 7.2, theme)
    axes = fig.subplots(2, 2)
    (a_snr, a_dur), (a_freq, a_pop) = axes
    for ax in axes.flat:
        _style(ax, theme)
    kinds = [k for k in METEOR_KINDS if (ev["kind"] == k).any()]
    colors = [kind_color(theme, k) for k in kinds]
    labels = [kind_label(k) for k in kinds]
    sel = [ev["kind"] == k for k in kinds]

    def hist(ax, values, bins, xlabel, med=None):
        data = [values[m] for m in sel]
        if any(len(d) for d in data):
            ax.hist(data, bins=bins, stacked=True, color=colors,
                    label=labels, linewidth=0.5, edgecolor=theme.bg)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(tr("Meteors"))
        if len(values):
            med = float(np.median(values)) if med is None else med
            ax.axvline(med, color=theme.accent, linewidth=1.2,
                       linestyle="--")
            ax.annotate(f"Median {med:.3g}", xy=(med, 1.0),
                        xycoords=("data", "axes fraction"),
                        xytext=(4, -12), textcoords="offset points",
                        fontsize=8, color=theme.accent)

    snr = ev["snr"]
    hi = max(20.0, float(np.ceil(snr.max()))) if len(snr) else 30.0
    lo = min(10.0, float(np.floor(snr.min()))) if len(snr) else 10.0
    hist(a_snr, snr, np.arange(lo, hi + 1.0, 1.0), "SNR (dB)")

    # The duration comes in whole spectrogram rows (about 0.085 s), hence
    # one bar per row, all equally wide on a linear axis.  On a logarithmic
    # one the short classes would inevitably be wider than the long ones and
    # look like more than they are.  The long, thin tail is collected in the
    # last bar.
    dur = np.maximum(ev["duration"], 0.02)
    d = np.diff(np.unique(np.round(dur, 4)))
    d = d[d > 1e-3]
    step = float(d.min()) if len(d) else 0.0
    if not 0.05 <= step <= 0.2:
        step = 0.1
    rows = int(round(DURATION_LIMIT / step))
    edges = (np.arange(rows + 1) + 0.5) * step
    over = edges[-1] + 2.5 * step          # middle of the collecting bar
    bars = np.where(dur < edges[-1], np.maximum(dur, step), over)
    edges = np.concatenate([edges, [over - step / 2, over + step / 2]])
    med = float(np.median(dur)) if len(dur) else None
    hist(a_dur, bars, edges, tr("Duration (s)"), med)
    ticks = np.arange(0.0, DURATION_LIMIT, 0.5)
    a_dur.set_xticks([*ticks, over])
    a_dur.set_xticklabels([*(f"{t:g}" for t in ticks),
                           tr("over {DURATION_LIMIT:g}",
                              DURATION_LIMIT=DURATION_LIMIT)])
    a_dur.set_xlim(0, over + 2 * step)

    a_pop.set_xscale("log")      # before the ticks, otherwise it resets them
    a_pop.xaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0, 2.0, 5.0)))
    a_pop.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    a_pop.xaxis.set_minor_formatter(NullFormatter())

    freq = ev["freq"]
    edge = max(100.0, float(np.ceil(np.abs(freq).max() / 50.0)) * 50.0) \
        if len(freq) else 500.0
    hist(a_freq, freq, np.linspace(-edge, edge, 41), tr("Peak frequency (Hz, Doppler)"))

    for k, m, c, l in zip(kinds, sel, colors, labels):
        a_pop.scatter(dur[m], snr[m], s=14, facecolors="none",
                      linewidths=0.9, edgecolors=c, label=l, alpha=0.8)
    a_pop.set_xlabel(tr("Duration (s)"))
    a_pop.set_ylabel("SNR (dB)")
    a_pop.margins(x=0.08, y=0.1)
    a_pop.grid(color="#ffffff14" if theme.dark else "#00000014",
               linewidth=0.6)
    if kinds:
        _legend(a_snr, theme, loc="upper right")
    fig.suptitle(tr("Distributions, {span} – {snr} meteors", span=span,
                    snr=len(snr)), fontsize=10,
                 color=theme.muted)
    fig.subplots_adjust(left=0.07, right=0.985, top=0.93, bottom=0.08,
                        hspace=0.32, wspace=0.18)
    return _save(fig)


def chart_noise(series, theme, colormap: str, span: str) -> bytes:
    """The noise chart from the daily report, for the period."""
    import matplotlib.pyplot as plt
    from ..report.noise import figure

    fig = figure(series, title=tr("Noise Floor, {span} – {hours:.1f} h "
                                  "measured", span=span, hours=series.hours),
                 colormap=colormap, theme=theme)
    try:
        return _save(fig)
    finally:
        plt.close(fig)


def shift_year(day: date, year: int) -> date:
    """The same calendar day in another year; 29 Feb becomes 28 Feb."""
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)


def chart_years(windows: list, theme, colormap: str, span: str) -> bytes:
    """The same calendar window from several years over each other.

    ``windows`` is a list ``(year, Range)``.  Up to three days the chart
    shows hourly rates, beyond that daily rates - a shower profile over two
    weeks is just noise in hours.  The calculation is always meteors divided
    by observing time, otherwise a year with longer reception beats every
    other one.
    """
    from matplotlib.colors import ListedColormap
    from ..ui import colormaps

    fig = _figure(10.0, 4.0, theme)
    ax = fig.add_subplot()
    _style(ax, theme)
    hourly = len(windows[0][1].days) <= 3
    lut = colormaps.lut(colormap) / 255.0
    cmap = ListedColormap(lut[50:] if theme.dark else lut[:-30])
    years = len(windows)
    labels = []
    for k, (year, r) in enumerate(windows):
        # The latest year in the accent, the older ones from the color
        # table, but not from its dark end - that would disappear in the
        # background.
        color = (theme.accent if k == years - 1
                 else cmap(0.35 + 0.65 * k / max(1, years - 2)))
        if hourly:
            y = r.rate().reshape(-1)
            x = np.arange(len(y)) + 0.5
        else:
            hours = np.where(r.observed, r.coverage, 0.0).sum(axis=1)
            count = np.where(r.observed, r.total, 0).sum(axis=1)
            with np.errstate(divide="ignore", invalid="ignore"):
                # Below one hour of observing time a daily rate is a guess.
                y = np.where(hours >= 1.0, count / hours, np.nan)
            x = np.arange(len(y)) + 0.5
        seen = np.isfinite(y)
        total = int(r.total.sum())
        ax.plot(x, y, color=color, linewidth=2.4 if k == years - 1 else 1.4,
                marker="o", markersize=3,
                label=tr("{year} ({total} meteors, {hours_observed:.0f} h)",
                         year=year, total=total,
                         hours_observed=r.hours_observed))
        labels = r.days
    first = windows[-1][1]
    if hourly:
        n = len(first.days) * 24
        step = 3 if len(first.days) == 1 else 6
        ticks = np.arange(0, n + 1, step)
        ax.set_xticks(ticks)
        ax.set_xticklabels([f"{t % 24:02d}" if t % 24 else
                            (first.days[t // 24].strftime(tr("%d %b"))
                             if t // 24 < len(first.days) else "24")
                            for t in ticks])
        ax.set_xlabel(tr("Hour (UTC)"))
        ax.set_ylabel(tr("Meteors per hour (scaled)"))
        ax.set_xlim(first.window.h0, first.window.h0 + first.window.hours)
    else:
        n = len(labels)
        every = max(1, int(np.ceil(n / 14)))
        ax.set_xticks(np.arange(0, n, every) + 0.5)
        ax.set_xticklabels([d.strftime(tr("%d %b")) for d in labels[::every]])
        ax.set_xlabel(tr("Day"))
        ax.set_ylabel(tr("Meteors per hour of observation"))
        ax.set_xlim(0, n)
    ax.set_ylim(bottom=0)
    ax.set_title(tr("Year comparison {span}", span=span), fontsize=10)
    _legend(ax, theme, loc="upper left")
    fig.subplots_adjust(left=0.07, right=0.985, top=0.9, bottom=0.14)
    return _save(fig)


def _time_axis(ax, r: Range) -> None:
    """Time axis over the window.

    What is still in the future is not "not observed" but not there yet -
    the axis therefore ends at now.
    """
    from matplotlib.dates import (AutoDateLocator, DateFormatter, DayLocator,
                                  HourLocator)
    from matplotlib.ticker import NullFormatter

    start, end = r.window.start, r.window.end
    now = datetime.now(timezone.utc)
    ax.set_xlim(start, min(end, max(now, start + timedelta(hours=1))))
    if 3 < len(r.days) <= 16:
        # Midnight carries the date, 12:00 only a shorter tick. Beyond 16
        # days not every date fits any more, and a tick at noon without the
        # day next to it would itself look like a change of day.
        ax.xaxis.set_major_locator(DayLocator())
        ax.xaxis.set_major_formatter(DateFormatter(tr("%d %b")))
        ax.xaxis.set_minor_locator(HourLocator(byhour=12))
        ax.xaxis.set_minor_formatter(NullFormatter())
        ink = ax.xaxis.label.get_color()
        ax.tick_params(axis="x", which="major", length=9, width=1.6,
                       color=ink)
        ax.tick_params(axis="x", which="minor", length=6, width=1.3,
                       color=ink)
        return
    ax.xaxis.set_major_locator(AutoDateLocator(minticks=4, maxticks=12))
    ax.xaxis.set_major_formatter(DateFormatter(
        tr("%d %b\n%H:%M") if len(r.days) <= 3 else tr("%d %b")))


def _bin_hours(days: float) -> int:
    """Width of the time sections in the time series."""
    for limit, hours in ((2, 1), (7, 3), (21, 6), (45, 12)):
        if days <= limit:
            return hours
    return 24 if days <= 120 else 24 * 7


#: Below this, median and quartiles of a section say nothing.
MIN_PER_BIN = 5


def _quartiles(values: np.ndarray, idx: np.ndarray, n: int) -> np.ndarray:
    """25, 50 and 75 percent value per section, NaN where too few."""
    out = np.full((3, n), np.nan)
    for i in np.unique(idx):
        v = values[idx == i]
        if len(v) >= MIN_PER_BIN:
            out[:, i] = np.percentile(v, (25, 50, 75))
    return out


def chart_series(ev: dict, r: Range, theme) -> bytes:
    """SNR and duration over time: course in front, single meteors behind.

    Hundreds of equally strong dots show no course.  That is why for each
    time section the median lies on top as a line, with the middle half as a
    band; the underdense stand pale behind it, the rare bright classes stay
    distinct.  The duration is logarithmic - otherwise the few overdense
    press everything else to the zero line.
    """
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    from ..report.daily import kind_label

    fig = _figure(10.0, 6.4, theme)
    a_snr, a_dur = fig.subplots(2, 1, sharex=True)
    for ax in (a_snr, a_dur):
        _style(ax, theme)
        _shade_gaps(ax, r, theme)
    t = [datetime.fromisoformat(u) for u in ev["utc"]]
    dur = np.maximum(ev["duration"], 0.02)
    for kind in METEOR_KINDS:
        m = ev["kind"] == kind
        if not m.any():
            continue
        tk = [t[i] for i in np.flatnonzero(m)]
        faint = kind == "underdense"
        style = dict(s=9 if faint else 16, color=kind_color(theme, kind),
                     alpha=0.45 if faint else 0.9, linewidths=0,
                     zorder=2 if faint else 3)
        a_snr.scatter(tk, ev["snr"][m], label=kind_label(kind),
                      **style)
        a_dur.scatter(tk, dur[m], **style)

    start = r.window.start
    width = _bin_hours(r.window.hours / 24)
    n = -(-r.window.hours // width)
    edges = [start + timedelta(hours=width * i) for i in range(n + 1)]
    idx = np.array([int((x - start).total_seconds() // (3600 * width))
                    for x in t], dtype=int).clip(0, n - 1)
    for ax, values in ((a_snr, ev["snr"]), (a_dur, dur)):
        lo, mid, hi = _quartiles(values, idx, n)
        ax.stairs(hi, edges, baseline=lo, fill=True, color=theme.accent,
                  alpha=0.28, linewidth=0, zorder=4,
                  label=tr("middle half"))
        ax.hlines(mid, edges[:-1], edges[1:], color=theme.accent,
                  linewidth=2.0, zorder=5, label="Median")

    a_snr.set_ylabel("SNR (dB)")
    a_dur.set_ylabel(tr("Duration (s)"))
    a_dur.set_yscale("log")
    a_dur.yaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0, 2.0, 5.0)))
    a_dur.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    a_dur.yaxis.set_minor_formatter(NullFormatter())
    a_dur.tick_params(axis="y", which="minor", length=0)
    a_dur.set_xlabel("UTC")
    _time_axis(a_dur, r)
    step = {24: tr("day"), 168: tr("week"), 1: tr("hour")}.get(width, tr("{width} hours",
                    width=width))
    a_snr.set_title(tr("SNR and duration, {r} – {t} meteors, median per "
                       "{step}", r=_span(r), t=len(t), step=step), fontsize=10, pad=24)
    if len(t):      # above the axes: inside, it would lie on the dots
        _legend(a_snr, theme, loc="lower center", ncols=6,
                bbox_to_anchor=(0.5, 0.99), borderaxespad=0.0)
    # At the far right a tick sits below the edge of the axis.
    fig.subplots_adjust(left=0.07, right=0.97,
                        top=0.89, bottom=0.1,
                        hspace=0.08)
    return _save(fig)


def chart_rejected(rj: dict, ev: dict, r: Range, theme) -> bytes:
    """What was rejected: course, time of day, duration against SNR.

    At the bottom right the meteors lie pale in the background - this shows
    how far away the rejected classes are from them and where the classifier
    decides narrowly.
    """
    from ..report.daily import kind_label

    fig = _figure(10.0, 6.8, theme)
    grid = fig.add_gridspec(2, 2, height_ratios=(1.0, 1.15), hspace=0.42,
                            wspace=0.2)
    a_t = fig.add_subplot(grid[0, :])
    a_h = fig.add_subplot(grid[1, 0])
    a_p = fig.add_subplot(grid[1, 1])
    for ax in (a_t, a_h, a_p):
        _style(ax, theme)
    n_hours = len(r.days) * 24
    idx = _hour_grid(rj["utc"], r.first, r.last)
    start = datetime.combine(r.first, datetime.min.time(), timezone.utc)
    hours = [start + timedelta(hours=h) for h in range(n_hours)]
    kinds = [k for k in REJECTED_KINDS if (rj["kind"] == k).any()]
    kinds += sorted({k for k in rj["kind"] if k not in REJECTED_KINDS})
    bottom = np.zeros(n_hours)
    bottom_h = np.zeros(24)
    for kind in kinds:
        m = rj["kind"] == kind
        color = theme.kinds.get(kind, theme.muted)
        label = kind_label(kind)
        per = np.bincount(idx[m].clip(0, n_hours - 1), minlength=n_hours)
        a_t.bar(hours, per, bottom=bottom, width=1.0 / 24.0, align="edge",
                linewidth=0, color=color, label=label)
        bottom += per
        hod = np.bincount(idx[m] % 24, minlength=24)
        a_h.bar(np.arange(24) + 0.5, hod, bottom=bottom_h, width=0.85,
                linewidth=0, color=color)
        bottom_h += hod
    a_t.set_ylabel(tr("per hour"))
    a_t.set_ylim(0, max(1.0, float(bottom.max()) * 1.12))
    _time_axis(a_t, r)
    a_t.set_title(tr("Rejected, {r} – {utc} events", r=_span(r),
                     utc=len(rj['utc'])),
                  fontsize=10)
    if kinds:
        _legend(a_t, theme, loc="upper left", ncols=3)
    a_h.set_xlim(0, 24)
    a_h.set_xticks(np.arange(0, 25, 3))
    a_h.set_xlabel(tr("Hour (UTC)"))
    a_h.set_ylabel(tr("Total per hour of day"))

    if len(ev["snr"]):
        a_p.scatter(np.maximum(ev["duration"], 0.02), ev["snr"], s=8,
                    color=theme.muted, alpha=0.25, linewidths=0,
                    label=tr("Meteors"))
    for kind in kinds:
        m = rj["kind"] == kind
        a_p.scatter(np.maximum(rj["duration"][m], 0.02), rj["snr"][m], s=16,
                    facecolors="none", linewidths=1.0,
                    edgecolors=theme.kinds.get(kind, theme.muted))
    a_p.set_xscale("log")
    a_p.set_xlabel(tr("Duration (s)"))
    a_p.set_ylabel("SNR (dB)")
    a_p.grid(color="#ffffff14" if theme.dark else "#00000014", linewidth=0.6)
    if len(ev["snr"]):
        _legend(a_p, theme, loc="upper left")
    fig.subplots_adjust(left=0.07, right=0.985, top=0.93, bottom=0.09)
    return _save(fig)


class Charts:
    """Charts with a small cache.

    The key contains the state of database and archive: an image of the
    current hour is redrawn as soon as something is added, an image of
    August never again.
    """

    def __init__(self, db_path: Path, archive_dir: Path, theme,
                 colormap: str = "viridis", size: int = 24,
                 tx: tuple[float, float] | None = None,
                 rx: tuple[float, float] | None = None) -> None:
        #: Latitude and longitude of beacon and station, for the showers.
        self.tx, self.rx = tx, rx
        self.db_path = db_path
        self.archive_dir = archive_dir
        self.theme = theme
        self.colormap = colormap
        self.coverage = Coverage(archive_dir)
        self.size = size
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def _state(self, first: date, last: date) -> tuple:
        """What has to change for an image to be redrawn.

        Only periods up to yesterday or today depend on the state of the
        database; an image of August stays in memory even if a hundred
        meteors are added tonight.
        """
        today = datetime.now(timezone.utc).date()
        if last < today - timedelta(days=1):
            return (0, 0)
        try:
            db = self.db_path.stat().st_mtime_ns
        except OSError:
            db = 0
        newest = 0
        if True:
            for folder in (self.archive_dir / d.isoformat()
                           for d in (today - timedelta(days=1), today)):
                if folder.is_dir():
                    for path in folder.glob("*.bin"):
                        newest = max(newest, path.stat().st_mtime_ns // 10**9
                                     // 300)   # redraw every 5 min at most
        return (db, newest)

    def noise_minutes(self, window: Window) -> int:
        db = sqlite3.connect(read_only_uri(self.db_path), uri=True,
                             timeout=2.0)
        try:
            return int(db.execute(
                "SELECT COUNT(*) FROM noise WHERE t >= ? AND t < ?",
                (window.start.timestamp(),
                 window.end.timestamp())).fetchone()[0])
        except sqlite3.OperationalError:     # table does not exist yet
            return 0
        finally:
            db.close()

    def years(self) -> list[int]:
        """Years in which there are meteors at all."""
        marks = ",".join("?" * len(METEOR_KINDS))
        db = sqlite3.connect(read_only_uri(self.db_path), uri=True,
                             timeout=2.0)
        try:
            return [int(r[0]) for r in db.execute(
                "SELECT DISTINCT substr(utc, 1, 4) FROM events"
                f" WHERE kind IN ({marks}) ORDER BY 1", METEOR_KINDS)]
        finally:
            db.close()

    def windows(self, window: Window) -> list:
        """The window in every year with meteors.

        A window across the turn of the year (Quadrantids) is shifted as a
        whole, not cut apart on New Year's Eve.  Years in which nothing was
        measured in the window are dropped.
        """
        out = []
        for year in self.years():
            r = self.range(window.in_year(year))
            if r.hours_observed > 0:
                out.append((year, r))
        return out

    def rmob(self, year: int, month: int) -> str:
        from ..report.rmob import monthly_text

        first = date(year, month, 1)
        last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
        return monthly_text(self.range(Window(first, last)).counts())

    def range(self, window: Window) -> Range:
        return load(self.db_path, self.coverage, window)

    def png(self, name: str, window: Window) -> bytes:
        key = (name, window, self._state(window.first, window.last))
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        r = self.range(window)
        with _draw:
            if name == "timeline":
                data = chart_timeline(r, self.theme)
            elif name == "days":
                data = chart_overlay(r, self.theme, self.colormap)
            elif name == "colorgramme":
                data = chart_colorgram(r, self.theme, self.colormap)
            elif name == "distributions":
                data = chart_distributions(
                    events(self.db_path, window), self.theme, _span(r))
            elif name == "years":
                if window.days > MAX_COMPARE:
                    raise KeyError(name)
                windows = self.windows(window)
                if len(windows) < 2:       # one line is no comparison
                    raise KeyError(name)
                data = chart_years(windows, self.theme, self.colormap,
                                   window.label(tr("%d %b")))
            elif name == "series":
                data = chart_series(events(self.db_path, window), r,
                                    self.theme)
            elif name == "rejected":
                rj = rejected(self.db_path, window)
                if not rj or not len(rj["utc"]):
                    raise KeyError(name)
                data = chart_rejected(rj, events(self.db_path, window),
                                      r, self.theme)
            elif name == "shower":
                fit, _ = shower_fit(r, self.tx, self.rx)
                if fit is None:
                    raise KeyError(name)
                data = chart_shower(r, fit, self.theme)
            elif name == "noise":
                series = noise_series(self.db_path, window)
                if series is None:
                    raise KeyError(name)
                data = chart_noise(series, self.theme, self.colormap,
                                   _span(r))
            else:
                raise KeyError(name)
        with self._lock:
            self._cache[key] = data
            while len(self._cache) > self.size:
                self._cache.popitem(last=False)
        return data

"""Daily report as a self-contained HTML file.

Everything is inside this one file: charts and screenshots are embedded as
Base64.  The report can thus be moved, attached to a mail and archived
without losing any images.

The day is a UTC day.  That is not arbitrary: the meteor rate follows the
rotation of the earth against the apex, and all data to compare with (RMOB,
IMO) is in UTC.  A local change of day would cut the morning maximum apart.
"""
from __future__ import annotations

import base64
import html
import io
import json
import sqlite3
import wave
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from ..i18n import decimal, language, tr
from .colorgram import write as write_colorgram
from .counts import METEOR_KINDS, HourlyCounts
from .counts import load as load_counts
from .theme import DARK, Theme, resolve

#: Colors as in the waterfall, so that report and live picture match.
KIND_COLORS = {
    "underdense": "#e9edf2",
    "overdense": "#ffd166",
    "head_echo": "#4cc9f0",
    "aircraft": "#8d99ae",
    "carrier": "#6c7480",
    "noise": "#c77dff",
}
KIND_LABELS = {
    "underdense": "Underdense",
    "overdense": "Overdense",
    "head_echo": "Head echo",
    "aircraft": "Aircraft",
    "carrier": "Interfering carrier",
    "noise": "Broadband interference",
}



def kind_label(kind: str) -> str:
    """Name of a class in the selected language."""
    return tr(KIND_LABELS.get(kind, kind))


ACCENT = "#ff7300"
GREY = "#8b9096"
PAPER = "#1c1f25"
INK = "#14161a"


@dataclass
class EventRow:
    #: Running number from ``events.db`` - with it the event can be found
    #: again later, for example for ``--plot3d``.
    id: int
    utc: datetime
    kind: str
    snr_db: float
    duration: float
    peak_freq: float
    doppler_slope: float
    bandwidth_hz: float
    n_frames: int
    folder: Path
    #: Frequency extent of the track.  It is in the database and is needed
    #: for cropping the spatial view - unlike ``meta.json`` it is always
    #: there, even if the event folder is missing.
    f_min: float = 0.0
    f_max: float = 0.0
    #: Beacon that was being listened to.  Empty for events from a time when
    #: the column did not exist yet - unknown, not guessed.
    beacon: str = ""

    @property
    def is_meteor(self) -> bool:
        return self.kind in METEOR_KINDS

    @property
    def shot(self) -> Path | None:
        png = self.folder / "spectro.png"
        return png if png.is_file() else None

    @property
    def wav(self) -> Path | None:
        path = self.folder / "audio.wav"
        return path if path.is_file() else None

    @property
    def meta(self) -> dict:
        """The recording header, if it still lies next to the image.

        The database knows only the evaluated key figures; the reception
        parameters (tuning, FFT, decimation) are solely in ``meta.json``.
        If that file is missing, the report falls back to the database
        values.
        """
        path = self.folder / "meta.json"
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return {}


@dataclass
class DailyReport:
    day: date
    rows: list[EventRow]
    #: Share of each hour that was recorded - 0 to 1.
    coverage: np.ndarray
    #: Whole month for the colorgramme, or None.
    month: HourlyCounts | None = None
    #: Noise floor of this day, if the series was recorded.
    noise: Any = None
    db_path: Path | None = None
    archive_dir: Path | None = None

    @property
    def meteors(self) -> list[EventRow]:
        return [r for r in self.rows if r.is_meteor]

    @property
    def rejected(self) -> list[EventRow]:
        return [r for r in self.rows if not r.is_meteor]

    @property
    def received(self) -> bool:
        """Whether the receiver ran on this day at all."""
        return bool(self.rows or self.noise is not None
                    or self.observed_hours > 0)

    @property
    def observed_hours(self) -> float:
        return float(self.coverage.sum())

    @property
    def kinds_present(self) -> list[str]:
        seen = {r.kind for r in self.rows}
        order = list(METEOR_KINDS) + ["aircraft", "carrier", "noise"]
        return [k for k in order if k in seen] + sorted(seen - set(order))

    def per_hour(self, kind: str) -> np.ndarray:
        out = np.zeros(24, dtype=int)
        for row in self.rows:
            if row.kind == kind:
                out[row.utc.hour] += 1
        return out

    @property
    def meteors_per_hour(self) -> np.ndarray:
        out = np.zeros(24, dtype=int)
        for row in self.meteors:
            out[row.utc.hour] += 1
        return out

    @property
    def rate(self) -> float | None:
        """Meteors per *observed* hour.

        Without this normalization a daily total says nothing as soon as the
        receiver did not run all the time.
        """
        if self.observed_hours < 0.05:
            return None
        return len(self.meteors) / self.observed_hours

    @property
    def beacons(self) -> list[str]:
        """Beacons that were really recorded on this day.

        Empty if the database dates from before the column existed - then
        the report does not know and takes what is configured.
        """
        return sorted({r.beacon for r in self.rows if r.beacon})

    @property
    def hourly_rate(self) -> np.ndarray:
        """Hourly rate normalized to the coverage; NaN where there is too
        little observing time.
        """
        counts = self.meteors_per_hour.astype(float)
        rate = np.full(24, np.nan)
        usable = self.coverage > 0.2
        rate[usable] = counts[usable] / self.coverage[usable]
        return rate

    @property
    def best(self) -> EventRow | None:
        return max(self.meteors, key=lambda r: r.snr_db, default=None)


def _resolve(folder: str, db_path: Path) -> Path:
    """Find the event folder even if the report runs elsewhere.

    The database holds the path as it was at recording time - mostly
    relative to the working directory of that time.
    """
    direct = Path(folder)
    if direct.is_dir():
        return direct
    root = db_path.parent
    for candidate in (root / direct.name,
                      root / direct.parent.name / direct.name,
                      root.parent / direct):
        if candidate.is_dir():
            return candidate
    return direct


def newest_day(db_path: str | Path) -> date:
    """The latest day with events.

    It is here and not only in :func:`collect` because some things are
    decided before collecting - for example which section of the archive has
    to be evaluated for the noise floor.
    """
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(path)
    db = sqlite3.connect(path)
    try:
        newest = db.execute(
            "SELECT MAX(substr(utc, 1, 10)) FROM events").fetchone()
    finally:
        db.close()
    if not newest or not newest[0]:
        raise ValueError(f"{path} contains no events")
    return date.fromisoformat(newest[0])


def collect(db_path: str | Path, day: date | None = None,
            archive_dir: str | Path | None = None) -> DailyReport:
    """Collect the events and the coverage of a day."""
    path = Path(db_path)
    if day is None:
        day = newest_day(path)
    if not path.exists():
        raise FileNotFoundError(path)

    db = sqlite3.connect(path)

    # ``beacon`` exists only since beacons became selectable.  An older
    # database lacks the column - it is then filled with an empty string,
    # instead of swallowing the error and losing the day.
    columns = {row[1] for row in db.execute("PRAGMA table_info(events)")}
    beacon_column = "beacon" if "beacon" in columns else "'' AS beacon"
    raw = db.execute(
        "SELECT utc, kind, peak_snr_db, duration, peak_freq, doppler_slope,"
        f" bandwidth_hz, n_frames, path, id, f_min, f_max, {beacon_column} FROM events"
        " WHERE substr(utc, 1, 10) = ? ORDER BY utc", (day.isoformat(),)
    ).fetchall()
    db.close()

    rows = [EventRow(id=int(r[9]),
                     utc=datetime.fromisoformat(r[0]).astimezone(timezone.utc),
                     kind=r[1], snr_db=float(r[2]), duration=float(r[3]),
                     peak_freq=float(r[4]), doppler_slope=float(r[5]),
                     bandwidth_hz=float(r[6]), n_frames=int(r[7]),
                     folder=_resolve(r[8], path),
                     f_min=float(r[10]), f_max=float(r[11]),
                     beacon=str(r[12] or ""))
            for r in raw]

    coverage = np.zeros(24, dtype=float)
    month: HourlyCounts | None = None
    if archive_dir:
        from .coverage import from_archive
        table = from_archive(archive_dir)
        for hour in range(24):
            coverage[hour] = table.get((day, hour), 0.0)
    else:
        # Without an archive, only the assumption remains that observation
        # was continuous between the first and the last event.  That is a
        # lower limit of the observing time and is called that in the
        # report.
        if rows:
            first, last = rows[0].utc, rows[-1].utc
            for hour in range(24):
                if first.hour <= hour <= last.hour:
                    coverage[hour] = 1.0
            coverage[first.hour] = 1.0 - first.minute / 60.0
            if last.hour != first.hour:
                coverage[last.hour] = (last.minute + 1) / 60.0

    try:
        counts = load_counts(path)
        if archive_dir:
            counts = counts.with_coverage(from_archive(archive_dir))
        month = counts.month_slice(day.year, day.month)
    except (FileNotFoundError, ValueError):
        month = None

    # The noise floor is in the same file, but only since the series exists
    # - older databases do not have the table, and the report then simply
    # leaves the section out.
    from .noise import load as load_noise
    noise = load_noise(path).day(day)
    if not archive_dir and not rows and not noise.empty:
        # No event to estimate from, but the noise series says when the
        # receiver ran.
        step = float(np.median(np.diff(noise.t))) if len(noise.t) > 1 else 60.0
        for t in noise.t:
            coverage[int(t // 3600) % 24] += step / 3600.0
        coverage = np.minimum(coverage, 1.0)
    return DailyReport(day=day, rows=rows, coverage=coverage, month=month,
                       db_path=path, noise=None if noise.empty else noise,
                       archive_dir=Path(archive_dir) if archive_dir else None)


# ------------------------------------------------------------------ Charts

def _style(fig, axes, theme: Theme = DARK) -> None:
    fig.patch.set_facecolor(theme.surface)
    for ax in axes:
        ax.set_facecolor(theme.bg)
        for spine in ax.spines.values():
            spine.set_color(theme.line)
        ax.tick_params(colors=theme.muted, labelsize=8)
        ax.xaxis.label.set_color(theme.muted)
        ax.yaxis.label.set_color(theme.muted)


def _grid(theme: Theme) -> str:
    """Grid color: a touch lighter or darker than the background of the axes.

    Laid over the axes area as an opacity, not as a fixed value - a white
    grid on a white background would be invisible.
    """
    return "#ffffff14" if theme.dark else "#00000014"


def _png(fig) -> str:
    import matplotlib.pyplot as plt
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def chart_hours(report: DailyReport, theme: Theme = DARK) -> str:
    """Hourly course: bars by class, below them the coverage."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (ax, cov) = plt.subplots(
        2, 1, figsize=(10.0, 4.4), dpi=110, sharex=True,
        gridspec_kw={"height_ratios": [4, 1], "hspace": 0.10})
    _style(fig, (ax, cov), theme)

    x = np.arange(24)
    bottom = np.zeros(24)
    for kind in [k for k in report.kinds_present if k in METEOR_KINDS]:
        values = report.per_hour(kind).astype(float)
        ax.bar(x, values, bottom=bottom, width=0.82, linewidth=0,
               color=theme.kinds.get(kind, theme.text),
               label=kind_label(kind))
        bottom += values

    # Show the extrapolation only where observing time is really missing.
    # Over full hours it would lie exactly on the bars and only clutter the
    # chart.
    partial = (report.coverage > 0.2) & (report.coverage < 0.9)
    if partial.any():
        rate = report.hourly_rate
        counted = report.meteors_per_hour.astype(float)
        for hour in np.flatnonzero(partial):
            ax.plot([hour, hour], [counted[hour], rate[hour]], color=theme.accent,
                    linewidth=1.0, linestyle=":", zorder=4)
        ax.plot(np.flatnonzero(partial), rate[partial], "o", color=theme.accent,
                markersize=5, zorder=5,
                label=tr("scaled to the full hour"))

    ax.set_ylim(0, max(1.0, float(np.nanmax(np.append(
        report.meteors_per_hour, report.hourly_rate[partial])))) * 1.1)

    ax.set_ylabel(tr("Meteors per hour"))
    ax.grid(axis="y", color=_grid(theme), linewidth=0.6)
    ax.set_axisbelow(True)
    # Put the legend above the axes, not inside: on a strong day the bars
    # otherwise reach into the labels.
    # Without any meteor there is nothing to label.
    legend = None
    if ax.get_legend_handles_labels()[0]:
        legend = ax.legend(loc="lower left",
                           bbox_to_anchor=(0.0, 1.0, 1.0, 0.12),
                           mode="expand", borderaxespad=0.0, ncols=4,
                           fontsize=8, framealpha=0.0)
    for text in legend.get_texts() if legend else ():
        text.set_color(theme.muted)

    cov.fill_between(np.arange(25) - 0.5,
                     np.append(report.coverage, report.coverage[-1]) * 100.0,
                     step="post", color=theme.muted, alpha=0.55, linewidth=0)
    cov.set_ylim(0, 105)
    cov.set_yticks([0, 50, 100])
    cov.set_ylabel(tr("Observed %"), fontsize=8)
    cov.set_xlabel(tr("Hour (UTC)"))
    cov.set_xlim(-0.6, 23.6)
    cov.set_xticks(np.arange(0, 24, 2))
    cov.grid(axis="y", color=_grid(theme), linewidth=0.6)
    # No tight_layout: it does not get along with the fixed hspace of the
    # two coupled axes.
    fig.subplots_adjust(left=0.075, right=0.985, top=0.925, bottom=0.12)
    return _png(fig)


def chart_noise(report: DailyReport, colormap: str = "sdr",
                theme: Theme = DARK) -> str | None:
    """Noise floor of the day, in the style of the other charts."""
    if report.noise is None:
        return None
    from . import noise as noisereport
    return _png(noisereport.figure(report.noise, colormap=colormap,
                                   theme=theme))


def chart_population(report: DailyReport,
                     theme: Theme = DARK) -> str:
    """Duration against SNR - shows what the day consists of."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(5.0, 3.6), dpi=110)
    _style(fig, (ax,), theme)
    for kind in report.kinds_present:
        rows = [r for r in report.rows if r.kind == kind]
        if not rows:
            continue
        ax.scatter([max(r.duration, 0.02) for r in rows],
                   [r.snr_db for r in rows], s=26,
                   facecolors="none", linewidths=1.2,
                   edgecolors=theme.kinds.get(kind, theme.text),
                   label=kind_label(kind))
    ax.set_xscale("log")
    # Write out the seconds - the power-of-ten notation of the log axis is
    # hard to read for values around 0.3 s.
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    ax.xaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0, 2.0, 5.0)))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_xlabel(tr("Duration (s)"))
    ax.set_ylabel("SNR (dB)")
    ax.grid(color=_grid(theme), linewidth=0.6)
    ax.set_axisbelow(True)
    # Leave some room, otherwise the legend covers the topmost points.
    ax.margins(x=0.12, y=0.18)
    legend = ax.legend(loc="upper left", fontsize=8, framealpha=0.0)
    for text in legend.get_texts():
        text.set_color(theme.muted)
    fig.tight_layout()
    return _png(fig)


def chart_colorgram(report: DailyReport, colormap: str = "sdr",
                    theme: Theme = DARK) -> str | None:
    if report.month is None:
        return None
    buf = io.BytesIO()
    stem = report.day.strftime("%Y-%m")
    # Flatter than the standalone export: the report shows the colorgramme
    # at full width, where a month would otherwise fill a whole screen
    # height.
    write_colorgram(buf, report.month, colormap=colormap, row_height=0.16,
                    highlight=report.day, fmt="png", dark=theme.dark,
                    accent=theme.accent,
                    title=tr("Colorgramme {stem} - {total} meteors", stem=stem,
                             total=report.month.total))
    return base64.b64encode(buf.getvalue()).decode()


# ------------------------------------------------------------------ Images

def _embed_shot(path: Path, width: int) -> tuple[str, str]:
    """Embed a screenshot as JPEG.

    There is deliberately only *one* version per image: the gallery shows it
    small, the overlay shows the same data object large.  Embedding two
    resolutions would double the report without any gain.
    """
    try:
        from PIL import Image
    except ModuleNotFoundError:
        return "image/png", base64.b64encode(path.read_bytes()).decode()
    with Image.open(path) as im:
        im = im.convert("RGB")
        if im.width > width:
            size = (width, round(im.height * width / im.width))
            im = im.resize(size, Image.LANCZOS)
        buf = io.BytesIO()
        # Noise carpets are expensive for JPEG; 82 is the point at which the
        # file gets noticeably smaller without the track suffering.
        im.save(buf, "JPEG", quality=82, optimize=True)
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode()


def _embed_audio(row: EventRow, rate: int = 8000,
                 pad: float = 1.5) -> str | None:
    """Embed a recording as WAV - cropped and at a lower sample rate.

    The recorder shifts the baseband to an 800 Hz tone and filters at 1.5
    kHz; above a sample rate of 8 kHz there is nothing left to hear.
    Together with cropping to the event plus ``pad`` seconds before and
    after, a recording shrinks from about 250 kB to about 60 kB.  Only that
    keeps a report with 60 recordings bearable - uncropped, the sounds alone
    would exceed 20 MB.
    """
    path = row.wav
    if path is None:
        return None
    try:
        with wave.open(str(path), "rb") as fh:
            if fh.getsampwidth() != 2 or fh.getnchannels() != 1:
                return None
            src = fh.getframerate()
            data = np.frombuffer(fh.readframes(fh.getnframes()), "<i2")
    except (OSError, wave.Error):
        return None
    if data.size == 0 or src <= 0:
        return None

    # The recording has a pre-roll: ``iq_t0`` is the start of the buffer,
    # ``t_start`` the start of the event.  Without that reference the whole
    # recording is kept - rather too long than missing the signal.
    meta = row.meta
    t_zero, t_start = meta.get("iq_t0"), meta.get("t_start")
    if t_zero is not None and t_start is not None:
        offset = float(t_start) - float(t_zero)
        first = int(max(0.0, offset - pad) * src)
        last = int(min(len(data) / src, offset + row.duration + pad) * src)
        if last - first > 0.2 * src:
            data = data[first:last]

    audio = data.astype(np.float32) / 32768.0
    out_rate = int(src)
    if 0 < rate < src:
        try:
            from fractions import Fraction

            from scipy.signal import resample_poly
        except ModuleNotFoundError:
            pass
        else:
            step = Fraction(int(rate), int(src)).limit_denominator(64)
            audio = resample_poly(audio, step.numerator, step.denominator)
            out_rate = int(round(src * step.numerator / step.denominator))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(out_rate)
        fh.writeframes(np.clip(audio * 32767.0, -32768, 32767)
                       .astype("<i2").tobytes())
    return base64.b64encode(buf.getvalue()).decode()


def embed_plot3d(row: EventRow, archive_dir: Path,
                 colormap: str = "inferno") -> str | None:
    """Spatial view of an event as base64 PNG - or ``None``.

    It is not shown in the report, only included for download.  The data is
    solely in the spectrogram archive; without an archive, outside the
    recorded period or after an error there simply is none, and the card
    then gets no icon - that is more honest than offering a dead button.
    """
    from .plot3d import figure as figure3d
    from .plot3d import fit as fit3d
    from .plot3d import noise_floor, window

    centre = row.utc.timestamp() + row.duration / 2.0
    span, f_center, bw = fit3d(row.duration, row.f_min, row.f_max)
    try:
        times, power, freqs = window(archive_dir, centre, span, bw, f_center)
        floor = noise_floor(archive_dir, centre, bw, f_center)
    except (LookupError, OSError, ValueError):
        return None
    if not len(times):
        return None
    fig = figure3d(times, power, freqs, floor=floor, t_zero=centre,
                   colormap=colormap, dark=True,
                   mark=(row.peak_freq, 0.0),
                   title=f"{row.utc.strftime('%Y-%m-%d %H:%M:%S')} UTC   "
                         f"{row.kind}   {row.snr_db:.1f} dB SNR   "
                         f"{row.duration*1000:.0f} ms   "
                         f"{row.doppler_slope:+.0f} Hz/s",
                   subtitle=tr("Event #{id} - {x:.1f} s x {x2:.0f} Hz from "
                               "the archive, cropped to the event; height "
                               "is the distance to the noise floor", id=row.id,
                               x=times[-1] - times[0], x2=freqs[-1] - freqs[0]))
    # Not via _png: a 3D axis needs the same tight crop as with --plot3d,
    # otherwise the title sits at the edge of the image with empty space all
    # around.  The other charts of the report do not need it.
    import matplotlib.pyplot as plt
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def _facts(row: EventRow) -> list[tuple[str, str]]:
    """What is known about an event, in reading order."""
    meta = row.meta
    out: list[tuple[str, str]] = [
        (tr("Time (UTC)"), row.utc.strftime(tr("%Y-%m-%d %H:%M:%S") + ".%f")[:-3]),
        (tr("Class"), kind_label(row.kind)),
        ("SNR", f"{row.snr_db:.1f} dB"),
        (tr("Duration"), f"{row.duration:.3f} s"),
        (tr("Peak frequency"), f"{row.peak_freq:+.1f} Hz"),
        (tr("Doppler drift"), f"{row.doppler_slope:+.1f} Hz/s"),
        (tr("Bandwidth"), f"{row.bandwidth_hz:.1f} Hz"),
        (tr("Rows"), str(row.n_frames)),
    ]
    span = (meta.get("f_min"), meta.get("f_max"))
    if None not in span and abs(float(span[1]) - float(span[0])) > 0.01:
        out.append((tr("Frequency range"),
                    f"{float(span[0]):+.1f} … {float(span[1]):+.1f} Hz"))
    if meta.get("aircraft"):
        out.append((tr("Aircraft"), str(meta["aircraft"])))
    if meta.get("signal_freq"):
        out.append((tr("Transmit frequency"),
                    f"{float(meta['signal_freq']) / 1e6:.4f} MHz"))
    if meta.get("tune_freq"):
        out.append((tr("Tuning"),
                    f"{float(meta['tune_freq']) / 1e6:.4f} MHz"))
    if meta.get("decim_rate"):
        out.append((tr("Baseband"), f"{float(meta['decim_rate']) / 1000:.1f} kS/s"))
    if meta.get("nfft"):
        hop = meta.get("hop")
        out.append(("FFT",
                    f"{int(meta['nfft'])}" + (tr(" / hop {hop}", hop=int(hop)) if hop
                                              else "")))
    if meta.get("source"):
        out.append((tr("Source"), str(meta["source"])))
    out.append((tr("Folder"), str(row.folder)))
    return out


def _facts_table(row: EventRow) -> str:
    body = "".join(f"<tr><th>{html.escape(k)}</th>"
                   f"<td>{html.escape(v)}</td></tr>" for k, v in _facts(row))
    return f'<table class="facts-table"><tbody>{body}</tbody></table>'


#: Line drawings instead of emoji: they inherit the text color, stay clean
#: in print and look the same on every system.
ICON_INFO = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
             '<circle cx="10" cy="10" r="7.6"/>'
             '<path d="M10 9.2v4.6"/><path d="M10 6.4v.1"/></svg>')
ICON_PLAY = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
             '<path d="M7.4 5.6l7 4.4-7 4.4z" fill="currentColor" '
             'stroke-linejoin="round"/></svg>')
ICON_STOP = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
             '<path d="M7.2 5.8v8.4M12.8 5.8v8.4"/></svg>')
ICON_DOWN = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
             '<path d="M10 3.4v8.4"/><path d="M6.4 8.6L10 12.2l3.6-3.6"/>'
             '<path d="M4.2 14.4v1.4h11.6v-1.4"/></svg>')
#: Sound track with an arrow: tells the sound download from the image
#: download.
ICON_WAV = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
            '<path d="M3 8.6v2.8M5.6 6.4v7.2M8.2 4.6v10.8M10.8 7.4v5.2"/>'
            '<path d="M15.2 4.2v8"/><path d="M12.8 9.8l2.4 2.4 2.4-2.4"/>'
            '<path d="M12.6 15.6h5.2"/></svg>')
#: Cube in oblique view - the same viewing direction as in the image behind
#: it.
ICON_CUBE = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
             '<path d="M10 2.8l6.2 3.3v7.8L10 17.2l-6.2-3.3V6.1z" '
             'stroke-linejoin="round"/>'
             '<path d="M3.8 6.1L10 9.4l6.2-3.3"/><path d="M10 9.4v7.8"/>'
             '</svg>')
ICON_PREV = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
             '<path d="M12.4 4.2L6.6 10l5.8 5.8"/></svg>')
ICON_NEXT = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
             '<path d="M7.6 4.2L13.4 10l-5.8 5.8"/></svg>')


def _logo(path: str | Path) -> str | None:
    file = Path(path)
    if not file.is_file():
        return None
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp",
            ".svg": "image/svg+xml"}.get(file.suffix.lower())
    if mime is None:
        return None
    return f"data:{mime};base64,{base64.b64encode(file.read_bytes()).decode()}"


#: Edge lengths of the favicon.  Both are drawn individually, not scaled
#: down from a large version: :mod:`meteorscan.ui.icon` enlarges the
#: white-hot head below 64 pixels, because it would otherwise blur into dull
#: gray when scaled down.  If that were left to the browser, precisely this
#: correction would not happen.
FAVICON_SIZES = (16, 32)


def _favicon(source: str | Path = "") -> str:
    """The program icon as embedded ``<link>`` lines.

    The same icon as in the dock and the window - drawn, not shipped, and
    with the same color table as there ("sdr"), so that the browser tab
    looks like the program next to it.  Measured, both sizes together take
    2.7 kB of base64.
    """
    from ..ui.icon import pixels

    # A path that leads nowhere must not cost the report - then the meteor
    # is drawn, just as it is without an icon of one's own.
    art: Path | None = Path(source) if source else None
    if art is not None and not (art.is_file() and art.suffix.lower()
                                in (".png", ".jpg", ".jpeg", ".gif", ".webp")):
        art = None
    return "".join(
        f'<link rel="icon" type="image/png" sizes="{size}x{size}" '
        f'href="data:image/png;base64,'
        f'{base64.b64encode(pixels(size, art)).decode()}">\n'
        for size in FAVICON_SIZES)


def _logo_for(path: str | Path, theme: Theme) -> str | None:
    """Logo for a palette - with a light sibling image, if there is one.

    If there is a ``logo-light.png`` next to ``logo.png``, the light palette
    uses it.  The default logo brings it along
    (:func:`meteorscan.ui.logo.write_pair`); those who use their own can
    follow the same rule.

    There is no single version for both backgrounds: the text color of the
    dark report reaches 1.23:1 on white, and the best compromise gray only
    3.98:1 against both.  If the sibling image is missing, the one logo is
    used - that is then the decision of the operator, not a silent error.
    """
    file = Path(path)
    if not theme.dark:
        light = file.with_name(f"{file.stem}-light{file.suffix}")
        if light.is_file():
            file = light
    return _logo(file)


# -------------------------------------------------------------------- HTML

def stylesheet(mode: str = "dark", accent: str = "orange") -> str:
    """The style sheet for a mode - palette plus template.

    The template is always the same; it only knows variable names.  With
    ``auto`` the dark palette is on ``:root`` and the light one under
    ``prefers-color-scheme: light`` - a browser without a preference thus
    gets the report the way it has always been.
    """
    base_theme, counterpart = resolve(mode, accent)
    schema = ("light dark" if counterpart is not None
              else ("dark" if base_theme.dark else "light"))
    blocks = [f":root {{ color-scheme: {schema}; {base_theme.css_vars()} }}"]
    if counterpart is not None:
        # Order is everything here: both rules have the same specificity, so
        # the later one wins.  If the basic rule came *after* the media
        # query, the charts of the other palette would always stay hidden -
        # in both schemes.
        blocks.append(f".only-{counterpart.name} {{ display: none; }}")
        blocks.append(f"@media (prefers-color-scheme: "
                       f"{'light' if counterpart.name == 'light' else 'dark'}) "
                       f"{{ :root {{ {counterpart.css_vars()} }} "
                       f".only-{base_theme.name} {{ display: none; }} "
                       f".only-{counterpart.name} {{ display: block; }} }}")
    return "\n".join(blocks) + "\n" + CSS


CSS = """
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
       font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI",
             Helvetica, Arial, sans-serif; }
.wrap { max-width: 1080px; margin: 0 auto; padding: 32px 24px 64px; }
header { display: flex; align-items: flex-end; gap: 20px; flex-wrap: wrap;
         border-bottom: 1px solid var(--line); padding-bottom: 18px; }
header img.logo { height: 44px; width: auto; }
header .who { margin-left: auto; text-align: right; color: var(--muted);
              font-size: 13px; line-height: 1.5; }
header .who b { color: var(--text); font-weight: 600; }
h1 { font-size: 22px; margin: 0; font-weight: 600; letter-spacing: -0.01em; }
h1 small { display: block; font-size: 13px; font-weight: 400; color: var(--muted);
           margin-top: 4px; letter-spacing: 0; }
h2 { font-size: 15px; margin: 40px 0 12px; font-weight: 600;
     text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); }
.tiles { display: grid; gap: 12px; margin-top: 24px;
         grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); }
.tile { background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
        padding: 14px 16px; }
.tile .k { font-size: 11px; text-transform: uppercase; letter-spacing: 0.07em;
           color: var(--muted); }
.tile .v { font-size: 26px; font-weight: 600; margin-top: 4px;
           font-variant-numeric: tabular-nums; }
.tile .v em { font-style: normal; font-size: 14px; color: var(--muted);
              font-weight: 400; }
.tile .s { font-size: 12px; color: var(--muted); margin-top: 2px; }
.tile.accent .v { color: var(--accent); }
figure { margin: 0; background: var(--surface); border: 1px solid var(--line);
         border-radius: 10px; padding: 10px; overflow-x: auto; }
figure img { display: block; width: 100%; height: auto; border-radius: 4px; }
figcaption { color: var(--muted); font-size: 12px; padding: 8px 4px 2px; }
.two { display: grid; gap: 16px; grid-template-columns: 1fr 1fr;
       align-items: start; }
.panel { background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
         padding: 14px 16px 4px; }
@media (max-width: 760px) { .two { grid-template-columns: 1fr; } }
table { width: 100%; border-collapse: collapse; font-size: 13px;
        font-variant-numeric: tabular-nums; }
th { text-align: right; color: var(--muted); font-weight: 500; font-size: 11px;
     text-transform: uppercase; letter-spacing: 0.06em;
     border-bottom: 1px solid var(--line); padding: 6px 8px; }
th:first-child, td:first-child { text-align: left; }
td { padding: 5px 8px; text-align: right; border-bottom: 1px solid var(--line-soft); }
tbody tr:hover { background: var(--surface); }
.eid { color: var(--faint); font-variant-numeric: tabular-nums;
        margin-left: 6px; }
td.eid { text-align: left; margin: 0; }
.chip { display: inline-block; padding: 1px 8px; border-radius: 999px;
        font-size: 11px; border: 1px solid currentColor; }
.gallery { display: grid; gap: 14px; margin-top: 4px; align-items: start;
           grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); }
.shot { background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
        overflow: hidden; cursor: zoom-in; }
.shot:hover { border-color: var(--accent); }
.shot img { display: block; width: 100%; height: auto; }
.shot .meta { padding: 8px 11px 6px; font-size: 12px; color: var(--muted); }
.shot .meta b { color: var(--text); font-weight: 600; font-size: 13px; }
.tools { display: flex; gap: 6px; padding: 0 9px 9px; cursor: default; }
.tool { display: inline-flex; align-items: center; justify-content: center;
        width: 30px; height: 30px; padding: 0; border-radius: 8px;
        background: var(--surface2); border: 1px solid var(--line); color: var(--muted);
        cursor: pointer; text-decoration: none; }
.tool:hover { border-color: var(--accent); color: var(--accent); }
.tool.on { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
.tool svg { width: 18px; height: 18px; pointer-events: none; fill: none;
            stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; }
.shot.playing { border-color: var(--accent); }
.tool .stop { display: none; }
.playing .tool .stop { display: block; }
.playing .tool .go { display: none; }
.facts { padding: 0 11px 11px; cursor: default; }
.facts-table { font-size: 12px; }
.facts-table th { text-align: left; text-transform: none; letter-spacing: 0;
                  font-size: 12px; padding: 3px 8px 3px 0; border: 0;
                  font-weight: 400; white-space: nowrap; }
.facts-table td { padding: 3px 0; border: 0; word-break: break-all; }
.note { color: var(--muted); font-size: 13px; margin: 10px 0 0;
        border-left: 2px solid var(--line); padding-left: 12px; }
[hidden] { display: none !important; }
.lightbox { position: fixed; inset: 0; z-index: 50; display: flex;
            flex-direction: column; align-items: center;
            justify-content: center; gap: 14px; padding: 3vh 3vw;
            background: var(--veil); backdrop-filter: blur(3px); }
.lightbox img { max-width: 84vw; max-height: 72vh; width: auto; height: auto;
                border-radius: 6px; box-shadow: 0 18px 50px var(--shadow); }
/* As soon as the metadata is open, the image has to make room - otherwise
   the table pushes the rest out of the window. */
.lightbox.open-facts img { max-height: 42vh; }
.lb-meta { color: var(--muted); font-size: 14px; text-align: center;
           font-variant-numeric: tabular-nums; }
.lb-meta b { color: var(--text); }
.lb-count { color: var(--faint); margin-left: 10px; }
.lb-tools { display: flex; gap: 8px; }
.lb-facts { background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
            padding: 10px 14px; max-width: 520px; max-height: 30vh;
            overflow-y: auto; }
.lb-nav { position: absolute; top: 50%; transform: translateY(-50%);
          width: 46px; height: 46px; border-radius: 50%; cursor: pointer;
          background: var(--surface-veil); color: var(--text); border: 1px solid var(--line);
          display: flex; align-items: center; justify-content: center; }
.lb-nav:hover { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
.lb-nav svg { width: 22px; height: 22px; fill: none; stroke: currentColor;
              stroke-width: 1.6; stroke-linecap: round;
              stroke-linejoin: round; }
.lb-prev { left: 2vw; } .lb-next { right: 2vw; }
@media (max-width: 620px) { .lb-prev { left: 4px; } .lb-next { right: 4px; } }
.lb-close { position: absolute; top: 14px; right: 18px; width: 40px;
            height: 40px; border-radius: 50%; cursor: pointer;
            background: var(--surface); color: var(--text); border: 1px solid var(--line);
            font: 400 24px/1 -apple-system, Helvetica, Arial, sans-serif; }
.lb-close:hover { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
.lb-hint { color: var(--dim); font-size: 12px; }
footer { margin-top: 48px; border-top: 1px solid var(--line); padding-top: 14px;
         color: var(--faint); font-size: 12px; }
a { color: var(--accent); }
@media print {
  body { background: #fff; color: #000; }
  .tile, figure, .shot, header { border-color: #ccc; background: #fff; }
  h2, .tile .k, .tile .s, figcaption, .shot .meta, footer { color: #555; }
  .gallery { grid-template-columns: 1fr 1fr; }
  .shot { cursor: default; }
  .tools, .lb-hint { display: none !important; }
  .facts-table th, .facts-table td { color: #555; }
  .lightbox { display: none !important; }
}
"""


def lightbox_markup() -> str:
    """Frame of the large view; the web interface uses the same one."""
    return ('<div class="lightbox" id="lightbox" tabindex="-1" hidden>'
            '<button class="lb-close" type="button" '
            f'aria-label="{tr("Close")}">&times;</button>'
            f'<button class="lb-nav lb-prev" type="button" '
            f'aria-label="{tr("Previous image")}">{ICON_PREV}</button>'
            f'<button class="lb-nav lb-next" type="button" '
            f'aria-label="{tr("Next image")}">{ICON_NEXT}</button>'
            '<img class="lb-img" alt="">'
            '<div class="lb-meta"></div>'
            '<div class="lb-tools">'
            f'<button class="tool lb-info" type="button" '
            f'title="{tr("Show metadata")}" aria-label="{tr("Metadata")}">'
            f'{ICON_INFO}</button>'
            f'<button class="tool lb-play" type="button" '
            f'title="{tr("Play recording")}" aria-label="{tr("Play")}">'
            f'<span class="go">{ICON_PLAY}</span>'
            f'<span class="stop">{ICON_STOP}</span></button>'
            f'<a class="tool lb-wav" href="#" title="{tr("Download recording")}" '
            f'aria-label="{tr("Download recording")}">{ICON_WAV}</a>'
            f'<a class="tool lb-dl" href="#" title="{tr("Download image")}" '
            f'aria-label="{tr("Download")}">{ICON_DOWN}</a>'
            '</div>'
            '<div class="lb-facts" hidden></div></div>')


#: Large view and tools.  The overlay shows exactly the same data object as
#: the tile - nothing is loaded later and nothing is embedded twice.  The
#: download link, too, gets its address only here: if it were in the HTML,
#: every image would be in the file twice.
SCRIPT = """
(function () {
  var shots = Array.prototype.slice.call(
      document.querySelectorAll('.gallery .shot'));
  if (!shots.length) return;

  var box = document.getElementById('lightbox');
  var img = box.querySelector('.lb-img');
  var meta = box.querySelector('.lb-meta');
  var facts = box.querySelector('.lb-facts');
  var lbInfo = box.querySelector('.lb-info');
  var lbPlay = box.querySelector('.lb-play');
  var lbDown = box.querySelector('.lb-dl');
  var lbWav = box.querySelector('.lb-wav');
  var index = -1;
  var sound = null;

  function stop() {
    if (sound) { sound.pause(); sound.currentTime = 0; }
    sound = null;
    shots.forEach(function (s) { s.classList.remove('playing'); });
    box.classList.remove('playing');
  }

  function toggleSound(shot) {
    var track = shot.querySelector('audio');
    if (!track) return;
    if (sound === track) { stop(); return; }
    stop();
    sound = track;
    shot.classList.add('playing');
    if (shots[index] === shot) box.classList.add('playing');
    track.currentTime = 0;
    var started = track.play();
    if (started && started.catch) started.catch(stop);
  }

  function toggleFacts(panel, button) {
    if (!panel) return;
    panel.hidden = !panel.hidden;
    if (button) button.classList.toggle('on', !panel.hidden);
    if (panel === facts) box.classList.toggle('open-facts', !panel.hidden);
  }

  shots.forEach(function (shot, i) {
    var link = shot.querySelector('.js-dl');
    if (link) {
      link.href = shot.querySelector('img').src;
      link.setAttribute('download', link.getAttribute('data-name'));
    }
    var track = shot.querySelector('audio');
    if (track) track.addEventListener('ended', stop);
    // As with the image: the address comes from the <audio> beside it, so
    // that the sound is not in the file a second time.
    var wav = shot.querySelector('.js-wav');
    if (wav && track) {
      wav.href = track.getAttribute('src');
      wav.setAttribute('download', wav.getAttribute('data-name'));
    }

    shot.addEventListener('click', function (e) {
      // A click on a tool does not open the large view
      if (e.target.closest('.tools, .facts')) return;
      show(i);
    });
    var info = shot.querySelector('.js-info');
    if (info) info.addEventListener('click', function () {
      toggleFacts(shot.querySelector('.facts'), info);
    });
    var play = shot.querySelector('.js-play');
    if (play) play.addEventListener('click', function () { toggleSound(shot); });
  });

  function show(i) {
    index = (i + shots.length) % shots.length;
    var shot = shots[index];
    if (sound && sound !== shot.querySelector('audio')) stop();

    img.src = shot.querySelector('img').src;
    meta.innerHTML = shot.querySelector('.meta').innerHTML
      + '<span class="lb-count">' + (index + 1) + ' / ' + shots.length
      + '</span>';

    var panel = shot.querySelector('.facts');
    facts.innerHTML = panel ? panel.innerHTML : '';
    facts.hidden = true;
    box.classList.remove('open-facts');
    lbInfo.hidden = !panel;
    lbInfo.classList.remove('on');

    lbPlay.hidden = !shot.querySelector('audio');
    box.classList.toggle('playing',
      !!sound && sound === shot.querySelector('audio'));

    var link = shot.querySelector('.js-dl');
    lbDown.hidden = !link;
    if (link) {
      lbDown.href = link.href;
      lbDown.setAttribute('download', link.getAttribute('download'));
    }

    var tone = shot.querySelector('.js-wav');
    lbWav.hidden = !tone;
    if (tone) {
      lbWav.href = tone.href;
      lbWav.setAttribute('download', tone.getAttribute('download'));
    }

    box.hidden = false;
    document.body.style.overflow = 'hidden';
    box.focus();
  }

  function hide() {
    box.hidden = true;
    img.removeAttribute('src');
    document.body.style.overflow = '';
    if (index >= 0) shots[index].scrollIntoView({block: 'nearest'});
  }

  box.querySelector('.lb-close').addEventListener('click', hide);
  box.querySelector('.lb-prev').addEventListener('click', function (e) {
    e.stopPropagation(); show(index - 1);
  });
  box.querySelector('.lb-next').addEventListener('click', function (e) {
    e.stopPropagation(); show(index + 1);
  });
  lbInfo.addEventListener('click', function () {
    toggleFacts(facts, lbInfo);
  });
  lbPlay.addEventListener('click', function () { toggleSound(shots[index]); });
  // The download carries its own address - just do not close
  lbDown.addEventListener('click', function (e) { e.stopPropagation(); });
  lbWav.addEventListener('click', function (e) { e.stopPropagation(); });

  // A click beside it closes; a click on image, text or tool does not
  box.addEventListener('click', function (e) {
    if (e.target === box) hide();
  });
  if (shots.length < 2) {
    box.querySelector('.lb-prev').hidden = true;
    box.querySelector('.lb-next').hidden = true;
  }

  document.addEventListener('keydown', function (e) {
    if (box.hidden) return;
    if (e.key === 'Escape') hide();
    else if (e.key === 'ArrowRight') show(index + 1);
    else if (e.key === 'ArrowLeft') show(index - 1);
    else if (e.key === 'i' || e.key === 'I') toggleFacts(facts, lbInfo);
    else if (e.key === ' ' || e.key === 'Spacebar') toggleSound(shots[index]);
    else return;
    e.preventDefault();
  });
})();
"""


def _tile(key: str, value: str, sub: str = "", accent: bool = False) -> str:
    cls = "tile accent" if accent else "tile"
    sub_html = f'<div class="s">{sub}</div>' if sub else ""
    return (f'<div class="{cls}"><div class="k">{key}</div>'
            f'<div class="v">{value}</div>{sub_html}</div>')


def _kind_var(kind: str) -> str:
    """Class color as a CSS variable instead of a fixed value.

    No color may be burned into the HTML: with ``theme = "auto"`` only the
    browser decides which palette applies.  The fallback ``--text`` catches
    a class the palette does not know.
    """
    return f"var(--kind-{kind}, var(--text))"


def _kind_chip(kind: str, n: int) -> str:
    colour = _kind_var(kind)
    label = kind_label(kind)
    return (f'<span class="chip" style="color:{colour}">{label} {n}</span>')


def _station_block(station: Any) -> str:
    name = html.escape(str(getattr(station, "name", "") or ""))
    locator = html.escape(str(getattr(station, "locator", "") or ""))
    qth = html.escape(str(getattr(station, "qth", "") or ""))
    lat = getattr(station, "lat", None)
    lon = getattr(station, "lon", None)
    alt = getattr(station, "alt", None)
    url = getattr(station, "url", "") or ""

    lines = []
    if name:
        lines.append(f"<b>{name}</b>")
    place = " · ".join(p for p in (qth, locator) if p)
    if place:
        lines.append(place)
    if lat is not None and lon is not None:
        position = (f"{abs(lat):.2f}°{'N' if lat >= 0 else 'S'} "
               f"{abs(lon):.2f}°{tr('E') if lon >= 0 else 'W'}")
        # The altitude is attached to the line with the coordinates instead
        # of getting its own: standing alone, "40 m" would be no location,
        # and the header should not grow by a line because of a minor
        # matter.
        if alt is not None:
            position += f" · {alt:.0f} m"
        lines.append(position)
    if url:
        safe = html.escape(url)
        href = safe if "://" in safe else f"https://{safe}"
        lines.append(f'<a href="{href}">{safe}</a>')
    return "<br>".join(lines)


def _kind_table(report: DailyReport) -> str:
    """What the day consists of - one row per class."""
    total = len(report.rows)
    head = (tr("<table><thead><tr><th>Class</th><th>Count</th><th>Share</th><th>SNR "
               "median</th><th>Duration median</th></tr></thead><tbody>"))
    body = []
    for kind in report.kinds_present:
        rows = [r for r in report.rows if r.kind == kind]
        if not rows:
            continue
        colour = _kind_var(kind)
        snr = float(np.median([r.snr_db for r in rows]))
        dur = float(np.median([r.duration for r in rows]))
        body.append(
            f'<tr><td style="color:{colour}">'
            f"{kind_label(kind)}</td><td>{len(rows)}</td>"
            f"<td>{100.0 * len(rows) / total:.0f} %</td>"
            f"<td>{snr:.1f} dB</td><td>{dur:.2f} s</td></tr>")
    return head + "".join(body) + "</tbody></table>"


def _event_table(rows: list[EventRow], limit: int = 400) -> str:
    head = (tr("<table><thead><tr><th>No.</th><th>UTC</th><th>Class</th><th>SNR</th><th>Duration</th><th>Frequency</th><th>Drift</th><th>Width</th></tr></thead><tbody>"))
    body = []
    for row in rows[:limit]:
        colour = _kind_var(row.kind)
        body.append(
            f'<tr><td class="eid">#{row.id}</td>'
            f"<td>{row.utc.strftime('%H:%M:%S')}</td>"
            f'<td style="color:{colour}">{kind_label(row.kind)}</td>'
            f"<td>{row.snr_db:.1f} dB</td><td>{row.duration:.2f} s</td>"
            f"<td>{row.peak_freq:+.1f} Hz</td>"
            f"<td>{row.doppler_slope:+.1f} Hz/s</td>"
            f"<td>{row.bandwidth_hz:.1f} Hz</td></tr>")
    tail = "</tbody></table>"
    if len(rows) > limit:
        tail += (tr("<p class=\"note\">{x} more events not listed.</p>",
                    x=len(rows) - limit))
    return head + "".join(body) + tail


def write(path: str | Path, report: DailyReport, station: Any = None,
          colormap: str = "sdr", max_shots: int = 0,
          image_width: int = 990, audio: bool = True,
          audio_rate: int = 8000, audio_pad: float = 1.5,
          plot3d_min_snr: float = 0.0,
          plot3d_min_ms: float = 0.0, icon: str = "",
          theme: str = "dark", accent: str = "orange",
          beacon: str = "", signal_freq: float = 0.0) -> Path:
    """Write the report and return its path.

    ``audio=False`` leaves the sounds out; the report then gets about half
    as large but loses the option to listen.

    ``max_shots`` limits the gallery to the strongest N events; 0 - the
    default - shows all.  Every recording costs image and sound, measured
    about 180 kB, so a day with 143 meteors takes about 26 MB.

    ``plot3d_min_snr`` and ``plot3d_min_ms`` add a spatial view for download
    to strong *or* long events - it is not shown.  The two thresholds are an
    or: one is enough.  It costs about 180 kB per event and needs the
    spectrogram archive; 0 switches the respective threshold off, 0 for both
    switches the views off entirely.

    ``icon`` is the path from ``[ui] icon``; empty means that the meteor is
    drawn.  It ends up in the header as a favicon - see :func:`_favicon`.

    ``beacon`` and ``signal_freq`` label the header.  Without them
    ``station.beacon`` applies; if that is empty too, the line stays without
    a beacon - better than an invented name.

    ``accent`` selects the contrast color
    (:data:`~meteorscan.report.theme.ACCENTS`); it colors links, tiles and
    the lines in the charts.

    ``theme`` is ``"dark"``, ``"light"`` or ``"auto"``; with ``auto`` the
    browser decides via ``prefers-color-scheme``, and the charts are in the
    report twice - see :mod:`meteorscan.report.theme`.
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    base_theme, counterpart = resolve(theme, accent)
    themes = [base_theme] + ([counterpart] if counterpart is not None else [])

    def _chart(make, alt: str) -> str:
        """One ``<img>`` per palette.

        A raster image cannot follow a media query: with ``auto`` the same
        chart is therefore in the report twice, and the CSS hides the wrong
        one.  Measured, all charts together take 0.84 percent of the report
        - next to the recordings, the second set does not matter.
        """
        pieces = []
        for palette in themes:
            logo_data = make(palette)
            if not logo_data:
                return ""
            css_class = (f' class="only-{palette.name}"'
                      if counterpart is not None else "")
            pieces.append(f'<img{css_class} src="data:image/png;base64,'
                           f'{logo_data}" alt="{alt}">')
        return "".join(pieces)

    meteors = report.meteors
    per_hour = report.meteors_per_hour
    day_label = report.day.strftime(tr("%Y-%m-%d"))

    # Key figures
    rate = report.rate
    peak_hour = int(per_hour.argmax()) if per_hour.max() else None
    best = report.best
    gaps = 24.0 - report.observed_hours

    tiles = [_tile(tr("Meteors"), str(len(meteors)),
                   " ".join(_kind_chip(k, sum(1 for r in meteors if r.kind == k))
                            for k in report.kinds_present if k in METEOR_KINDS),
                   accent=True)]
    tiles.append(_tile(tr("Observing time"), f"{report.observed_hours:.1f}<em> h</em>",
                       tr("{gaps:.1f} h without reception", gaps=gaps)))
    tiles.append(_tile("Rate", f"{rate:.1f}<em> /h</em>" if rate is not None else "–",
                       tr("per observed hour")))
    if peak_hour is not None:
        tiles.append(_tile(tr("Most active hour"), f"{peak_hour:02d}<em> UTC</em>",
                           tr("{x} meteors", x=int(per_hour[peak_hour]))))
    if best is not None:
        tiles.append(_tile(tr("Strongest echo"), f"{best.snr_db:.1f}<em> dB</em>",
                           f"{best.utc.strftime('%H:%M:%S')} UTC · "
                           f"{best.duration:.2f} s"))
    if report.noise is not None:
        quiet, _ = report.noise.quietest
        loud, _ = report.noise.loudest
        tiles.append(_tile("Noise Floor",
                           f"{report.noise.median_db:.1f}<em> dBFS</em>",
                           tr("{x:.1f} dB between the quietest and the "
                              "loudest minute", x=loud - quiet)))
    rejected = report.rejected
    if rejected:
        tiles.append(_tile(tr("Rejected"), str(len(rejected)),
                           " ".join(_kind_chip(k, sum(1 for r in rejected
                                                      if r.kind == k))
                                    for k in report.kinds_present
                                    if k not in METEOR_KINDS)))

    parts: list[str] = []
    logo_source = (getattr(station, "logo", "") or "") if station else ""
    if logo_source:
        marks = [(pal, _logo_for(logo_source, pal)) for pal in themes]
        # If there is no light sibling image, both are the same address -
        # then one <img> is enough, instead of embedding the same image
        # twice.
        if len({d for _, d in marks}) == 1:
            marks = marks[:1]
    else:
        marks = []
    parts.append('<div class="wrap"><header>')
    for pal, logo_data in marks:
        if not logo_data:
            continue
        css_class = ("logo" if len(marks) == 1
                  else f"logo only-{pal.name}")
        parts.append(f'<img class="{css_class}" src="{logo_data}" alt="">')
    # The beacon is in the header because a measurement record has to say
    # what was being listened to.  Name from [station] beacon, frequency
    # from [radio]; which frequency applied to the *individual* event is
    # still in its metadata from meta.json - that is the evidence, this is
    # the headline. What is in the data takes precedence over the
    # configuration: the report should say what was *recorded*, not what is
    # currently set.  The two differ as soon as someone changes the beacon
    # and then generates an old day again.
    from_data = report.beacons
    configured = (beacon or (getattr(station, "beacon", "") or "")) if station \
        else beacon
    name = " + ".join(from_data) if from_data else configured
    heading_parts = [html.escape(str(name))] if name else []
    # The frequency is not stored per event in the database, only in the
    # configuration.  It may therefore be included only if both mean the
    # same beacon - otherwise there would be a number nobody vouches for.
    matches = (not from_data) or (len(from_data) == 1
                                and from_data[0] == configured)
    if signal_freq and matches:
        # Decimal mark as everywhere else in the report.
        heading_parts.append(decimal(f"{signal_freq / 1e6:.3f}") + " MHz")
    # A space, not a middle dot: "GRAVES 143.050 MHz" is *one* piece of
    # information, not two next to each other - and that is how it read
    # before the name came from the configuration.
    beacon_text = " ".join(heading_parts)
    parts.append(tr("<h1>Meteor-Scatter · Daily report<small>{day_label} "
                    "(UTC)", day_label=day_label)
                 + (f" · {beacon_text}" if beacon_text else "") + "</small></h1>")
    if station:
        block = _station_block(station)
        if block:
            parts.append(f'<div class="who">{block}</div>')
    parts.append("</header>")
    parts.append(f'<div class="tiles">{"".join(tiles)}</div>')

    if len(report.beacons) > 1:
        parts.append(
            tr("<p class=\"note\">This day contains events from <b>")
            + html.escape(tr(" and ").join(report.beacons))
            + tr("</b>. All figures above count them together – rate, "
                 "course of the day and class overview therefore say "
                 "nothing about a single beacon. Separate reports need "
                 "separate databases.</p>"))

    if report.archive_dir is None and report.rows:
        parts.append(tr("<p class=\"note\">Without an archive the observing "
                        "time is only estimated: it assumes uninterrupted "
                        "reception between the first and the last event. "
                        "With <code>--report-archive</code> it is "
                        "measured.</p>"))

    parts.append(tr("<h2>Course of the day</h2>"))
    parts.append("<figure>"
                 + _chart(lambda t: chart_hours(report, t), tr("Hourly counts"))
                 + tr("<figcaption>Bars: meteors counted per hour by "
                      "class. Below: the share of the hour during which "
                      "the receiver was running – where it is missing, a "
                      "low count is not a minimum of "
                      "activity.</figcaption></figure>"))

    colorgram = _chart(lambda t: chart_colorgram(report, colormap, t),
                          tr("Colorgramme"))
    if colorgram or report.rows:
        parts.append(tr("<h2>In context</h2>"))
    if colorgram:
        parts.append("<figure>" + colorgram
                     + tr("<figcaption>The whole month, this day outlined "
                          "in orange. Gray means: no receiver, not zero "
                          "meteors.</figcaption></figure>"))
    # A day without events has neither points nor classes to show.
    if report.rows:
        population = _chart(lambda t: chart_population(report, t),
                            tr("Duration against SNR"))
        parts.append('<div class="two" style="margin-top:16px">'
                     "<figure>" + population
                     + tr("<figcaption>Duration against signal strength – what "
                          "the day consists of.</figcaption></figure><div "
                          "class=\"panel\">{report}<p class=\"note\">The classes "
                          "come from a heuristic on duration, Doppler spread "
                          "and Doppler rate. It separates short from long "
                          "reliably, but does not get every single case "
                          "right.</p></div></div>", report=_kind_table(report)))

    noise_chart = _chart(lambda t: chart_noise(report, colormap, t),
                            tr("Noise floor of the day"))
    if noise_chart:
        hot = report.noise.hot_bins()
        caption = (tr("Top: the noise floor per minute, with the span "
                      "between the quietest and the loudest waterfall row "
                      "of the minute faint behind it – a wide band means a "
                      "restless environment, a narrow one means that the "
                      "receiver essentially hears itself. Bottom: the "
                      "broadband impulses. A jump dates a change of the "
                      "installation or the environment to the minute."))
        if hot:
            caption += (tr(" Conspicuous: ") + ", ".join(
                f"{freq:+.0f} Hz ({count}×)" for freq, count, _ in hot[:3])
                + tr(" – the strongest excess sits in the same bin again "
                     "and again, which points to an interference line."))
        parts.append("<h2>Noise Floor</h2>")
        parts.append("<figure>" + noise_chart
                     + tr("<figcaption>{caption} The figure is in dBFS and "
                          "comparable only with itself – as long as gain, "
                          "FFT length and antenna stay the "
                          "same.</figcaption></figure>", caption=caption))

    # Screenshots - shown by time.  If ``max_shots`` limits the number, the
    # SNR decides which ones stay; 0 shows all.
    shots = [r for r in meteors if r.shot is not None]
    total_shots = len(shots)
    missing = len(meteors) - total_shots
    if max_shots > 0 and total_shots > max_shots:
        shots = sorted(sorted(shots, key=lambda r: -r.snr_db)[:max_shots],
                       key=lambda r: r.utc)
    if shots or missing:
        parts.append(tr("<h2>Recordings</h2>"))
        notes = []
        if total_shots > len(shots):
            notes.append(tr("{shots} of {total_shots} recordings – the "
                            "strongest.", shots=len(shots),
                            total_shots=total_shots))
        if missing:
            notes.append(tr("No image was found for {missing} events – "
                            "either recording was off, or the folders are "
                            "no longer where the database says.",
                            missing=missing))
        if notes:
            parts.append(f'<p class="note">{" ".join(notes)}</p>')

        # Spatial views first, so that they can be counted - and so that a
        # missing archive is noticed beforehand and not in the middle of the
        # gallery.
        spatial: dict[int, str] = {}
        if (plot3d_min_snr > 0 or plot3d_min_ms > 0) \
                and report.archive_dir is not None:
            # Two triggers, combined as an or.  Strong enough *or* long
            # enough will do: a short strong echo is a ridge in space, a
            # long weak one a ridge with a Doppler course - both are worth
            # the cube, but neither meets both thresholds.
            #
            # Compared is the value printed on the card, not the full one.
            # An event with 15.9712 dB is shown as "16.0 dB"; without the
            # rounding it would get nothing at a threshold of 16.0, and
            # nobody could explain why.  The same goes for the duration at
            # "1.00 s".
            for row in shots:
                by_snr = (plot3d_min_snr > 0
                         and round(row.snr_db, 1) >= plot3d_min_snr)
                by_duration = (plot3d_min_ms > 0
                        and round(row.duration, 2) >= plot3d_min_ms / 1000.0)
                if not (by_snr or by_duration):
                    continue
                data = embed_plot3d(row, report.archive_dir)
                if data:
                    spatial[row.id] = data

        cards = []
        with_sound = 0
        for row in shots:
            mime, data = _embed_shot(row.shot, image_width)
            colour = _kind_var(row.kind)
            stamp = row.utc.strftime("%H%M%S")
            suffix = "jpg" if mime == "image/jpeg" else "png"
            name = (f"meteor_{report.day.isoformat()}_{stamp}"
                    f"_{row.id}.{suffix}")

            tools = [f'<button class="tool js-info" type="button" '
                     f'title="{tr("Show metadata")}" aria-label="{tr("Metadata")}">'
                     f'{ICON_INFO}</button>']
            track = ""
            tone = _embed_audio(row, audio_rate, audio_pad) if audio else None
            if tone:
                with_sound += 1
                tools.append(
                    f'<button class="tool js-play" type="button" '
                    f'title="{tr("Play recording")}" aria-label="{tr("Play")}">'
                    f'<span class="go">{ICON_PLAY}</span>'
                    f'<span class="stop">{ICON_STOP}</span></button>')
                track = ('<audio preload="none" '
                         f'src="data:audio/wav;base64,{tone}"></audio>')
                tools.append(
                    f'<a class="tool js-wav" href="#" '
                    f'data-name="{name.rsplit(".", 1)[0]}.wav" '
                    f'title="{tr("Download recording")}" '
                    f'aria-label="{tr("Download recording")}">{ICON_WAV}</a>')
            # The script sets the address from the image next to it -
            # otherwise every image would be in the file twice.
            tools.append(f'<a class="tool js-dl" href="#" data-name="{name}" '
                         f'title="{tr("Download image")}" '
                         f'aria-label="{tr("Download")}">{ICON_DOWN}</a>')
            # The spatial view is attached as a pure download: it is not
            # shown, only included.  Unlike the image next to it, it is
            # therefore really in the report only once - there is no <img>
            # from which the address could be taken.
            if row.id in spatial:
                tools.append(
                    f'<a class="tool" download="spatial_{name.rsplit(".", 1)[0]}'
                    f'.png" href="data:image/png;base64,{spatial[row.id]}" '
                    f'title="{tr("Download spatial view (PNG)")}" '
                    f'aria-label="{tr("Spatial view")}">{ICON_CUBE}</a>')

            # loading="lazy" postpones the decoding: with more than a
            # hundred recordings the browser would otherwise set up all
            # images at once.
            cards.append(
                f'<div class="shot">'
                f'<img loading="lazy" src="data:{mime};base64,{data}" alt="">'
                f'<div class="meta"><b>{row.utc.strftime("%H:%M:%S")} UTC</b> · '
                f'<span style="color:{colour}">'
                f'{kind_label(row.kind)}</span>'
                f'<span class="eid" title="{tr("Event number from events.db")}">'
                f'#{row.id}</span><br>'
                f"{row.snr_db:.1f} dB · {row.duration:.2f} s · "
                f"{row.peak_freq:+.1f} Hz · {row.doppler_slope:+.1f} Hz/s"
                '</div>'
                f'<div class="tools">{"".join(tools)}</div>'
                f'<div class="facts" hidden>{_facts_table(row)}</div>'
                f'{track}</div>')
        parts.append(f'<div class="gallery">{"".join(cards)}</div>')
        hint = [tr("Click an image for the large view – browse there with "
                   "‹ › or the arrow keys, close with X or Esc."),
                tr("The icons show the metadata, play the recording and "
                   "download it (WAV, as embedded) and download the image "
                   "(the embedded version, up to {image_width} px wide).",
                   image_width=image_width)]
        if audio and with_sound:
            hint.append(tr("The sound is trimmed to the event and "
                           "downsampled to {x} kHz.", x=audio_rate // 1000))
        if audio and with_sound < len(shots):
            hint.append(tr("For {x} of the events shown there is no WAV "
                           "file any more.", x=len(shots) - with_sound))
        if spatial:
            # The reader should know why *these* events have a cube -
            # otherwise the selection looks arbitrary, especially when a
            # weak long echo stands next to a strong short one.
            base_theme = []
            if plot3d_min_snr > 0:
                base_theme.append(tr("from {snr:.1f} dB", snr=plot3d_min_snr))
            if plot3d_min_ms > 0:
                base_theme.append(tr("from {x:.2f} s duration",
                                x=plot3d_min_ms / 1000.0))
            hint.append(tr("The cube on {spatial} events {x} downloads a "
                           "spatial view – it is contained in the report "
                           "but not displayed.", spatial=len(spatial),
                           x=tr(" or ").join(base_theme)))
        parts.append(f'<p class="lb-hint">{" ".join(hint)}</p>')

    if report.rows:
        parts.append(tr("<h2>All events</h2>"))
        parts.append(_event_table(report.rows))

    stamp = datetime.now(timezone.utc).strftime(tr("%Y-%m-%d %H:%M UTC"))
    parts.append(
        tr("<footer>Created {stamp} with Meteor-Scanner · {rows} events from "
           "{html}. The classification is a heuristic on duration, Doppler "
           "spread and Doppler rate; without ADS-B matching an \"aircraft\" "
           "is a guess, not a finding.</footer></div>", stamp=stamp,
           rows=len(report.rows), html=html.escape(str(report.db_path))))

    parts.append(lightbox_markup())
    parts.append(f"<script>{SCRIPT}</script>")

    title = f"Meteor-Scatter {report.day.isoformat()}"
    name = getattr(station, "name", "") if station else ""
    if name:
        title += f" · {name}"
    out.write_text(
        f"<!doctype html>\n<html lang=\"{language()}\">\n<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        + _favicon(icon)
        + f"<style>{stylesheet(theme, accent)}</style>\n</head>\n<body>\n"
        + "\n".join(parts) + "\n</body>\n</html>\n",
        encoding="utf-8")
    return out

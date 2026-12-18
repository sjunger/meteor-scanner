"""Tagesbericht als eigenstaendige HTML-Datei.

Alles steckt in dieser einen Datei: Diagramme und Screenshots sind als
Base64 eingebettet.  Der Bericht laesst sich damit verschieben, per Mail
anhaengen und archivieren, ohne dass Bilder verloren gehen.

Der Tag ist ein UTC-Tag.  Das ist keine Willkuer: die Meteorrate folgt der
Erdrotation gegen den Apex, und alle Vergleichsdaten (RMOB, IMO) rechnen in
UTC.  Ein lokaler Tageswechsel wuerde das Morgenmaximum zerschneiden.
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

#: Farben wie im Wasserfall, damit Bericht und Live-Bild zusammenpassen.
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
    #: Laufende Nummer aus ``events.db`` - damit laesst sich das Ereignis
    #: spaeter wiederfinden, etwa fuer ``--plot3d``.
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
    #: Frequenzausdehnung der Spur.  Steht in der Datenbank und wird fuer
    #: den Zuschnitt der raeumlichen Ansicht gebraucht - anders als
    #: ``meta.json`` ist sie immer da, auch wenn der Ereignisordner fehlt.
    f_min: float = 0.0
    f_max: float = 0.0
    #: Bake, auf die gehoert wurde.  Leer bei Ereignissen aus einer Zeit,
    #: als es die Spalte noch nicht gab - unbekannt, nicht geraten.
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
        """Der Aufzeichnungskopf, falls er noch neben dem Bild liegt.

        Die Datenbank kennt nur die ausgewerteten Kennzahlen; die
        Empfangsparameter (Abstimmung, FFT, Dezimation) stehen allein in
        ``meta.json``.  Fehlt die Datei, faellt der Bericht auf die
        Datenbankwerte zurueck.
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
    #: Anteil je Stunde, der aufgezeichnet wurde - 0 bis 1.
    coverage: np.ndarray
    #: Ganzer Monat fuer das Colorgramm, oder None.
    month: HourlyCounts | None = None
    #: Noise Floor dieses Tages, falls die Reihe mitgeschrieben wurde.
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
        """Meteore je *beobachteter* Stunde.

        Ohne diese Normierung sagt eine Tagessumme nichts, sobald der
        Empfaenger nicht durchgelaufen ist.
        """
        if self.observed_hours < 0.05:
            return None
        return len(self.meteors) / self.observed_hours

    @property
    def beacons(self) -> list[str]:
        """Baken, die an diesem Tag wirklich aufgenommen wurden.

        Leer, wenn die Datenbank aus einer Zeit vor der Spalte stammt -
        dann weiss der Bericht es nicht und nimmt, was konfiguriert ist.
        """
        return sorted({r.beacon for r in self.rows if r.beacon})

    @property
    def hourly_rate(self) -> np.ndarray:
        """Auf die Abdeckung normierte Stundenrate; NaN wo zu wenig Messzeit."""
        counts = self.meteors_per_hour.astype(float)
        rate = np.full(24, np.nan)
        usable = self.coverage > 0.2
        rate[usable] = counts[usable] / self.coverage[usable]
        return rate

    @property
    def best(self) -> EventRow | None:
        return max(self.meteors, key=lambda r: r.snr_db, default=None)


def _resolve(folder: str, db_path: Path) -> Path:
    """Ereignisordner finden, auch wenn der Bericht anderswo laeuft.

    In der Datenbank steht der Pfad so, wie er beim Aufzeichnen galt - meist
    relativ zum damaligen Arbeitsverzeichnis.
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
    """Der juengste Tag mit Ereignissen.

    Steht hier und nicht nur in :func:`collect`, weil sich manches vor dem
    Einsammeln entscheidet - etwa welcher Ausschnitt des Archivs fuer den
    Noise Floor durchzurechnen ist.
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
    """Ereignisse und Abdeckung eines Tages einsammeln."""
    path = Path(db_path)
    if day is None:
        day = newest_day(path)
    if not path.exists():
        raise FileNotFoundError(path)

    db = sqlite3.connect(path)

    # ``beacon`` gibt es erst seit der Bakenumstellung.  Eine aeltere
    # Datenbank hat die Spalte nicht - dann wird sie mit Leerstring
    # aufgefuellt, statt den Fehler zu schlucken und den Tag zu verlieren.
    spalten = {row[1] for row in db.execute("PRAGMA table_info(events)")}
    bake = "beacon" if "beacon" in spalten else "'' AS beacon"
    raw = db.execute(
        "SELECT utc, kind, peak_snr_db, duration, peak_freq, doppler_slope,"
        f" bandwidth_hz, n_frames, path, id, f_min, f_max, {bake} FROM events"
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
        # Ohne Archiv bleibt nur die Annahme, dass zwischen dem ersten und
        # dem letzten Ereignis durchgehend beobachtet wurde.  Das ist eine
        # Untergrenze der Messzeit und wird im Bericht so benannt.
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

    # Der Noise Floor steht in derselben Datei, aber erst seit es die Reihe
    # gibt - aeltere Datenbanken haben die Tabelle nicht, und der Bericht
    # laesst den Abschnitt dann einfach weg.
    from .noise import load as load_noise
    noise = load_noise(path).day(day)
    return DailyReport(day=day, rows=rows, coverage=coverage, month=month,
                       db_path=path, noise=None if noise.empty else noise,
                       archive_dir=Path(archive_dir) if archive_dir else None)


# ---------------------------------------------------------------- Diagramme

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
    """Gitterfarbe: ein Hauch heller oder dunkler als der Achsengrund.

    Als Deckkraft auf die Achsenflaeche gelegt, nicht als fester Wert -
    weisses Gitter auf weissem Grund waere unsichtbar.
    """
    return "#ffffff14" if theme.dark else "#00000014"


def _png(fig) -> str:
    import matplotlib.pyplot as plt
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def chart_hours(report: DailyReport, theme: Theme = DARK) -> str:
    """Stundenverlauf: Balken je Klasse, darunter die Abdeckung."""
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

    # Die Hochrechnung nur dort zeigen, wo wirklich Messzeit fehlt.  Ueber
    # vollen Stunden laege sie deckungsgleich auf den Balken und wuerde die
    # Grafik nur zukleistern.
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
    # Legende ueber die Achse legen, nicht hinein: an einem starken Tag
    # reichen die Balken sonst bis in die Beschriftung.
    legend = ax.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0, 1.0, 0.12),
                       mode="expand", borderaxespad=0.0, ncols=4,
                       fontsize=8, framealpha=0.0)
    for text in legend.get_texts():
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
    # Kein tight_layout: es vertraegt sich nicht mit dem festen hspace der
    # beiden gekoppelten Achsen.
    fig.subplots_adjust(left=0.075, right=0.985, top=0.925, bottom=0.12)
    return _png(fig)


def chart_noise(report: DailyReport, colormap: str = "sdr",
                theme: Theme = DARK) -> str | None:
    """Noise Floor des Tages, im Stil der uebrigen Diagramme."""
    if report.noise is None:
        return None
    from . import noise as noisereport
    return _png(noisereport.figure(report.noise, colormap=colormap,
                                   theme=theme))


def chart_population(report: DailyReport,
                     theme: Theme = DARK) -> str:
    """Dauer gegen SNR - zeigt, woraus der Tag besteht."""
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
    # Sekunden ausschreiben - die Zehnerpotenzschreibweise der Log-Achse
    # liest sich bei Werten um 0,3 s nur schlecht.
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    ax.xaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0, 2.0, 5.0)))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_xlabel(tr("Duration (s)"))
    ax.set_ylabel("SNR (dB)")
    ax.grid(color=_grid(theme), linewidth=0.6)
    ax.set_axisbelow(True)
    # Luft lassen, sonst legt sich die Legende auf die obersten Punkte.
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
    # Flacher als der eigenstaendige Export: der Bericht zeigt das
    # Colorgramm in voller Breite, da wuerde ein Monat sonst eine
    # Bildschirmhoehe fuellen.
    write_colorgram(buf, report.month, colormap=colormap, row_height=0.16,
                    highlight=report.day, fmt="png", dark=theme.dark,
                    accent=theme.accent,
                    title=tr("Colorgramme {stem} - {total} meteors", stem=stem,
                             total=report.month.total))
    return base64.b64encode(buf.getvalue()).decode()


# ------------------------------------------------------------------- Bilder

def _embed_shot(path: Path, width: int) -> tuple[str, str]:
    """Screenshot als JPEG einbetten.

    Es gibt bewusst nur *eine* Fassung je Bild: die Galerie zeigt sie klein,
    das Overlay dasselbe Datenobjekt gross.  Zwei Aufloesungen einzubetten
    wuerde den Bericht ohne Gewinn verdoppeln.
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
        # Rauschteppiche sind fuer JPEG teuer; 82 ist der Punkt, an dem die
        # Datei merklich kleiner wird, ohne dass die Spur leidet.
        im.save(buf, "JPEG", quality=82, optimize=True)
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode()


def _embed_audio(row: EventRow, rate: int = 8000,
                 pad: float = 1.5) -> str | None:
    """Aufnahme als WAV einbetten - beschnitten und heruntergetaktet.

    Der Recorder legt das Basisband auf einen 800-Hz-Ton und filtert bei
    1,5 kHz; oberhalb von 8 kHz Abtastrate steht dort nichts mehr, was zu
    hoeren waere.  Zusammen mit dem Beschnitt auf das Ereignis plus ``pad``
    Sekunden Vor- und Nachlauf schrumpft eine Aufnahme von rund 250 kB auf
    etwa 60 kB.  Erst damit bleibt ein Bericht mit 60 Aufnahmen tragbar -
    ungekuerzt waeren allein die Toene ueber 20 MB.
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

    # Die Aufzeichnung hat Vorlauf: ``iq_t0`` ist der Beginn des Puffers,
    # ``t_start`` der Beginn des Ereignisses.  Ohne den Bezug bleibt die
    # ganze Aufnahme stehen - lieber zu lang als am Signal vorbei.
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
    """Raeumliche Ansicht eines Ereignisses als base64-PNG - oder ``None``.

    Wird im Bericht nicht gezeigt, sondern nur zum Herunterladen mitgegeben.
    Die Daten stehen allein im Spektrogramm-Archiv; ohne Archiv, ausserhalb
    des aufgezeichneten Zeitraums oder bei einem Fehler gibt es sie eben
    nicht, und die Karte bekommt dann kein Symbol - das ist ehrlicher, als
    einen toten Knopf anzubieten.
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
    # Nicht ueber _png: eine 3D-Achse braucht denselben engen Beschnitt wie
    # bei --plot3d, sonst steht der Titel am Bildrand und ringsum bleibt
    # Leerraum.  Die uebrigen Diagramme des Berichts haben ihn nicht noetig.
    import matplotlib.pyplot as plt
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def _facts(row: EventRow) -> list[tuple[str, str]]:
    """Was ueber ein Ereignis bekannt ist, in Lesereihenfolge."""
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


#: Strichzeichnungen statt Emoji: sie erben die Textfarbe, bleiben beim
#: Drucken sauber und sehen auf jedem System gleich aus.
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
#: Tonspur mit Pfeil: unterscheidet den Ton-Download vom Bild-Download.
ICON_WAV = ('<svg viewBox="0 0 20 20" aria-hidden="true">'
            '<path d="M3 8.6v2.8M5.6 6.4v7.2M8.2 4.6v10.8M10.8 7.4v5.2"/>'
            '<path d="M15.2 4.2v8"/><path d="M12.8 9.8l2.4 2.4 2.4-2.4"/>'
            '<path d="M12.6 15.6h5.2"/></svg>')
#: Wuerfel in Schraegsicht - dieselbe Blickrichtung wie im Bild dahinter.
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


#: Kantenlaengen des Favicons.  Beide werden einzeln gezeichnet, nicht aus
#: einer grossen Fassung heruntergerechnet: :mod:`meteorscan.ui.icon` zieht
#: den weissgluehenden Kopf unterhalb von 64 Pixeln groesser, weil er sonst
#: beim Verkleinern zu mattem Grau verwaescht.  Ueberliesse man das dem
#: Browser, faende genau diese Korrektur nicht statt.
FAVICON_SIZES = (16, 32)


def _favicon(source: str | Path = "") -> str:
    """Das Programmicon als eingebettete ``<link>``-Zeilen.

    Dasselbe Icon wie im Dock und im Fenster - gezeichnet, nicht
    mitgeliefert, und mit derselben Farbtabelle wie dort ("sdr"), damit der
    Reiter im Browser aussieht wie das Programm daneben.  Gemessen kosten
    beide Groessen zusammen 2,7 kB base64.
    """
    from ..ui.icon import pixels

    # Ein Pfad, der ins Leere zeigt, darf den Bericht nicht kosten - dann
    # wird der Meteor gezeichnet, so wie ohne eigenes Icon auch.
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
    """Logo zur Palette - mit hellem Geschwisterbild, falls es eines gibt.

    Liegt neben ``logo.png`` eine Datei ``logo-light.png``, nimmt die helle
    Palette diese.  Das mitgelieferte Standardlogo bringt sie mit
    (:func:`meteorscan.ui.logo.write_pair`); wer ein eigenes benutzt, kann
    nach derselben Regel nachziehen.

    Eine Fassung fuer beide Gruende gibt es nicht: die Schriftfarbe des
    dunklen Berichts kommt auf Weiss auf 1,23:1, und das beste
    Kompromissgrau auf nur 3,98:1 gegen beide.  Fehlt das Geschwisterbild,
    bleibt es beim einen Logo - das ist dann die Entscheidung des
    Betreibers, nicht ein stiller Fehler.
    """
    file = Path(path)
    if not theme.dark:
        hell = file.with_name(f"{file.stem}-light{file.suffix}")
        if hell.is_file():
            file = hell
    return _logo(file)


# --------------------------------------------------------------------- HTML

def stylesheet(mode: str = "dark", accent: str = "orange") -> str:
    """Das Stilblatt zur Betriebsart - Palette plus Vorlage.

    Die Vorlage ist immer dieselbe; sie kennt nur Variablennamen.  Bei
    ``auto`` steht die dunkle Palette auf ``:root`` und die helle unter
    ``prefers-color-scheme: light`` - ein Browser ohne Vorliebe bekommt
    damit den Bericht so, wie er immer war.
    """
    grund, gegen = resolve(mode, accent)
    schema = ("light dark" if gegen is not None
              else ("dark" if grund.dark else "light"))
    bloecke = [f":root {{ color-scheme: {schema}; {grund.css_vars()} }}"]
    if gegen is not None:
        # Reihenfolge ist hier alles: beide Regeln haben dieselbe
        # Spezifitaet, es gewinnt also die spaetere.  Stuende die
        # Grundregel *hinter* der Medienabfrage, blieben die Diagramme der
        # Gegenpalette immer verborgen - und zwar in beiden Schemata.
        bloecke.append(f".only-{gegen.name} {{ display: none; }}")
        bloecke.append(f"@media (prefers-color-scheme: "
                       f"{'light' if gegen.name == 'light' else 'dark'}) "
                       f"{{ :root {{ {gegen.css_vars()} }} "
                       f".only-{grund.name} {{ display: none; }} "
                       f".only-{gegen.name} {{ display: block; }} }}")
    return "\n".join(bloecke) + "\n" + CSS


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
/* Sobald die Metadaten offen sind, muss das Bild Platz machen - sonst
   schiebt die Tabelle den Rest aus dem Fenster. */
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
    """Geruest der Grossansicht; die Weboberflaeche nutzt dasselbe."""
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


#: Grossansicht und Werkzeuge.  Das Overlay zeigt genau dasselbe
#: Datenobjekt wie die Kachel - es wird nichts nachgeladen und nichts
#: doppelt eingebettet.  Auch der Download-Link bekommt seine Adresse erst
#: hier zugewiesen: stuende sie im HTML, laege jedes Bild zweimal in der
#: Datei.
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
    // Wie beim Bild: die Adresse kommt aus dem <audio> daneben, damit der
    // Ton nicht ein zweites Mal in der Datei steht.
    var wav = shot.querySelector('.js-wav');
    if (wav && track) {
      wav.href = track.getAttribute('src');
      wav.setAttribute('download', wav.getAttribute('data-name'));
    }

    shot.addEventListener('click', function (e) {
      // Klick auf ein Werkzeug oeffnet nicht die Grossansicht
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
  // Der Download traegt seine eigene Adresse - nur nicht schliessen
  lbDown.addEventListener('click', function (e) { e.stopPropagation(); });
  lbWav.addEventListener('click', function (e) { e.stopPropagation(); });

  // Klick daneben schliesst, Klick auf Bild, Text oder Werkzeug nicht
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
    """Klassenfarbe als CSS-Variable statt als fester Wert.

    Im HTML darf keine Farbe eingebrannt werden: bei ``theme = "auto"``
    entscheidet erst der Browser, welche Palette gilt.  Der Rueckfall
    ``--text`` faengt eine Klasse ab, die die Palette nicht kennt.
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
        ort = (f"{abs(lat):.2f}°{'N' if lat >= 0 else 'S'} "
               f"{abs(lon):.2f}°{tr('E') if lon >= 0 else 'W'}")
        # Die Hoehe haengt an der Koordinatenzeile, statt eine eigene zu
        # bekommen: allein stehend waere "40 m" keine Ortsangabe, und der
        # Kopf soll nicht wegen einer Nebensache um eine Zeile wachsen.
        if alt is not None:
            ort += f" · {alt:.0f} m"
        lines.append(ort)
    if url:
        safe = html.escape(url)
        href = safe if "://" in safe else f"https://{safe}"
        lines.append(f'<a href="{href}">{safe}</a>')
    return "<br>".join(lines)


def _kind_table(report: DailyReport) -> str:
    """Woraus der Tag besteht - eine Zeile je Klasse."""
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
    """Bericht schreiben und den Pfad zurückgeben.

    ``audio=False`` laesst die Toene weg; der Bericht wird dann rund um die
    Haelfte kleiner, verliert aber die Abhoermoeglichkeit.

    ``max_shots`` deckelt die Galerie auf die staerksten N Ereignisse; 0 -
    die Vorgabe - zeigt alle.  Jede Aufnahme kostet Bild und Ton, gemessen
    rund 180 kB, ein Tag mit 143 Meteoren also etwa 26 MB.

    ``plot3d_min_snr`` und ``plot3d_min_ms`` geben starken *oder* langen
    Ereignissen zusaetzlich eine raeumliche Ansicht zum Herunterladen mit -
    gezeigt wird sie nicht.  Die beiden Schwellen sind ein Oder: eine reicht.
    Sie kostet rund 180 kB je Ereignis und braucht das Spektrogramm-Archiv;
    0 schaltet die jeweilige Schwelle ab, 0 bei beiden die Ansichten ganz.

    ``icon`` ist der Pfad aus ``[ui] icon``; leer heisst, dass der Meteor
    gezeichnet wird.  Er landet als Favicon im Kopf - siehe :func:`_favicon`.

    ``beacon`` und ``signal_freq`` beschriften den Kopf.  Ohne sie greift
    ``station.beacon``; ist auch das leer, bleibt die Zeile ohne Bake -
    besser als ein erfundener Name.

    ``accent`` waehlt die Kontrastfarbe (:data:`~meteorscan.report.theme.ACCENTS`);
    sie faerbt Verweise, Kacheln und die Linien in den Diagrammen.

    ``theme`` ist ``"dark"``, ``"light"`` oder ``"auto"``; bei ``auto``
    entscheidet der Browser ueber ``prefers-color-scheme``, und die
    Diagramme stecken doppelt im Bericht - siehe :mod:`meteorscan.report.theme`.
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    grund, gegen = resolve(theme, accent)
    paletten = [grund] + ([gegen] if gegen is not None else [])

    def _diagramm(macher, alt: str) -> str:
        """Ein ``<img>`` je Palette.

        Ein Rasterbild kann keiner Medienabfrage folgen: bei ``auto``
        steckt dasselbe Diagramm deshalb zweimal im Bericht, und das CSS
        blendet das falsche aus.  Gemessen kosten alle Diagramme zusammen
        0,84 Prozent des Berichts - der Doppelsatz faellt neben den
        Aufnahmen nicht ins Gewicht.
        """
        stuecke = []
        for palette in paletten:
            daten = macher(palette)
            if not daten:
                return ""
            klasse = (f' class="only-{palette.name}"'
                      if gegen is not None else "")
            stuecke.append(f'<img{klasse} src="data:image/png;base64,'
                           f'{daten}" alt="{alt}">')
        return "".join(stuecke)

    meteors = report.meteors
    per_hour = report.meteors_per_hour
    day_label = report.day.strftime(tr("%Y-%m-%d"))

    # Kennzahlen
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
    tiles.append(_tile("Rate", f"{rate:.1f}<em> /h</em>" if rate else "–",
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
    quelle = (getattr(station, "logo", "") or "") if station else ""
    if quelle:
        marken = [(pal, _logo_for(quelle, pal)) for pal in paletten]
        # Gibt es kein helles Geschwisterbild, ist beides dieselbe Adresse -
        # dann reicht ein <img>, statt dasselbe Bild doppelt einzubetten.
        if len({d for _, d in marken}) == 1:
            marken = marken[:1]
    else:
        marken = []
    parts.append('<div class="wrap"><header>')
    for pal, daten in marken:
        if not daten:
            continue
        klasse = ("logo" if len(marken) == 1
                  else f"logo only-{pal.name}")
        parts.append(f'<img class="{klasse}" src="{daten}" alt="">')
    # Die Bake steht im Kopf, weil ein Messprotokoll sagen muss, worauf
    # gehoert wurde.  Name aus [station] beacon, Frequenz aus [radio];
    # welche Frequenz beim *einzelnen* Ereignis galt, steht weiterhin in
    # dessen Metadaten aus meta.json - die sind der Beleg, das hier ist
    # die Ueberschrift.
    # Was in den Daten steht, sticht die Konfiguration: der Bericht soll
    # sagen, worauf *aufgenommen* wurde, nicht worauf gerade eingestellt
    # ist.  Beides faellt auseinander, sobald jemand die Bake wechselt und
    # danach einen alten Tag noch einmal erzeugt.
    aus_daten = report.beacons
    gestellt = (beacon or (getattr(station, "beacon", "") or "")) if station \
        else beacon
    name = " + ".join(aus_daten) if aus_daten else gestellt
    teile = [html.escape(str(name))] if name else []
    # Die Frequenz steht nicht je Ereignis in der Datenbank, sondern nur in
    # der Konfiguration.  Sie darf darum nur mit, wenn beide dieselbe Bake
    # meinen - sonst stuende eine Zahl da, fuer die niemand geradesteht.
    passt = (not aus_daten) or (len(aus_daten) == 1
                                and aus_daten[0] == gestellt)
    if signal_freq and passt:
        # Dezimalkomma, wie sonst auch im Bericht.
        teile.append(decimal(f"{signal_freq / 1e6:.3f}") + " MHz")
    # Leerzeichen, nicht Mittelpunkt: "GRAVES 143,050 MHz" ist *eine*
    # Angabe, nicht zwei nebeneinander - und so stand es dort auch, bevor
    # der Name aus der Konfiguration kam.
    bake = " ".join(teile)
    parts.append(tr("<h1>Meteor-Scatter · Daily report<small>{day_label} "
                    "(UTC)", day_label=day_label)
                 + (f" · {bake}" if bake else "") + "</small></h1>")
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

    if report.archive_dir is None:
        parts.append(tr("<p class=\"note\">Without an archive the observing "
                        "time is only estimated: it assumes uninterrupted "
                        "reception between the first and the last event. "
                        "With <code>--report-archive</code> it is "
                        "measured.</p>"))

    parts.append(tr("<h2>Course of the day</h2>"))
    parts.append("<figure>"
                 + _diagramm(lambda t: chart_hours(report, t), tr("Hourly counts"))
                 + tr("<figcaption>Bars: meteors counted per hour by "
                      "class. Below: the share of the hour during which "
                      "the receiver was running – where it is missing, a "
                      "low count is not a minimum of "
                      "activity.</figcaption></figure>"))

    colorgram = _diagramm(lambda t: chart_colorgram(report, colormap, t),
                          tr("Colorgramme"))
    population = _diagramm(lambda t: chart_population(report, t),
                           tr("Duration against SNR"))
    parts.append(tr("<h2>In context</h2>"))
    if colorgram:
        parts.append("<figure>" + colorgram
                     + tr("<figcaption>The whole month, this day outlined "
                          "in orange. Gray means: no receiver, not zero "
                          "meteors.</figcaption></figure>"))
    parts.append('<div class="two" style="margin-top:16px">'
                 "<figure>" + population
                 + tr("<figcaption>Duration against signal strength – what "
                      "the day consists of.</figcaption></figure><div "
                      "class=\"panel\">{report}<p class=\"note\">The classes "
                      "come from a heuristic on duration, Doppler spread "
                      "and Doppler rate. It separates short from long "
                      "reliably, but does not get every single case "
                      "right.</p></div></div>", report=_kind_table(report)))

    noise_chart = _diagramm(lambda t: chart_noise(report, colormap, t),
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

    # Screenshots - nach Zeit zeigen.  Deckelt ``max_shots`` die Zahl, dann
    # entscheidet der SNR, wer bleibt; 0 zeigt alle.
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

        # Raeumliche Ansichten vorab, damit sich zaehlen laesst, wie viele es
        # geworden sind - und damit ein fehlendes Archiv nicht mitten in der
        # Galerie auffaellt, sondern vorher.
        spatial: dict[int, str] = {}
        if (plot3d_min_snr > 0 or plot3d_min_ms > 0) \
                and report.archive_dir is not None:
            # Zwei Ausloeser, verknuepft als Oder.  Stark genug *oder* lang
            # genug reicht: ein kurzes starkes Echo ist raeumlich ein Grat,
            # ein langes schwaches ein Grat mit Doppler-Verlauf - beide sind
            # den Wuerfel wert, aber keines erfuellt beide Schwellen.
            #
            # Verglichen wird jeweils der Wert, der auf der Karte steht,
            # nicht der volle.  Ein Ereignis mit 15.9712 dB wird als
            # "16.0 dB" ausgewiesen; ohne das Runden bekaeme es bei einer
            # Schwelle von 16.0 nichts, und niemand koennte sich erklaeren,
            # warum.  Fuer die Dauer gilt dasselbe bei "1.00 s".
            for row in shots:
                stark = (plot3d_min_snr > 0
                         and round(row.snr_db, 1) >= plot3d_min_snr)
                lang = (plot3d_min_ms > 0
                        and round(row.duration, 2) >= plot3d_min_ms / 1000.0)
                if not (stark or lang):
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
            # Die Adresse setzt das Skript aus dem Bild daneben - sonst
            # stuende jedes Bild zweimal in der Datei.
            tools.append(f'<a class="tool js-dl" href="#" data-name="{name}" '
                         f'title="{tr("Download image")}" '
                         f'aria-label="{tr("Download")}">{ICON_DOWN}</a>')
            # Die raeumliche Ansicht haengt als reiner Download daran: sie
            # wird nicht gezeigt, sondern nur mitgegeben.  Anders als beim
            # Bild daneben steht sie deshalb wirklich nur einmal im Bericht -
            # es gibt kein <img>, aus dem sich die Adresse holen liesse.
            if row.id in spatial:
                tools.append(
                    f'<a class="tool" download="spatial_{name.rsplit(".", 1)[0]}'
                    f'.png" href="data:image/png;base64,{spatial[row.id]}" '
                    f'title="{tr("Download spatial view (PNG)")}" '
                    f'aria-label="{tr("Spatial view")}">{ICON_CUBE}</a>')

            # loading="lazy" verschiebt das Dekodieren: bei ueber hundert
            # Aufnahmen baut der Browser sonst alle Bilder auf einmal auf.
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
            # Der Leser soll wissen, warum *diese* Ereignisse einen Wuerfel
            # haben - sonst wirkt die Auswahl willkuerlich, gerade wenn ein
            # schwaches langes Echo neben einem starken kurzen steht.
            grund = []
            if plot3d_min_snr > 0:
                grund.append(tr("from {snr:.1f} dB", snr=plot3d_min_snr))
            if plot3d_min_ms > 0:
                grund.append(tr("from {x:.2f} s duration",
                                x=plot3d_min_ms / 1000.0))
            hint.append(tr("The cube on {spatial} events {x} downloads a "
                           "spatial view – it is contained in the report "
                           "but not displayed.", spatial=len(spatial),
                           x=tr(" or ").join(grund)))
        parts.append(f'<p class="lb-hint">{" ".join(hint)}</p>')

    if report.rows:
        parts.append(tr("<h2>All events</h2>"))
        parts.append(_event_table(report.rows))

    stamp = datetime.now(timezone.utc).strftime(tr("%Y-%m-%d %H:%M UTC"))
    parts.append(
        tr("<footer>Created {stamp} with meteorscan · {rows} events from "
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

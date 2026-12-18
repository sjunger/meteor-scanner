"""Auswertung der Noise-Floor-Langzeitreihe.

Drei Fragen beantwortet die Reihe, die sich aus Ereignissen allein nicht
beantworten lassen:

* **Driftet die Anlage?**  Ein ueber Wochen steigender Noise Floor bedeutet
  Empfindlichkeitsverlust - Wasser im Kabel, ein sterbender Vorverstaerker,
  ein neuer Stoerer in der Nachbarschaft.  Die Zaehlrate sinkt dabei, ohne
  dass am Himmel etwas passiert waere.
* **Wann ist es ruhig?**  Der Tagesgang zeigt, welche Stunden von
  hausgemachtem Rauschen belastet sind.
* **Was war in dieser Nacht los?**  Ein Sprung im Verlauf datiert einen
  Ausfall auf die Minute genau.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np


@dataclass
class NoiseSeries:
    """Die Reihe als Spaltenvektoren - so, wie sie gezeichnet wird."""
    t: np.ndarray            # Unix-Zeit, Anfang des Abschnitts
    floor_db: np.ndarray
    quiet_db: np.ndarray
    loud_db: np.ndarray
    impulses: np.ndarray
    line_db: np.ndarray
    line_hz: np.ndarray
    bins: np.ndarray
    rows: np.ndarray
    gain: np.ndarray         # NaN, wo nichts hinterlegt ist
    interval: float = 60.0

    def __len__(self) -> int:
        return len(self.t)

    @property
    def empty(self) -> bool:
        return len(self.t) == 0

    @property
    def hours(self) -> float:
        """Tatsaechlich gemessene Zeit, nicht die Spanne."""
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

    # -- Kennzahlen -------------------------------------------------------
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
        """Steigung des Noise Floor in dB je Tag - ueber die Tagesmediane.

        Nicht ueber die Minutenwerte: ein einziger gestoerter Nachmittag
        bringt tausend Punkte mit, eine ruhige Nacht ebenso viele, und die
        Gerade folgt dann dem, was laenger gemessen wurde statt dem, was sich
        veraendert hat.  Der Median je Tag gibt jedem Tag dasselbe Gewicht und
        ueberlebt einen Ausfall am Nachmittag unbeschadet.
        """
        days, grid = self.grid()
        if len(days) < 3:
            return 0.0
        import warnings
        with warnings.catch_warnings():
            # Ein Tag ohne Messzeit ist eine ganze NaN-Zeile; nanmedian warnt
            # darueber, und die Warnung ist hier die Antwort, nicht das
            # Problem - der Tag faellt gleich danach heraus.
            warnings.simplefilter("ignore", RuntimeWarning)
            daily = np.nanmedian(grid, axis=1)
        good = np.isfinite(daily)
        if good.sum() < 3:
            return 0.0
        index = np.arange(len(days), dtype=float)[good]
        return float(np.polyfit(index, daily[good], 1)[0])

    def gain_changes(self) -> list[tuple[datetime, float, float]]:
        """Wo sich die Verstaerkung geaendert hat.

        An diesen Stellen ist ein Sprung im Noise Floor ein Geraetewechsel
        und keine Aussage ueber die Stoerlage - ohne diese Warnung liest man
        ihn als Drift.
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
        """Frequenzen, die auffaellig oft die staerkste Ueberhoehung stellen.

        ``line_db`` allein taugt als Stoerungsanzeige nicht: das Maximum
        ueber achthundert Frequenzbins liegt auch bei reinem Rauschen rund
        3 dB ueber dem Noise Floor, und ueber das vorhandene Archiv
        gemessen war seine Verteilung eine glatte Glocke genau dort - eine
        feste dB-Schwelle haette also Rauschen als Stoerlinie gemeldet.

        Was eine Stoerlinie von Rauschen trennt, ist nicht die Hoehe, sondern
        die Ortstreue: sie steht immer im selben Bin.  Ueber viele Abschnitte
        gezaehlt ist das Maximum eines rauschenden Bandes gleichverteilt, also
        poissonverteilt mit ``lambda = Abschnitte / Bins``; ein Bin, der
        deutlich darueber liegt, hat einen Grund.  Am eigenen Archiv (1333
        Abschnitte, 819 Bins, lambda = 1.6) kam der haeufigste Bin auf 7
        Treffer bei einer Schwelle von 9.7 - richtig erkanntes Nichts.
        """
        if len(self) < 30:
            return []
        bins = float(np.median(self.bins))
        # NaN heisst: Reihe aus einer Fassung, die die Bin-Zahl noch nicht
        # mitschrieb.  Ohne sie laesst sich nicht sagen, wie oft ein Bin rein
        # zufaellig das Maximum stellen darf - dann lieber nichts melden als
        # zu raten.  ``not (bins >= 2)`` faengt NaN mit ab; ``bins < 2``
        # allein waere bei NaN falsch.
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
        """Median und Streubreite je Stunde des Tages, ueber alle Tage."""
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
        """Tage x 24 Stunden, Zellwert = Median des Noise Floor.

        Dieselbe Anordnung wie das Colorgramm der Ereignisse - beide
        uebereinander gelegt zeigen, ob eine schwache Nacht am Himmel lag
        oder am Empfaenger.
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


#: Spalten der Reihe, in der Reihenfolge der Felder von :class:`NoiseSeries`.
COLUMNS = ("t", "floor_db", "quiet_db", "loud_db", "impulses", "line_db",
           "line_hz", "bins", "rows", "gain")


def load(db_path: str | Path, interval: float = 60.0) -> NoiseSeries:
    """Die Reihe aus der Ereignisdatenbank lesen.

    Fehlende Spalten werden mit NULL aufgefuellt statt die Abfrage scheitern
    zu lassen.  Eine Datenbank aus einer aelteren Fassung soll ihre Reihe
    behalten - sie ist das eine, was sich nicht wiederholen laesst.  Der erste
    Entwurf fing den Schemafehler ab und lieferte eine *leere* Reihe: eine
    Datenbank mit 1341 Abschnitten sah dann aus, als sei nie gemessen worden,
    und der Tagesbericht liess den Abschnitt kommentarlos weg.
    """
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(path)
    db = sqlite3.connect(path)
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(noise)")}
        if not have:
            rows = []                 # Tabelle gibt es noch nicht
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
    """Welche Abschnitte diese Archivdatei liefern wird - ohne sie zu lesen.

    Gelesen wird nur die Zeitstempelspalte; die Leistungswerte bleiben
    unangetastet.  Gemessen kostet das 8 ms statt 18 ms fuer eine Stunde -
    und beantwortet die Frage, ob eine Datei schon erfasst ist, *genau* statt
    ungefaehr.

    Der erste Entwurf schaetzte stattdessen aus Anfang und Ende, wie viele
    Abschnitte zu erwarten seien, und liess 2 Prozent Fehlbetrag durchgehen.
    Das ging an echten Aussetzern vorbei: zwei Stunden mit Luecken galten nie
    als erfasst und wurden bei jedem Tagesbericht neu gerechnet.  Hier gilt
    dieselbe Regel wie beim Schreiben - ein Abschnitt zaehlt, wenn er genug
    Zeilen hat -, und damit stimmen Erwartung und Ergebnis ueberein.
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
    """Zeitraster, das bereits in der Reihe steht."""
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
    """Die Reihe nachtraeglich aus dem Spektrogramm-Archiv gewinnen.

    Wer das Archiv schon hat, muss auf die Reihe nicht warten: dieselbe
    Rechnung laeuft ueber gespeicherte Zeilen genauso.  Das Zeitraster ist
    fest, also ergaenzt der Lauf fehlende Abschnitte und ueberschreibt
    vorhandene mit demselben Wert - er laesst sich beliebig wiederholen.

    ``t0``/``t1`` grenzen den Zeitraum ein; ``refresh`` rechnet auch das neu,
    was schon in der Reihe steht.  Sonst wird uebersprungen, was bereits
    vollstaendig erfasst ist - ohne das kostete jeder Tagesbericht den
    Durchlauf durch das ganze Archiv, obwohl sich nur die letzte Stunde
    geaendert hat.

    Ein Vorbehalt bleibt: das Archiv speichert in Schritten von 0.5 dB.  Ueber
    siebenhundert Zeilen gemittelt verschwindet das im Dither, aber der
    Rueckweg ist trotzdem der gruendere - im laufenden Betrieb steht die
    volle Aufloesung zur Verfuegung.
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
        # Zeile fuer Zeile durch dieselbe Aufnahme wie im Betrieb.  Der
        # Bandmedian liesse sich fuer die ganze Datei in einem Rutsch
        # rechnen, aber zwei Wege zu derselben Zahl sind zwei Gelegenheiten,
        # verschiedene Zahlen zu bekommen - und die Reihe soll sich nicht
        # ansehen lassen, aus welcher Quelle ein Punkt stammt.
        for i in range(len(times)):
            log.feed(float(times[i]), power[i])
        log.close()
        written += log.written
        seconds += reader.duration
        if progress is not None:
            progress(path, reader.rows, log.written,
                     log.last.floor_db if log.last else float("nan"))
    return written, seconds



# ---------------------------------------------------------------- Diagramm

from ..i18n import tr
from .theme import DARK, LIGHT, Theme

ACCENT = DARK.accent
GREY = DARK.muted
PAPER = DARK.surface
INK = DARK.bg


def _gaps(series: NoiseSeries, factor: float = 2.5):
    """Zeitachse mit Luecken - und zwar als Luecken.

    Ohne das zieht matplotlib eine Gerade ueber eine Nacht ohne Empfaenger
    und suggeriert einen sanften Uebergang, wo in Wahrheit nichts gemessen
    wurde.  Eingefuegt wird ein NaN, das die Linie unterbricht.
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
    """Unix-Sekunden in matplotlib-Datumszahlen (UTC)."""
    import matplotlib.dates as mdates
    return mdates.date2num([datetime.fromtimestamp(float(x), tz=timezone.utc)
                            for x in t])


def figure(series: NoiseSeries, title: str = "", colormap: str = "sdr",
           dark: bool = True, theme: "Theme | None" = None):
    """Das Diagramm als ``Figure``.

    Oben der Verlauf, darunter die Impulsrate - beide auf derselben
    Zeitachse, damit sich ein Sprung im Noise Floor sofort einem Stoergeschehen
    zuordnen laesst.  Ab zwei Tagen kommt ein Raster Tage x Stunden dazu; erst
    darin wird ein Tagesgang von einem einmaligen Ereignis unterscheidbar.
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
    # Die Farben kommen aus der gemeinsamen Palette, nicht aus eigenen
    # Werten: sonst wanderte das Noise-Diagramm im Bericht neben den
    # anderen aus der Reihe, sobald jemand an einer der beiden dreht.
    # ``theme`` kommt aus dem Bericht und traegt dessen Akzentfarbe mit;
    # der eigenstaendige Aufruf (--noise) kennt nur hell oder dunkel.
    if theme is None:
        theme = DARK if dark else LIGHT
    dark = theme.dark
    paper, ink, grey = theme.surface, theme.bg, theme.muted
    kante = theme.line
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
            spine.set_color(kante)
        a.tick_params(colors=grey, labelsize=8)
        a.xaxis.label.set_color(grey)
        a.yaxis.label.set_color(grey)
        a.title.set_color(grey)

    # -- Verlauf ----------------------------------------------------------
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

    # Ueber die Achse gelegt, nicht hinein: die Kurve nutzt den oberen Rand,
    # und eine Legende dort verdeckt genau die Spitzen, die interessieren.
    legend = ax.legend(loc="lower left", bbox_to_anchor=(0.0, 1.0, 1.0, 0.1),
                       mode="expand", borderaxespad=0.0, ncols=2,
                       fontsize=7.5, framealpha=0.0)
    for text in legend.get_texts():
        text.set_color(grey)

    # -- Impulse ----------------------------------------------------------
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

    # -- Raster Tage x Stunden --------------------------------------------
    if wide:
        # Das untere Ende der Wasserfalltabelle ist schwarz - und eine
        # schwarze Zelle "sehr ruhig" ist von der grauen Zelle "nicht
        # gemessen" nicht zu unterscheiden.  Also den dunkelsten Teil der
        # Tabelle weglassen und die Skala auf die tatsaechliche Spanne
        # legen: ein Tag mit 1 dB Hub soll dieselbe Farbspreizung bekommen
        # wie eine Woche mit 8 dB.
        cmap = ListedColormap(colormaps.lut(colormap)[48:] / 255.0)
        cmap = cmap.with_extremes(bad="#4a4a52")
        masked = np.ma.masked_invalid(grid)
        finite = grid[np.isfinite(grid)]
        lo, hi = (np.percentile(finite, [2, 98]) if len(finite) > 4
                  else (np.nanmin(grid), np.nanmax(grid)))
        if hi - lo < 0.5:               # ein sehr ruhiger Zeitraum
            lo, hi = lo - 0.25, hi + 0.25
        image = heat.imshow(masked, aspect="auto", cmap=cmap,
                            vmin=lo, vmax=hi, interpolation="nearest",
                            extent=[0, 24, len(days), 0])
        heat.set_xticks(np.arange(0, 25, 3))
        heat.set_xlabel(tr("Hour (UTC)"))
        # Ueber Monate wird aus jeder Zeile eine Beschriftung, und die
        # liegen dann uebereinander.  Hoechstens rund 16 stehen lassen.
        every = max(1, int(np.ceil(len(days) / 16)))
        heat.set_yticks(np.arange(0, len(days), every) + 0.5)
        heat.set_yticklabels([d.strftime(tr("%d %b")) for d in days[::every]],
                             fontsize=7)
        heat.grid(color="#ffffff20", linewidth=0.4)
        bar = fig.colorbar(image, ax=heat, pad=0.02)
        bar.set_label("Noise Floor [dBFS]", color=grey, fontsize=8)
        bar.ax.tick_params(colors=grey, labelsize=7)
        bar.outline.set_edgecolor(kante)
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
    """``path`` darf auch ein offener Puffer sein - dann ``fmt="png"``."""
    import matplotlib.pyplot as plt
    fig = figure(series, title, colormap, dark)
    fig.savefig(path, format=fmt, facecolor=fig.get_facecolor())
    plt.close(fig)
    return path

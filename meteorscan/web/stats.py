"""Statistik ueber einen frei gewaehlten Zeitraum.

Drei Diagramme, alle aus denselben Zahlen: Meteore je Stunde und Klasse,
dazu die Messzeit je Stunde aus dem Spektrogramm-Archiv.  Ohne Messzeit
saehe eine Stunde ohne Empfaenger aus wie eine Stunde ohne Meteore - darum
wird sie ueberall mitgefuehrt: grau im Verlauf und im Colorgramm, und beim
Uebereinanderlegen der Tage wird auf sie normiert.

matplotlib wird erst beim Zeichnen geladen; die Weboberflaeche startet
dadurch so schnell wie vorher und braucht den Speicher nur, wenn jemand die
Statistik aufruft.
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

from ..report.counts import METEOR_KINDS, HourlyCounts

#: Laengster Zeitraum, den die Seite rechnet.  Ein Jahr Colorgramm sind
#: 366 Zeilen - mehr liest ohnehin niemand, und die Abfrage bleibt kurz.
MAX_DAYS = 400

#: Unterhalb dieses Anteils gilt eine Stunde als nicht beobachtet.  Aus
#: wenigen Minuten auf eine Stundenrate hochzurechnen, erzeugt Ausreisser.
MIN_COVERAGE = 0.2

#: Was sich herunterladen laesst, mit Dateiendung und Inhaltstyp.
CHARTS = ("verlauf", "tage", "colorgramm", "verteilung", "rauschen", "jahre",
          "zeitreihe", "verworfen")

#: Was der Klassifikator aussortiert, in der Reihenfolge der Darstellung.
REJECTED_KINDS = ("aircraft", "carrier", "noise")

#: Laengster Zeitraum, der sich ueber Jahre vergleichen laesst - darueber
#: ueberlappen sich die Fenster der einzelnen Jahre selbst.
MAX_COMPARE = 366


@dataclass
class Range:
    """Zaehlungen je Tag x Stunde, getrennt nach Klasse, plus Messzeit."""
    first: date
    last: date
    days: list[date]
    #: Klasse -> Matrix (Tage x 24)
    per_kind: dict[str, np.ndarray]
    #: Anteil je Tag und Stunde, der aufgezeichnet wurde, 0 bis 1
    coverage: np.ndarray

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
        """Fuer das Colorgramm aus dem Tagesbericht."""
        return HourlyCounts(self.days, self.total, METEOR_KINDS,
                            self.coverage)

    def rate(self) -> np.ndarray:
        """Auf die volle Stunde hochgerechnet; NaN, wo nicht beobachtet."""
        with np.errstate(divide="ignore", invalid="ignore"):
            out = self.total / self.coverage
        out[~self.observed] = np.nan
        return out

    def csv(self) -> str:
        kinds = list(METEOR_KINDS)
        lines = ["datum;stunde_utc;" + ";".join(kinds)
                 + ";meteore;messzeit_anteil;rate_je_stunde"]
        rate = self.rate()
        total = self.total
        for i, day in enumerate(self.days):
            for hour in range(24):
                r = rate[i, hour]
                lines.append(
                    f"{day.isoformat()};{hour:02d};"
                    + ";".join(str(int(self.per_kind[k][i, hour]))
                               for k in kinds)
                    + f";{int(total[i, hour])};{self.coverage[i, hour]:.3f};"
                    + ("" if np.isnan(r) else f"{r:.2f}"))
        return "\n".join(lines) + "\n"


class Coverage:
    """Messzeit je Stunde aus dem Archiv, je Datei zwischengespeichert.

    Abgeschlossene Stunden aendern sich nicht mehr; neu gelesen wird nur
    eine Datei, deren Groesse oder Zeitstempel sich geaendert hat - also im
    Betrieb nur die laufende Stunde.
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
                    except Exception:        # halb geschriebene Begleitdatei
                        continue
                    with self._lock:
                        self._files[path] = (*key, part)
                else:
                    part = hit[2]
                for k, v in part.items():
                    out[k] = min(1.0, out.get(k, 0.0) + v)
            day += timedelta(days=1)
        return out


def load(db_path: Path, coverage: Coverage, first: date, last: date) -> Range:
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    index = {d: i for i, d in enumerate(days)}
    per_kind = {k: np.zeros((len(days), 24), dtype=int) for k in METEOR_KINDS}
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    try:
        marks = ",".join("?" * len(METEOR_KINDS))
        rows = db.execute(
            "SELECT substr(utc, 1, 10), CAST(substr(utc, 12, 2) AS INTEGER),"
            f" kind, COUNT(*) FROM events WHERE kind IN ({marks})"
            " AND utc >= ? AND utc < ? GROUP BY 1, 2, 3",
            (*METEOR_KINDS, first.isoformat(),
             (last + timedelta(days=1)).isoformat())).fetchall()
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
    # Ein Ereignis beweist Empfang, auch wenn das Archiv fehlt (aeltere
    # Laeufe ohne Archiv, geloeschte Stunden).  Dann wenigstens die Stunde
    # als beobachtet fuehren, statt Meteore auf grauem Grund zu zeigen.
    total = sum(per_kind.values())
    cov[(total > 0) & (cov < MIN_COVERAGE)] = 1.0
    return Range(first, last, days, per_kind, cov)


def events(db_path: Path, first: date, last: date) -> dict:
    """Kennwerte aller Meteore im Zeitraum, je Spalte ein Feld."""
    marks = ",".join("?" * len(METEOR_KINDS))
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    try:
        rows = db.execute(
            "SELECT utc, kind, peak_snr_db, duration, peak_freq,"
            " doppler_slope, bandwidth_hz, id, path FROM events"
            f" WHERE kind IN ({marks}) AND utc >= ? AND utc < ?"
            " ORDER BY utc",
            (*METEOR_KINDS, first.isoformat(),
             (last + timedelta(days=1)).isoformat())).fetchall()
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


def rejected(db_path: Path, first: date, last: date) -> dict | None:
    """Aussortiertes im Zeitraum; ``None``, solange es die Tabelle nicht gibt.

    Die Tabelle legt erst ein Scanner mit neuem Stand an - bis zu dessen
    Neustart ist "keine Tabelle" etwas anderes als "nichts aussortiert".
    """
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    try:
        have = db.execute("SELECT name FROM sqlite_master WHERE type='table'"
                          " AND name='verworfen'").fetchone()
        if not have:
            return None
        rows = db.execute(
            "SELECT utc, kind, peak_snr_db, duration, peak_freq,"
            " doppler_slope, bandwidth_hz, grund, aircraft FROM verworfen"
            " WHERE utc >= ? AND utc < ? ORDER BY utc",
            (first.isoformat(), (last + timedelta(days=1)).isoformat())
        ).fetchall()
        since = db.execute("SELECT min(utc) FROM verworfen").fetchone()[0]
    finally:
        db.close()
    cols = list(zip(*rows)) if rows else [()] * 9
    return {"utc": list(cols[0]), "kind": np.array(cols[1], dtype=object),
            "snr": np.array(cols[2], dtype=float),
            "duration": np.array(cols[3], dtype=float),
            "freq": np.array(cols[4], dtype=float),
            "slope": np.array(cols[5], dtype=float),
            "bandwidth": np.array(cols[6], dtype=float),
            "grund": np.array(cols[7], dtype=object),
            "aircraft": list(cols[8]), "since": since}


def rejected_csv(rj: dict) -> str:
    lines = ["utc;klasse;grund;snr_db;dauer_s;spitzenfrequenz_hz;"
             "doppler_drift_hz_s;bandbreite_hz;flugzeug"]
    for i in range(len(rj["utc"])):
        lines.append(f"{rj['utc'][i]};{rj['kind'][i]};{rj['grund'][i]};"
                     f"{rj['snr'][i]:.2f};{rj['duration'][i]:.3f};"
                     f"{rj['freq'][i]:.2f};{rj['slope'][i]:.2f};"
                     f"{rj['bandwidth'][i]:.2f};{rj['aircraft'][i]}")
    return "\n".join(lines) + "\n"


def _hour_grid(utc: list, first: date, last: date) -> np.ndarray:
    """Index der Stunde im Zeitraum je Zeitstempel (ISO-Text)."""
    start = datetime.combine(first, datetime.min.time(), timezone.utc)
    out = np.empty(len(utc), dtype=int)
    for i, u in enumerate(utc):
        t = datetime.fromisoformat(u)
        out[i] = int((t - start).total_seconds() // 3600)
    return out


def events_csv(ev: dict) -> str:
    lines = ["utc;id;klasse;snr_db;dauer_s;spitzenfrequenz_hz;"
             "doppler_drift_hz_s;bandbreite_hz;ordner"]
    for i in range(len(ev["utc"])):
        lines.append(f"{ev['utc'][i]};{ev['id'][i]};{ev['kind'][i]};"
                     f"{ev['snr'][i]:.2f};{ev['duration'][i]:.3f};"
                     f"{ev['freq'][i]:.2f};{ev['slope'][i]:.2f};"
                     f"{ev['bandwidth'][i]:.2f};{ev['path'][i]}")
    return "\n".join(lines) + "\n"


def noise_series(db_path: Path, first: date, last: date):
    """Noise-Floor-Reihe nur fuer den Zeitraum.

    Nicht ueber ``report.noise.load``: das liest die ganze Tabelle, und die
    waechst um 1440 Zeilen am Tag.
    """
    from ..report.noise import COLUMNS, NoiseSeries

    start = datetime.combine(first, datetime.min.time(), timezone.utc)
    end = start + timedelta(days=(last - first).days + 1)
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(noise)")}
        if not have:
            return None
        select = ", ".join(c if c in have else f"NULL AS {c}" for c in COLUMNS)
        rows = db.execute(f"SELECT {select} FROM noise WHERE t >= ? AND t < ?"
                          " ORDER BY t",
                          (start.timestamp(), end.timestamp())).fetchall()
    finally:
        db.close()
    if not rows:
        return None
    arrays = [np.asarray([np.nan if v is None else v for v in col],
                         dtype=float) for col in zip(*rows)]
    return NoiseSeries(*arrays)


# -- Diagramme ---------------------------------------------------------------

_draw = threading.Lock()


def _figure(width: float, height: float, theme):
    """Figur ohne pyplot - der Server zeichnet aus mehreren Threads."""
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
    if r.first == r.last:
        return r.first.strftime("%d.%m.%Y")
    return f"{r.first:%d.%m.%Y} – {r.last:%d.%m.%Y}"


def chart_timeline(r: Range, theme) -> bytes:
    """Linearer Verlauf: jede Stunde ein Balken, gestapelt nach Klasse."""
    from matplotlib.dates import AutoDateLocator, DateFormatter
    from ..report.daily import KIND_LABELS

    fig = _figure(10.0, 4.0, theme)
    ax = fig.add_subplot()
    _style(ax, theme)
    start = datetime.combine(r.first, datetime.min.time(), timezone.utc)
    hours = [start + timedelta(hours=h) for h in range(len(r.days) * 24)]
    x = hours
    width = 1.0 / 24.0
    bottom = np.zeros(len(hours))
    for kind in METEOR_KINDS:
        values = r.per_kind[kind].reshape(-1).astype(float)
        if not values.any():
            continue
        ax.bar(x, values, bottom=bottom, width=width, align="edge",
               linewidth=0, color=theme.kinds.get(kind, theme.text),
               label=KIND_LABELS.get(kind, kind))
        bottom += values

    # Was noch in der Zukunft liegt, ist nicht "nicht beobachtet", sondern
    # noch nicht da - die Achse endet darum bei jetzt.
    now = datetime.now(timezone.utc)
    future = np.array([h >= now for h in hours])
    end = hours[-1] + timedelta(hours=1)
    if future.any():
        end = max(now, hours[0] + timedelta(hours=1))

    # Nicht beobachtete Stunden als graue Flaechen - zusammenhaengende
    # Stuecke als ein Band, sonst zerfaellt eine Woche Pause in 168 Streifen.
    gap = ~r.observed.reshape(-1) & ~future
    shade = "#ffffff10" if theme.dark else "#0000000d"
    i = 0
    labelled = False
    while i < len(gap):
        if gap[i]:
            j = i
            while j < len(gap) and gap[j]:
                j += 1
            ax.axvspan(hours[i], hours[j - 1] + timedelta(hours=1),
                       color=shade, linewidth=0,
                       label=None if labelled else "nicht beobachtet")
            labelled = True
            i = j
        else:
            i += 1

    ax.set_xlim(hours[0], end)
    ax.set_ylim(0, max(1.0, float(bottom.max()) * 1.12))
    ax.set_ylabel("Meteore je Stunde")
    locator = AutoDateLocator(minticks=4, maxticks=12)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(DateFormatter(
        "%d.%m.\n%H:%M" if len(r.days) <= 3 else "%d.%m."))
    ax.set_xlabel("UTC")
    ax.set_title(f"Meteore je Stunde, {_span(r)} – {int(bottom.sum())} "
                 f"Meteore in {r.hours_observed:.1f} h Messzeit",
                 fontsize=10)
    if ax.get_legend_handles_labels()[0]:
        _legend(ax, theme, loc="upper left", ncols=4)
    fig.subplots_adjust(left=0.07, right=0.985, top=0.9, bottom=0.17)
    return _save(fig)


def chart_overlay(r: Range, theme, colormap: str = "viridis") -> bytes:
    """Tage uebereinander: eine Linie je Tag ueber der Tageszeit.

    Auf die Messzeit normiert - sonst stuende eine halb beobachtete Stunde
    als Einbruch da.  Die dicke Linie ist das Mittel ueber alle Tage, aus
    der Summe der Meteore durch die Summe der Messzeit, nicht aus dem
    Mittel der Raten: so zaehlt jede gemessene Minute gleich.
    """
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import ListedColormap, Normalize
    from ..ui import colormaps

    fig = _figure(10.0, 4.2, theme)
    ax = fig.add_subplot()
    _style(ax, theme)
    rate = r.rate()
    seen = [i for i in range(len(r.days)) if r.observed[i].any()]
    # Das untere Fuenftel der Farbtabelle weglassen: es ist fast schwarz
    # und verschwaende als Linie auf dem dunklen Grund.
    lut = colormaps.lut(colormap) / 255.0
    cmap = ListedColormap(lut[50:] if theme.dark else lut[:-30])
    # Gefaerbt wird nach der Reihenfolge der beobachteten Tage, nicht nach
    # dem Kalender: liegen August und Dezember in einem Zeitraum, haetten
    # sonst alle Augusttage fast dieselbe Farbe.
    norm = Normalize(0, max(1, len(seen) - 1))
    x = np.arange(24) + 0.5
    few = len(seen) <= 10
    for k, i in enumerate(seen):
        ax.plot(x, rate[i], color=cmap(norm(k)), linewidth=1.1, alpha=0.85,
                marker="o", markersize=2.5,
                label=r.days[i].strftime("%d.%m.") if few else None)

    with np.errstate(divide="ignore", invalid="ignore"):
        cov = np.where(r.observed, r.coverage, 0.0).sum(axis=0)
        cnt = np.where(r.observed, r.total, 0).sum(axis=0)
        mean = np.where(cov > 0, cnt / cov, np.nan)
    if len(seen) > 1:
        ax.plot(x, mean, color=theme.accent, linewidth=2.8,
                label="Mittel (auf Messzeit normiert)", zorder=5)

    ax.set_xlim(0, 24)
    ax.set_xticks(np.arange(0, 25, 2))
    top = np.nanmax(rate) if np.isfinite(rate).any() else 1.0
    ax.set_ylim(0, max(1.0, float(top)) * 1.12)
    ax.set_xlabel("Stunde (UTC)")
    ax.set_ylabel("Meteore je Stunde (hochgerechnet)")
    ax.set_title(f"Tagesgang, {len(seen)} Tage übereinander, {_span(r)}",
                 fontsize=10)
    if few:
        if ax.get_legend_handles_labels()[0]:
            _legend(ax, theme, loc="upper left", ncols=6)
    else:
        if len(seen) > 1:
            _legend(ax, theme, loc="upper left")
        bar = fig.colorbar(ScalarMappable(norm=norm, cmap=cmap), ax=ax,
                           pad=0.015, fraction=0.04)
        ticks = np.unique(np.linspace(0, len(seen) - 1,
                                      min(6, len(seen))).round())
        bar.set_ticks(ticks)
        bar.set_ticklabels([r.days[seen[int(t)]].strftime("%d.%m.%y")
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
          title=f"Colorgramm {_span(r)} – {int(r.total.sum())} Meteore")
    return buf.getvalue()


def chart_distributions(ev: dict, theme, span: str) -> bytes:
    """Woraus der Zeitraum besteht: SNR, Dauer, Doppler, Dauer gegen SNR.

    Die Histogramme sind nach Klasse gestapelt - ein Schauer mit vielen
    hellen, langen Echos verschiebt dann nicht nur die Summe, sondern
    sichtbar den Anteil der Overdense.
    """
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    from ..report.daily import KIND_LABELS

    fig = _figure(10.0, 7.2, theme)
    axes = fig.subplots(2, 2)
    (a_snr, a_dur), (a_freq, a_pop) = axes
    for ax in axes.flat:
        _style(ax, theme)
    kinds = [k for k in METEOR_KINDS if (ev["kind"] == k).any()]
    colors = [theme.kinds.get(k, theme.text) for k in kinds]
    labels = [KIND_LABELS.get(k, k) for k in kinds]
    sel = [ev["kind"] == k for k in kinds]

    def hist(ax, values, bins, xlabel):
        data = [values[m] for m in sel]
        if any(len(d) for d in data):
            ax.hist(data, bins=bins, stacked=True, color=colors,
                    label=labels, linewidth=0)
        ax.set_xlabel(xlabel)
        ax.set_ylabel("Meteore")
        if len(values):
            med = float(np.median(values))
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

    dur = np.maximum(ev["duration"], 0.02)
    top = max(2.0, float(dur.max()) * 1.2) if len(dur) else 2.0
    # Die Dauer kommt in ganzen Spektrogrammzeilen (rund 0,085 s).
    # Logarithmische Klassen fielen unterhalb einer Sekunde mal auf zwei
    # Zeilen, mal auf keine - das Histogramm saehe aus wie ein Kamm.  Bis
    # 1 s darum eine Klasse je Zeile, darueber logarithmisch.
    u = np.unique(np.round(dur, 4))
    d = np.diff(u)
    d = d[d > 1e-3]
    step = float(d.min()) if len(d) else 0.0
    if 0.02 < step < 0.5 and u[0] < 1.0:
        n0 = max(1, int(round(u[0] / step)))
        lin = (np.arange(n0, int(1.0 / step) + 1) - 0.5) * step
        bins = np.concatenate([lin, np.geomspace(lin[-1], top, 14)[1:]])
    else:
        bins = np.geomspace(0.02, top, 30)
    hist(a_dur, dur, bins, "Dauer (s)")
    a_dur.set_xscale("log")
    for ax in (a_dur, a_pop):
        ax.xaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0, 2.0, 5.0)))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        ax.xaxis.set_minor_formatter(NullFormatter())

    freq = ev["freq"]
    edge = max(100.0, float(np.ceil(np.abs(freq).max() / 50.0)) * 50.0) \
        if len(freq) else 500.0
    hist(a_freq, freq, np.linspace(-edge, edge, 41), "Spitzenfrequenz (Hz, Doppler)")

    for k, m, c, l in zip(kinds, sel, colors, labels):
        a_pop.scatter(dur[m], snr[m], s=14, facecolors="none",
                      linewidths=0.9, edgecolors=c, label=l, alpha=0.8)
    a_pop.set_xscale("log")
    a_pop.set_xlabel("Dauer (s)")
    a_pop.set_ylabel("SNR (dB)")
    a_pop.margins(x=0.08, y=0.1)
    a_pop.grid(color="#ffffff14" if theme.dark else "#00000014",
               linewidth=0.6)
    if kinds:
        _legend(a_snr, theme, loc="upper right")
    fig.suptitle(f"Verteilungen, {span} – {len(snr)} Meteore", fontsize=10,
                 color=theme.muted)
    fig.subplots_adjust(left=0.07, right=0.985, top=0.93, bottom=0.08,
                        hspace=0.32, wspace=0.18)
    return _save(fig)


def chart_noise(series, theme, colormap: str, span: str) -> bytes:
    """Das Rauschdiagramm aus dem Tagesbericht, fuer den Zeitraum."""
    import matplotlib.pyplot as plt
    from ..report.noise import figure

    fig = figure(series, title=f"Noise Floor, {span} – "
                               f"{series.hours:.1f} h gemessen",
                 colormap=colormap, theme=theme)
    try:
        return _save(fig)
    finally:
        plt.close(fig)


def shift_year(day: date, year: int) -> date:
    """Derselbe Kalendertag in einem anderen Jahr; der 29.02. wird 28.02."""
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)


def chart_years(windows: list, theme, colormap: str, span: str) -> bytes:
    """Dasselbe Kalenderfenster aus mehreren Jahren uebereinander.

    ``windows`` ist eine Liste ``(Jahr, Range)``.  Bis drei Tage zeigt das
    Diagramm Stundenraten, darueber Tagesraten - ein Schauerprofil ueber
    zwei Wochen ist in Stunden nur Rauschen.  Gerechnet wird immer
    Meteore durch Messzeit, sonst schlaegt ein Jahr mit laengerem Empfang
    jedes andere.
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
        # Das juengste Jahr im Akzent, die aelteren aus der Farbtabelle,
        # aber nicht aus ihrem dunklen Ende - das verschwaende am Grund.
        color = (theme.accent if k == years - 1
                 else cmap(0.35 + 0.65 * k / max(1, years - 2)))
        if hourly:
            y = r.rate().reshape(-1)
            x = np.arange(len(y)) + 0.5
        else:
            hours = np.where(r.observed, r.coverage, 0.0).sum(axis=1)
            count = np.where(r.observed, r.total, 0).sum(axis=1)
            with np.errstate(divide="ignore", invalid="ignore"):
                # Unter einer Stunde Messzeit ist eine Tagesrate geraten.
                y = np.where(hours >= 1.0, count / hours, np.nan)
            x = np.arange(len(y)) + 0.5
        seen = np.isfinite(y)
        total = int(r.total.sum())
        ax.plot(x, y, color=color, linewidth=2.4 if k == years - 1 else 1.4,
                marker="o", markersize=3,
                label=f"{year} ({total} Meteore, {r.hours_observed:.0f} h)")
        labels = r.days
    first = windows[-1][1]
    if hourly:
        n = len(first.days) * 24
        step = 3 if len(first.days) == 1 else 6
        ticks = np.arange(0, n + 1, step)
        ax.set_xticks(ticks)
        ax.set_xticklabels([f"{t % 24:02d}" if t % 24 else
                            (first.days[t // 24].strftime("%d.%m.")
                             if t // 24 < len(first.days) else "24")
                            for t in ticks])
        ax.set_xlabel("Stunde (UTC)")
        ax.set_ylabel("Meteore je Stunde (hochgerechnet)")
        ax.set_xlim(0, n)
    else:
        n = len(labels)
        every = max(1, int(np.ceil(n / 14)))
        ax.set_xticks(np.arange(0, n, every) + 0.5)
        ax.set_xticklabels([d.strftime("%d.%m.") for d in labels[::every]])
        ax.set_xlabel("Tag")
        ax.set_ylabel("Meteore je Stunde Messzeit")
        ax.set_xlim(0, n)
    ax.set_ylim(bottom=0)
    ax.set_title(f"Jahresvergleich {span}", fontsize=10)
    _legend(ax, theme, loc="upper left")
    fig.subplots_adjust(left=0.07, right=0.985, top=0.9, bottom=0.14)
    return _save(fig)


def _time_axis(ax, r: Range) -> None:
    from matplotlib.dates import AutoDateLocator, DateFormatter

    start = datetime.combine(r.first, datetime.min.time(), timezone.utc)
    end = start + timedelta(days=len(r.days))
    now = datetime.now(timezone.utc)
    ax.set_xlim(start, min(end, max(now, start + timedelta(hours=1))))
    ax.xaxis.set_major_locator(AutoDateLocator(minticks=4, maxticks=12))
    ax.xaxis.set_major_formatter(DateFormatter(
        "%d.%m.\n%H:%M" if len(r.days) <= 3 else "%d.%m."))


def chart_series(ev: dict, r: Range, theme) -> bytes:
    """SNR und Dauer jedes Meteors ueber der Zeit.

    Zwei Achsen uebereinander auf derselben Zeit: ein Schauer zeigt sich als
    Haeufung langer, heller Echos, eine Stoerung als Band dicht an der
    Schwelle.  Die Dauer logarithmisch - sonst druecken die wenigen
    Overdense alles andere an die Nulllinie.
    """
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    from ..report.daily import KIND_LABELS

    fig = _figure(10.0, 5.6, theme)
    a_snr, a_dur = fig.subplots(2, 1, sharex=True)
    for ax in (a_snr, a_dur):
        _style(ax, theme)
    t = [datetime.fromisoformat(u) for u in ev["utc"]]
    for kind in METEOR_KINDS:
        m = ev["kind"] == kind
        if not m.any():
            continue
        tk = [t[i] for i in np.flatnonzero(m)]
        color = theme.kinds.get(kind, theme.text)
        label = KIND_LABELS.get(kind, kind)
        a_snr.scatter(tk, ev["snr"][m], s=12, color=color, alpha=0.75,
                      linewidths=0, label=label)
        a_dur.scatter(tk, np.maximum(ev["duration"][m], 0.02), s=12,
                      color=color, alpha=0.75, linewidths=0)
    a_snr.set_ylabel("SNR (dB)")
    a_dur.set_ylabel("Dauer (s)")
    a_dur.set_yscale("log")
    a_dur.yaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0, 2.0, 5.0)))
    a_dur.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    a_dur.yaxis.set_minor_formatter(NullFormatter())
    a_dur.set_xlabel("UTC")
    _time_axis(a_dur, r)
    if len(t):
        _legend(a_snr, theme, loc="upper left", ncols=3)
    a_snr.set_title(f"SNR und Dauer je Meteor, {_span(r)} – {len(t)} Meteore",
                    fontsize=10)
    fig.subplots_adjust(left=0.07, right=0.985, top=0.93, bottom=0.11,
                        hspace=0.08)
    return _save(fig)


def chart_rejected(rj: dict, ev: dict, r: Range, theme) -> bytes:
    """Was aussortiert wurde: Verlauf, Tagesgang, Dauer gegen SNR.

    Rechts unten liegen die Meteore blass dahinter - so sieht man, wie
    weit die aussortierten Klassen von ihnen entfernt liegen und wo der
    Klassifikator knapp entscheidet.
    """
    from ..report.daily import KIND_LABELS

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
        label = KIND_LABELS.get(kind, kind)
        per = np.bincount(idx[m].clip(0, n_hours - 1), minlength=n_hours)
        a_t.bar(hours, per, bottom=bottom, width=1.0 / 24.0, align="edge",
                linewidth=0, color=color, label=label)
        bottom += per
        hod = np.bincount(idx[m] % 24, minlength=24)
        a_h.bar(np.arange(24) + 0.5, hod, bottom=bottom_h, width=0.85,
                linewidth=0, color=color)
        bottom_h += hod
    a_t.set_ylabel("je Stunde")
    a_t.set_ylim(0, max(1.0, float(bottom.max()) * 1.12))
    _time_axis(a_t, r)
    a_t.set_title(f"Aussortiert, {_span(r)} – {len(rj['utc'])} Ereignisse",
                  fontsize=10)
    if kinds:
        _legend(a_t, theme, loc="upper left", ncols=3)
    a_h.set_xlim(0, 24)
    a_h.set_xticks(np.arange(0, 25, 3))
    a_h.set_xlabel("Stunde (UTC)")
    a_h.set_ylabel("Summe je Tagesstunde")

    if len(ev["snr"]):
        a_p.scatter(np.maximum(ev["duration"], 0.02), ev["snr"], s=8,
                    color=theme.muted, alpha=0.25, linewidths=0,
                    label="Meteore")
    for kind in kinds:
        m = rj["kind"] == kind
        a_p.scatter(np.maximum(rj["duration"][m], 0.02), rj["snr"][m], s=16,
                    facecolors="none", linewidths=1.0,
                    edgecolors=theme.kinds.get(kind, theme.muted))
    a_p.set_xscale("log")
    a_p.set_xlabel("Dauer (s)")
    a_p.set_ylabel("SNR (dB)")
    a_p.grid(color="#ffffff14" if theme.dark else "#00000014", linewidth=0.6)
    if len(ev["snr"]):
        _legend(a_p, theme, loc="upper left")
    fig.subplots_adjust(left=0.07, right=0.985, top=0.93, bottom=0.09)
    return _save(fig)


class Charts:
    """Diagramme mit kleinem Zwischenspeicher.

    Der Schluessel enthaelt den Stand von Datenbank und Archiv: ein Bild
    der laufenden Stunde wird neu gezeichnet, sobald etwas dazukommt, ein
    Bild vom August nie wieder.
    """

    def __init__(self, db_path: Path, archive_dir: Path, theme,
                 colormap: str = "viridis", size: int = 24) -> None:
        self.db_path = db_path
        self.archive_dir = archive_dir
        self.theme = theme
        self.colormap = colormap
        self.coverage = Coverage(archive_dir)
        self.size = size
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def _state(self, first: date, last: date) -> tuple:
        """Was sich aendern muss, damit ein Bild neu gezeichnet wird.

        Nur Zeitraeume bis gestern oder heute haengen am Stand der
        Datenbank; ein Bild vom August bleibt im Speicher, auch wenn heute
        Nacht hundert Meteore dazukommen.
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
                                     // 300)   # hoechstens alle 5 min neu
        return (db, newest)

    def noise_minutes(self, first: date, last: date) -> int:
        start = datetime.combine(first, datetime.min.time(), timezone.utc)
        end = start + timedelta(days=(last - first).days + 1)
        db = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True,
                             timeout=2.0)
        try:
            return int(db.execute(
                "SELECT COUNT(*) FROM noise WHERE t >= ? AND t < ?",
                (start.timestamp(), end.timestamp())).fetchone()[0])
        except sqlite3.OperationalError:     # Tabelle gibt es noch nicht
            return 0
        finally:
            db.close()

    def years(self) -> list[int]:
        """Jahre, in denen es ueberhaupt Meteore gibt."""
        marks = ",".join("?" * len(METEOR_KINDS))
        db = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True,
                             timeout=2.0)
        try:
            return [int(r[0]) for r in db.execute(
                "SELECT DISTINCT substr(utc, 1, 4) FROM events"
                f" WHERE kind IN ({marks}) ORDER BY 1", METEOR_KINDS)]
        finally:
            db.close()

    def windows(self, first: date, last: date) -> list:
        """Das Fenster ``first..last`` in jedem Jahr mit Meteoren.

        Ein Fenster ueber den Jahreswechsel (Quadrantiden) wird als Ganzes
        verschoben, nicht an Silvester zerschnitten.  Jahre, in denen im
        Fenster nichts gemessen wurde, fallen weg.
        """
        out = []
        for year in self.years():
            delta = year - last.year
            a = shift_year(first, first.year + delta)
            b = shift_year(last, year)
            r = self.range(a, b)
            if r.hours_observed > 0:
                out.append((year, r))
        return out

    def rmob(self, year: int, month: int) -> str:
        from ..report.rmob import monthly_text

        first = date(year, month, 1)
        last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
        return monthly_text(self.range(first, last).counts())

    def range(self, first: date, last: date) -> Range:
        return load(self.db_path, self.coverage, first, last)

    def png(self, name: str, first: date, last: date) -> bytes:
        key = (name, first, last, self._state(first, last))
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        r = self.range(first, last)
        with _draw:
            if name == "verlauf":
                data = chart_timeline(r, self.theme)
            elif name == "tage":
                data = chart_overlay(r, self.theme, self.colormap)
            elif name == "colorgramm":
                data = chart_colorgram(r, self.theme, self.colormap)
            elif name == "verteilung":
                data = chart_distributions(
                    events(self.db_path, first, last), self.theme, _span(r))
            elif name == "jahre":
                if (last - first).days + 1 > MAX_COMPARE:
                    raise KeyError(name)
                windows = self.windows(first, last)
                if len(windows) < 2:       # eine Linie ist kein Vergleich
                    raise KeyError(name)
                data = chart_years(windows, self.theme, self.colormap,
                                   f"{first:%d.%m.} – {last:%d.%m.}")
            elif name == "zeitreihe":
                data = chart_series(events(self.db_path, first, last), r,
                                    self.theme)
            elif name == "verworfen":
                rj = rejected(self.db_path, first, last)
                if not rj or not len(rj["utc"]):
                    raise KeyError(name)
                data = chart_rejected(rj, events(self.db_path, first, last),
                                      r, self.theme)
            elif name == "rauschen":
                series = noise_series(self.db_path, first, last)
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

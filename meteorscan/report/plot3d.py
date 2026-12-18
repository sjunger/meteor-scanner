"""Dreidimensionale Ansicht eines einzelnen Ereignisses.

Gedacht fuer die wenigen Ereignisse, die heraussstechen - ein kraeftiges
overdense-Echo sieht als Gebirge sofort nach dem aus, was es ist.  Fuer
Grenzfaelle taugt die Darstellung nicht: was 13 dB ueber dem Rauschen liegt,
bleibt auch in 3D eine Beule im Teppich.  Dafuer sind die Schnitte in
``spectro.png`` da.

Die Daten kommen aus dem Spektrogramm-Archiv, nicht aus dem Ereignisordner:
dort liegt nur die Spur, hier das ganze Band ueber die ganze Zeit.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..i18n import tr
from ..archive.reader import ArchiveReader, find_archives

#: Blickwinkel (Hoehe, Drehung) in Grad.  Steil genug, dass die Struktur
#: eines Echos in der Zeit-Frequenz-Ebene lesbar wird, flach genug, dass sich
#: die Hoehe noch bequem ablesen laesst: aus flacher Sicht verschwindet eine
#: Dopplerdrift hinter dem eigenen Kamm, aus sehr steiler die Hoehe selbst.
VIEW = (55.0, -62.0)
#: Bezugswinkel fuer die Streckung der Hoehenachse - der flache Blick, fuer
#: den das Kantenverhaeltnis unten gewaehlt wurde.  Bewusst getrennt von
#: :data:`VIEW`: sonst verschoebe eine andere Vorgabe stillschweigend die
#: Geometrie aller anderen Winkel mit.
REF_ELEV = 34.0
#: Zielgroesse des Gitters je Achse.  Bewusst groesser als das Band breit ist
#: (819 Bins): bei den ueblichen Fenstern wird dann gar nicht zusammengefasst,
#: und das Zusammenfassen - mit allem, was es kostet - greift erst bei sehr
#: langen Fenstern.  900 x 900 rendert matplotlib in rund drei Sekunden.
GRID = 900
NOISE_Q = 0.25
#: Vergroesserung der Zeichnung innerhalb der Achse.
ZOOM = 1.25
#: Kantenlaenge der laengeren Grundflaechenachse.
AXIS_LEN = 2.3
#: Groesstes zugelassenes Kantenverhaeltnis der Grundflaeche.  Ein volles
#: Band ueber 20 s hat 819 Bins auf 235 Zeilen; massstabsgetreu waere die
#: Zeitachse dann ein Streifen.
RATIO_CAP = 2.6


def _shrink_max(a: np.ndarray, target: int, axis: int) -> np.ndarray:
    """Achse zusammenfassen - ueber das **Maximum**, nicht den Mittelwert.

    Ein Meteor steht in ein bis drei von ueber achthundert Bins.  Wer acht
    davon mittelt, druckt ihn um mehrere dB herunter; das Maximum haelt seine
    Hoehe.  Der Preis ist ein hoeherer Rauschteppich - auch dessen Ausreisser
    ueberleben.  Fuer den Kontrast ist das ungefaehr ein Nullsummenspiel,
    entscheidend ist der andere Punkt: gemittelt kann ein schmaler Gipfel
    ganz verschwinden, mit dem Maximum nie.
    """
    n = a.shape[axis]
    if n <= target:
        return a
    factor = int(np.ceil(n / target))
    pad = (-n) % factor
    if pad:
        widths = [(0, 0)] * a.ndim
        widths[axis] = (0, pad)
        a = np.pad(a, widths, mode="edge")
    shape = list(a.shape)
    shape[axis:axis + 1] = [a.shape[axis] // factor, factor]
    return a.reshape(shape).max(axis=axis + 1)


#: Wie viel Umgebung ein zugeschnittenes Fenster mitnimmt, als Vielfaches der
#: Ausdehnung des Ereignisses - je Seite.  1.0 heisst: das Ereignis in der
#: Mitte, links und rechts noch einmal dieselbe Laenge.  Ohne diesen Rand
#: liesse sich nicht sehen, dass ringsum nichts ist, und genau das ist die
#: Aussage.
PAD = 1.0
#: Untergrenzen des Zuschnitts.  Bei 11.7 Zeilen/s und 1.46 Hz je Bin bleiben
#: damit rund 47 Zeilen und 68 Bins stehen - darunter wird die Flaeche so
#: grobmaschig, dass die Facetten mehr ins Auge fallen als das Ereignis.
MIN_SPAN = 4.0
MIN_BW = 100.0
#: Zeitfenster, aus dem der Noise Floor geschaetzt wird - unabhaengig davon,
#: wie viel gezeigt wird.
#:
#: Der Flur wird je Bin als unteres Quantil ueber die Zeit geschaetzt, und
#: diese Schaetzung braucht Zeilen.  Gemessen an einer echten Nacht streut sie
#: ueber die Bins um 1.44 dB, wenn nur 53 Zeilen zur Verfuegung stehen, aber
#: nur um 0.50 dB bei 703 - und da der wahre Flur ueber hundert Hertz
#: praktisch konstant ist, ist diese Streuung reiner Schaetzfehler.  Auf der
#: Flaeche sieht er aus wie Struktur: ein zerklueftetes Rauschgebirge, in dem
#: einzelne Bins um mehrere dB zu hoch stehen, weil ihr Flur zu tief geraten
#: ist.  Ein zugeschnittenes Fenster wuerde sich das selbst einbrocken.
FLOOR_SPAN = 60.0


def fit(duration: float, f_min: float, f_max: float, pad: float = PAD,
        min_span: float = MIN_SPAN,
        min_bw: float = MIN_BW) -> tuple[float, float, float]:
    """Fenster aus der Ausdehnung des Ereignisses: (Spanne, Mitte, Breite).

    Ein festes Fenster von 20 s und 1200 Hz zeigt ein typisches Echo als
    Nadel: gemessen an den eigenen Daten dauert ein underdense-Echo 0.8 bis
    1.5 s und ist 2 bis 12 Hz breit - das sind 4 Prozent der Zeitachse und
    ein Prozent der Frequenzachse.  Man sieht, *dass* da etwas ist, aber
    nicht, wie es aussieht.

    Zugeschnitten steht dasselbe Echo ueber der halben Flaeche, und Anstieg,
    Abfall und Dopplerdrift werden lesbar.  Der Preis ist eine grobere
    Flaeche - die Zeilenrate des Archivs ist ja dieselbe -, aber das ist die
    tatsaechliche Aufloesung der Messung und keine Verschlechterung.
    """
    span = max(min_span, duration * (1.0 + 2.0 * pad))
    centre = (f_min + f_max) / 2.0
    width = max(min_bw, (f_max - f_min) * (1.0 + 2.0 * pad))
    return span, centre, width


def window(target: str | Path, t_center: float, span: float,
           bw: float | None = None, f_center: float = 0.0
           ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fenster aus dem Archiv holen: (Zeiten, Leistungen, Frequenzen).

    ``f_center`` verschiebt den Frequenzausschnitt.  Ohne das laege er immer
    um 0 Hz, und ein Echo bei -400 Hz fiele bei jedem schmalen Band heraus -
    also gerade dann, wenn man genau hinsehen will.
    """
    half = span / 2.0
    for path in find_archives(target):
        reader = ArchiveReader(path)
        if reader.rows == 0:
            continue
        # Erst die Zeitstempel, dann - und nur bei einem Treffer - die Daten.
        # Umgekehrt kostete jede uebersprungene Stunde eine ganze Sekunde,
        # und ein Tagesbericht mit einem Dutzend Bildern eine halbe Minute.
        stamps = reader.times()
        if not (stamps[0] - 1 <= t_center <= stamps[-1] + 1):
            continue
        times, block = reader.slice(t_center - half, t_center + half)
        if not len(times):
            continue
        freqs = reader.freqs
        if bw:
            keep = np.abs(freqs - f_center) <= bw / 2.0
            if keep.any():
                block, freqs = block[:, keep], freqs[keep]
        return times, block, freqs
    raise LookupError(
        ("No archive covers "
        f"{datetime.fromtimestamp(t_center, tz=timezone.utc)}"))


def noise_floor(target: str | Path, t_center: float, bw: float | None = None,
                f_center: float = 0.0,
                span: float = FLOOR_SPAN) -> np.ndarray | None:
    """Flur je Bin aus einem breiten Zeitfenster - fuer :func:`render`.

    Getrennt vom gezeigten Ausschnitt, damit der Zuschnitt die Schaetzung
    nicht verschlechtert (siehe :data:`FLOOR_SPAN`).  Gibt ``None`` zurueck,
    wenn das Archiv den Zeitpunkt nicht abdeckt - dann schaetzt ``render``
    wie bisher aus dem, was es hat.
    """
    try:
        _, power, _ = window(target, t_center, span, bw, f_center)
    except LookupError:
        return None
    offset = -10.0 * np.log10(-np.log(1.0 - NOISE_Q))
    return np.quantile(power, NOISE_Q, axis=0) + offset


def figure(times: np.ndarray, power: np.ndarray, freqs: np.ndarray,
           title: str = "", subtitle: str = "", colormap: str = "inferno",
           view: tuple[float, float] = VIEW, grid: int = GRID,
           t_zero: float | None = None,
           mark: tuple[float, float] | None = None, dark: bool = False,
           floor: np.ndarray | None = None, zoom: float = ZOOM):
    """Flaeche zeichnen.  Hoehe ist der Stoerabstand, nicht der Rohpegel.

    Der Rohpegel traegt die Schraeglage des Bandes und den absoluten
    Empfangspegel mit sich - beides sagt ueber das Ereignis nichts und macht
    zwei Bilder unvergleichbar.  Ueber dem Rauschen ist die Hoehe dagegen
    genau die Groesse, um die es geht.

    ``floor`` nimmt eine anderswo gewonnene Flurschaetzung entgegen - siehe
    :func:`noise_floor`.  Ohne sie wird aus den uebergebenen Daten geschaetzt,
    was bei einem kurzen Ausschnitt merklich ungenauer ist.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.ticker import MaxNLocator

    from ..ui import colormaps

    if floor is None or len(floor) != power.shape[1]:
        offset = -10.0 * np.log10(-np.log(1.0 - NOISE_Q))
        floor = np.quantile(power, NOISE_Q, axis=0) + offset
    snr = power - floor

    rel = times - (t_zero if t_zero is not None else times[0])
    snr = _shrink_max(snr, grid, axis=0)
    snr = _shrink_max(snr, grid, axis=1)
    y = np.linspace(rel[0], rel[-1], snr.shape[0])
    x = np.linspace(freqs[0], freqs[-1], snr.shape[1])
    xx, yy = np.meshgrid(x, y)

    # Nach unten am Median abschneiden.  Die Ausreisser des Rauschens nach
    # *unten* tragen keine Information, reichen aber bis -25 dB; ungekappt
    # bilden sie einen Vorhang und verbrauchen den halben Hoehenbereich, den
    # das Ereignis braucht.  Nach oben wird nichts angetastet.
    base = float(np.median(snr))
    snr = np.maximum(snr, base)

    cmap = ListedColormap(colormaps.lut(colormap) / 255.0)
    top = max(12.0, float(snr.max()) + 1.0)
    ink = "#ffffff" if dark else "#000000"
    fig = plt.figure(figsize=(13.0, 6.4), dpi=110)
    ax = fig.add_subplot(projection="3d")
    if dark:
        # Schwarzer Grund: das untere Ende von inferno ist selbst fast
        # schwarz, der Rauschteppich verliert sich darin und der Gipfel
        # steht frei.  Genau davon lebt die klassische Darstellung.
        fig.patch.set_facecolor("black")
        ax.set_facecolor("black")
        for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
            axis.set_pane_color((0.0, 0.0, 0.0, 1.0))
            axis._axinfo["grid"]["color"] = (1.0, 1.0, 1.0, 0.16)
            axis.line.set_color(ink)
            axis.label.set_color(ink)
        ax.tick_params(colors=ink, which="both")
    ax.plot_surface(xx, yy, snr, cmap=cmap, vmin=base, vmax=top,
                    rstride=1, cstride=1, linewidth=0, antialiased=False,
                    shade=False)
    if mark is not None:
        # Duenner Pfahl am Ort des Ereignisses - in 3D findet man ihn sonst
        # nicht wieder.
        mf, mt = mark
        ax.plot([mf, mf], [mt, mt], [base, top], color="#39ff14", lw=1.0,
                alpha=0.9)

    ax.set_xlim(float(x[0]), float(x[-1]))
    ax.set_ylim(float(y[0]), float(y[-1]))
    # Etwas Luft unter die Flaeche.  Ihr Boden liegt nach dem Kappen genau
    # auf ``base`` - und damit auf derselben Hoehe wie die untere Achsenlinie.
    # Beide streiten sich dann Pixel fuer Pixel darum, wer vorne liegt, und
    # die Achse erscheint gestrichelt.  Ein Prozentspalt entscheidet den
    # Streit, ohne dass die Flaeche sichtbar schwebt.
    ax.set_zlim(base - 0.04 * (top - base), top)
    # Wenige Teilstriche auf runden Werten.  Die Vorgabe richtet sich nach der
    # Achsenlaenge in Zoll und setzt bei einem zugeschnittenen Fenster ueber
    # ein Dutzend Striche - dann steht mehr Beschriftung im Bild als Flaeche,
    # und Werte wie 17.5 dB lesen sich wie eine Genauigkeit, die keine ist.
    # Je steiler der Blick, desto kuerzer erscheint die Hoehenachse - bei 75
    # Grad ist sie nur noch ein knappes Drittel so lang wie bei 34.  Ohne
    # weniger Striche stehen die dB-Werte dann uebereinander.
    z_bins = 5 if view[0] < 50 else (4 if view[0] < 68 else 3)
    for axis, integer, nbins in ((ax.xaxis, True, 5), (ax.yaxis, False, 5),
                                 (ax.zaxis, True, z_bins)):
        # 2.5 gehoert dazu: ohne sie bekommt das volle Band von 1200 Hz nur
        # drei Striche (-500, 0, 500), mit ihr fuenf.  Auf die schmalen
        # Fenster wirkt sie sich nicht aus.
        axis.set_major_locator(
            MaxNLocator(nbins=nbins, steps=[1, 2, 2.5, 5, 10],
                        integer=integer))
    ax.set_xlabel(tr("Offset / Hz"), labelpad=12)
    ax.set_ylabel(tr("Time / s"), labelpad=12)
    ax.set_zlabel("SNR / dB", labelpad=6)
    ax.view_init(elev=view[0], azim=view[1])
    # Die Flaeche gross ziehen.  Eine 3D-Achse haelt von sich aus reichlich
    # Abstand nach allen Seiten: gemessen trugen nur 12 Prozent der Pixel
    # Daten, der Rest war Rand und Beschriftung.  Beides zusammen - die Achse
    # ueber die ganze Figur und der Zoom innerhalb der Achse - bringt das auf
    # 21 Prozent.  Mehr als 1.4 lohnt nicht: die Flaeche wird dann nicht mehr
    # groesser, nur das Bild.
    # Die Hoehe waechst mit dem Blickwinkel mit - aber nur zur Haelfte.  Voll
    # ausgeglichen (mit 1/cos) waere die Flaeche bei 75 Grad ein Turm; gar
    # nicht ausgeglichen verschwindet die Hoeheninformation, um die es geht.
    stretch = min(2.0, float(np.sqrt(
        np.cos(np.radians(REF_ELEV))
        / max(np.cos(np.radians(view[0])), 0.05))))
    # Die Grundflaeche bekommt das Kantenverhaeltnis der Messung: eine
    # Wasserfallzeile wird so lang gezeichnet wie ein Frequenzbin breit.  Ein
    # festes Verhaeltnis hing sonst vom Zuschnitt ab - bei einem schmalen
    # Fenster traf es zufaellig zu (1.53 gezeichnet gegen 1.48 in Zellen),
    # bei einem Echo mit Dopplerhub lag es um Faktor 2 daneben (1.53 gegen
    # 3.09), und dasselbe Ereignis sah je nach Fenster laenger oder breiter
    # aus, als es ist.
    ratio = snr.shape[1] / max(snr.shape[0], 1)
    ratio = min(max(ratio, 1.0 / RATIO_CAP), RATIO_CAP)
    side_x, side_y = ((AXIS_LEN, AXIS_LEN / ratio) if ratio >= 1.0
                      else (AXIS_LEN * ratio, AXIS_LEN))
    ax.set_box_aspect((side_x, side_y, 0.55 * AXIS_LEN * stretch), zoom=zoom)
    head = 0.94 if (title or subtitle) else 1.0
    ax.set_position((0.0, 0.0, 1.0, head))
    if title:
        fig.suptitle(title, fontsize=11, y=0.995, color=ink)
    if subtitle:
        fig.text(0.5, 0.955, subtitle, ha="center", fontsize=8.5,
                 color="#9aa0a8" if dark else "#555555")
    return fig


def render(path: str | Path, *args, fmt: str | None = None, **kwargs):
    """Wie :func:`figure`, aber gleich in eine Datei.

    ``path`` darf auch ein offener Puffer sein - dann ``fmt="png"`` setzen.
    Der Tagesbericht braucht die Bytes, nicht die Datei.
    """
    import matplotlib.pyplot as plt

    fig = figure(*args, **kwargs)
    fig.savefig(path, format=fmt, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close(fig)
    return path if hasattr(path, "write") else Path(path)

"""Colorgramm: Stunden waagerecht, Tage senkrecht, Farbe = Anzahl.

Die klassische Darstellung der Radio-Meteor-Beobachtung.  Auf einen Blick
sieht man das Tagesmaximum (morgens, wenn die Erdvorderseite in Fahrtrichtung
zeigt) und die Nacht eines Schauermaximums als helle Zeile.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..i18n import tr
from ..ui import colormaps
from .counts import HourlyCounts


def write(path, counts: HourlyCounts, title: str = "",
          colormap: str = "sdr", highlight=None, fmt: str | None = None,
          dark: bool = False, row_height: float = 0.28,
          accent: str = "#ff7300"):
    """``path`` darf auch ein offener Puffer sein - dann ``fmt="png"`` setzen.

    ``highlight`` hebt einen einzelnen Tag hervor - in ``accent``, damit die
    Umrandung dieselbe Farbe traegt wie der uebrige Bericht; sonst waere sie
    das einzige Orange in einem blauen Dokument.  Der Tagesbericht zeigt so,
    wo der berichtete Tag im Monat steht.  ``dark`` stellt das Diagramm auf
    dunklen Grund um - fuer die Einbettung in den HTML-Bericht.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    # Nicht beobachtete Tage grau, nicht schwarz - sonst sieht eine Nacht
    # ohne Empfaenger aus wie eine Nacht ohne Meteore.
    matrix = np.ma.masked_array(
        counts.matrix.astype(float),
        mask=~counts.observed)
    cmap = ListedColormap(colormaps.lut(colormap) / 255.0)
    # Nicht beobachtete Tage muessen als *Abwesenheit* lesbar bleiben.  Auf
    # dunklem Grund tut das ein Dunkelgrau; auf hellem wuerde derselbe Wert
    # als schwerer Block dastehen und wie "sehr viel" aussehen statt wie
    # "nichts gemessen".  Die Farbe dreht darum mit dem Schema.
    leer = "#4a4a52" if dark else "#dfe3e9"
    cmap = cmap.with_extremes(bad=leer)
    height = max(3.0, row_height * len(counts.days) + 1.8)
    fig, ax = plt.subplots(figsize=(10.0, height), dpi=110)

    ink = "#8b9096" if dark else "black"
    if dark:
        fig.patch.set_facecolor("#1c1f25")
        ax.set_facecolor("#14161a")
        for spine in ax.spines.values():
            spine.set_color("#2a2e36")
        ax.tick_params(colors=ink)
        ax.xaxis.label.set_color(ink)
        ax.yaxis.label.set_color(ink)
        ax.title.set_color(ink)

    top = max(1, int(counts.matrix.max()))
    image = ax.imshow(matrix, aspect="auto", cmap=cmap, vmin=0, vmax=top,
                      interpolation="nearest",
                      extent=[0, 24, len(counts.days), 0])

    ax.set_xticks(np.arange(0, 25, 2))
    ax.set_xlabel(tr("Hour (UTC)"))
    ax.set_yticks(np.arange(len(counts.days)) + 0.5)
    ax.set_yticklabels([d.strftime(tr("%d %b")) for d in counts.days], fontsize=8)
    ax.set_ylabel(tr("Day"))
    ax.grid(which="both", color="#ffffff30", linewidth=0.4)

    # Zahlen eintragen, solange das Gitter uebersichtlich bleibt
    if matrix.size <= 24 * 40:
        for y in range(matrix.shape[0]):
            for x in range(24):
                if not counts.observed[y, x]:
                    continue
                value = int(counts.matrix[y, x])
                if value:
                    ax.text(x + 0.5, y + 0.5, str(value), ha="center",
                            va="center", fontsize=6,
                            color="w" if value < 0.6 * top else "k")

    if highlight is not None and highlight in counts.days:
        row = counts.days.index(highlight)
        ax.add_patch(plt.Rectangle((0, row), 24, 1, fill=False,
                                   edgecolor=accent, linewidth=2.0,
                                   zorder=5, clip_on=False))

    bar = fig.colorbar(image, ax=ax, pad=0.02)
    bar.set_label(tr("Meteors per hour"), color=ink)
    bar.ax.tick_params(colors=ink)
    bar.outline.set_edgecolor("#2a2e36" if dark else "#d4d9e1")
    if not counts.observed.all():
        # Abstand in Punkt, nicht als Anteil der Achsenhoehe: bei wenigen
        # Tagen laege der Hinweis sonst auf den Stundenzahlen.
        ax.annotate(tr("gray = not observed"), xy=(1.0, 0.0),
                    xycoords="axes fraction", xytext=(0, -22),
                    textcoords="offset points", ha="right", va="top",
                    fontsize=8, color=leer if dark else "#8b93a0")
    ax.set_title(title or tr("Colorgramme - {total} events ({x})",
                             total=counts.total, x=', '.join(counts.kinds)), fontsize=10)
    fig.tight_layout()
    fig.savefig(path, format=fmt, facecolor=fig.get_facecolor())
    plt.close(fig)
    return path

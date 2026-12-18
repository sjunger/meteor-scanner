"""Colorgramme: hours horizontally, days vertically, color = count.

The classic display of radio meteor observation.  At a glance one sees the
daily maximum (in the morning, when the front of the earth points in the
direction of travel) and the night of a shower maximum as a bright row.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..i18n import tr
from ..ui import colormaps
from .counts import MIN_COVERAGE, HourlyCounts


def write(path, counts: HourlyCounts, title: str = "",
          colormap: str = "sdr", highlight=None, fmt: str | None = None,
          dark: bool = False, row_height: float = 0.28,
          accent: str = "#ff7300", rates: bool = False):
    """``path`` may also be an open buffer - then set ``fmt="png"``.

    ``highlight`` emphasizes a single day - in ``accent``, so that the
    outline has the same color as the rest of the report; otherwise it would
    be the only orange in a blue document.  This is how the daily report
    shows where the reported day stands in the month.  ``dark`` switches the
    chart to a dark background - for embedding in the HTML report.

    ``rates`` shows meteors per hour of observation instead of the bare
    counts, so that an hour recorded only in half does not look like a weak
    one.  Hours with too little observation for a rate are then gray, too.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    # Days without observation gray, not black - otherwise a night without a
    # receiver looks like a night without meteors.
    if rates:
        matrix = np.ma.masked_invalid(counts.rates)
    else:
        matrix = np.ma.masked_array(
            counts.matrix.astype(float),
            mask=~counts.observed)
    shown = ~np.ma.getmaskarray(matrix)
    cmap = ListedColormap(colormaps.lut(colormap) / 255.0)
    # Days without observation must stay readable as *absence*.  On a dark
    # background dark gray does that; on a light one the same value would
    # stand there as a heavy block and look like "a lot" instead of "nothing
    # measured".  The color therefore turns with the scheme.
    empty = "#4a4a52" if dark else "#dfe3e9"
    cmap = cmap.with_extremes(bad=empty)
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

    top = max(1.0, float(matrix.filled(0.0).max()))
    image = ax.imshow(matrix, aspect="auto", cmap=cmap, vmin=0, vmax=top,
                      interpolation="nearest",
                      extent=[0, 24, len(counts.days), 0])

    ax.set_xticks(np.arange(0, 25, 2))
    ax.set_xlabel(tr("Hour (UTC)"))
    ax.set_yticks(np.arange(len(counts.days)) + 0.5)
    ax.set_yticklabels([d.strftime(tr("%d %b")) for d in counts.days], fontsize=8)
    ax.set_ylabel(tr("Day"))
    ax.grid(which="both", color="#ffffff30", linewidth=0.4)

    # Write in the numbers as long as the grid stays clear
    if matrix.size <= 24 * 40:
        for y in range(matrix.shape[0]):
            for x in range(24):
                if not shown[y, x]:
                    continue
                value = int(round(matrix[y, x]))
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
    bar.set_label(tr("Meteors per hour of observation") if rates
                  else tr("Meteors per hour"), color=ink)
    bar.ax.tick_params(colors=ink)
    bar.outline.set_edgecolor("#2a2e36" if dark else "#d4d9e1")
    if not shown.all():
        # Distance in points, not as a share of the axes height: with few
        # days the note would otherwise lie on the hour labels.
        ax.annotate(tr("gray = observed for less than {minutes:.0f} min",
                       minutes=60 * MIN_COVERAGE) if rates
                    else tr("gray = not observed"), xy=(1.0, 0.0),
                    xycoords="axes fraction", xytext=(0, -22),
                    textcoords="offset points", ha="right", va="top",
                    fontsize=8, color=empty if dark else "#8b93a0")
    ax.set_title(title or tr("Colorgramme - {total} events ({x})",
                             total=counts.total, x=', '.join(counts.kinds)), fontsize=10)
    fig.tight_layout()
    fig.savefig(path, format=fmt, facecolor=fig.get_facecolor())
    plt.close(fig)
    return path

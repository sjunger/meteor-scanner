"""Three-dimensional view of a single event.

Meant for the few events that stand out - as a mountain range, a strong
overdense echo immediately looks like what it is.  The view is no good for
borderline cases: what lies 13 dB above the noise stays a bump in the carpet
in 3D as well.  That is what the cuts in ``spectro.png`` are for.

The data comes from the spectrogram archive, not from the event folder:
there is only the track there, here the whole band over the whole time.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..i18n import tr
from ..archive.reader import ArchiveReader, find_archives

#: Viewing angle (elevation, rotation) in degrees.  Steep enough for the
#: structure of an echo in the time-frequency plane to be readable, flat
#: enough for the height to be read comfortably: from a flat view a Doppler
#: drift disappears behind its own ridge, from a very steep one the height
#: itself.
VIEW = (55.0, -62.0)
#: Reference angle for stretching the height axis - the flat view for which
#: the aspect ratio below was chosen.  Deliberately separate from
#: :data:`VIEW`: otherwise a different default would silently shift the
#: geometry of all other angles as well.
REF_ELEV = 34.0
#: Target size of the grid per axis.  Deliberately larger than the band is
#: wide (819 bins): with the usual windows nothing is merged at all then,
#: and merging - with everything it costs - sets in only for very long
#: windows.  matplotlib renders 900 x 900 in about three seconds.
GRID = 900
NOISE_Q = 0.25
#: Magnification of the drawing within the axes.
ZOOM = 1.25
#: Edge length of the longer axis of the base.
AXIS_LEN = 2.3
#: Largest permitted aspect ratio of the base.  A full band over 20 s has
#: 819 bins by 235 rows; true to scale, the time axis would be a strip.
RATIO_CAP = 2.6


def _shrink_max(a: np.ndarray, target: int, axis: int) -> np.ndarray:
    """Merge along an axis - by the **maximum**, not the mean.

    A meteor is in one to three of more than eight hundred bins.  Averaging
    eight of them pushes it down by several dB; the maximum keeps its
    height.  The price is a higher noise carpet - its outliers survive as
    well.  For the contrast this is roughly a zero-sum game, the other point
    is decisive: averaged, a narrow peak can disappear entirely, with the
    maximum never.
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


#: How much surroundings a cropped window includes, as a multiple of the
#: extent of the event - per side.  1.0 means: the event in the middle, the
#: same length once more to the left and right.  Without this margin one
#: could not see that there is nothing all around, and exactly that is the
#: message.
PAD = 1.0
#: Lower limits of the crop.  With 11.7 rows/s and 1.46 Hz per bin this
#: leaves about 47 rows and 68 bins - below that the surface gets so coarse
#: that the facets catch the eye more than the event.
MIN_SPAN = 4.0
MIN_BW = 100.0
#: Time window from which the noise floor is estimated - independent of how
#: much is shown.
#:
#: The floor is estimated per bin as a low quantile over time, and this
#: estimate needs rows.  Measured on a real night, it scatters over the bins
#: by 1.44 dB if only 53 rows are available, but by only 0.50 dB with 703 -
#: and since the true floor is practically constant over a hundred hertz,
#: this scatter is pure estimation error.  On the surface it looks like
#: structure: a rugged mountain range of noise in which single bins stand
#: several dB too high because their floor came out too low.  A cropped
#: window would do this to itself.
FLOOR_SPAN = 60.0


def fit(duration: float, f_min: float, f_max: float, pad: float = PAD,
        min_span: float = MIN_SPAN,
        min_bw: float = MIN_BW) -> tuple[float, float, float]:
    """Window from the extent of the event: (span, center, width).

    A fixed window of 20 s and 1200 Hz shows a typical echo as a needle:
    measured on the own data, an underdense echo lasts 0.8 to 1.5 s and is 2
    to 12 Hz wide - that is 4 percent of the time axis and one percent of
    the frequency axis.  One sees *that* there is something, but not what it
    looks like.

    Cropped, the same echo covers half the surface, and rise, decay and
    Doppler drift become readable.  The price is a coarser surface - the row
    rate of the archive is the same, after all -, but that is the actual
    resolution of the measurement and no degradation.
    """
    span = max(min_span, duration * (1.0 + 2.0 * pad))
    centre = (f_min + f_max) / 2.0
    width = max(min_bw, (f_max - f_min) * (1.0 + 2.0 * pad))
    return span, centre, width


def window(target: str | Path, t_center: float, span: float,
           bw: float | None = None, f_center: float = 0.0
           ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fetch a window from the archive: (times, powers, frequencies).

    ``f_center`` shifts the frequency section.  Without it, it would always
    lie around 0 Hz, and an echo at -400 Hz would drop out with every narrow
    band - precisely when one wants to look closely.
    """
    half = span / 2.0
    for path in find_archives(target):
        reader = ArchiveReader(path)
        if reader.rows == 0:
            continue
        # First the time stamps, then - and only on a hit - the data. The
        # other way round, every skipped hour would cost a full second, and
        # a daily report with a dozen images half a minute.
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
    """Floor per bin from a wide time window - for :func:`render`.

    Separate from the section shown, so that cropping does not degrade the
    estimate (see :data:`FLOOR_SPAN`).  Returns ``None`` if the archive does
    not cover the time - then ``render`` estimates from what it has.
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
    """Draw the surface.  The height is the SNR, not the raw level.

    The raw level carries the tilt of the band and the absolute reception
    level - both say nothing about the event and make two images impossible
    to compare.  Above the noise, however, the height is exactly the
    quantity in question.

    ``floor`` accepts a floor estimate obtained elsewhere - see
    :func:`noise_floor`.  Without it the floor is estimated from the data
    passed, which is noticeably less accurate for a short section.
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

    # Cut off at the median towards the bottom.  The *downward* outliers of
    # the noise carry no information but reach down to -25 dB; uncut, they
    # form a curtain and use up half of the height range the event needs.
    # Nothing is touched towards the top.
    base = float(np.median(snr))
    snr = np.maximum(snr, base)

    cmap = ListedColormap(colormaps.lut(colormap) / 255.0)
    top = max(12.0, float(snr.max()) + 1.0)
    ink = "#ffffff" if dark else "#000000"
    fig = plt.figure(figsize=(13.0, 6.4), dpi=110)
    ax = fig.add_subplot(projection="3d")
    if dark:
        # Black background: the lower end of inferno is almost black itself,
        # the noise carpet gets lost in it and the peak stands free.  That
        # is precisely what the classic view lives on.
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
        # Thin pole at the location of the event - in 3D one would not find
        # it again otherwise.
        mf, mt = mark
        ax.plot([mf, mf], [mt, mt], [base, top], color="#39ff14", lw=1.0,
                alpha=0.9)

    ax.set_xlim(float(x[0]), float(x[-1]))
    ax.set_ylim(float(y[0]), float(y[-1]))
    # Some air below the surface.  After cutting, its bottom lies exactly on
    # ``base`` - and thus at the same height as the lower axis line. The two
    # then fight pixel by pixel over who is in front, and the axis appears
    # dashed.  A gap of one percent settles the fight without the surface
    # visibly floating.
    ax.set_zlim(base - 0.04 * (top - base), top)
    # Few ticks at round values.  The default goes by the axis length in
    # inches and sets more than a dozen ticks for a cropped window - then
    # there is more labeling in the picture than surface, and values like
    # 17.5 dB read like a precision that is none. The steeper the view, the
    # shorter the height axis appears - at 75 degrees it is only just under
    # a third as long as at 34.  Without fewer ticks the dB values would
    # then lie on top of each other.
    z_bins = 5 if view[0] < 50 else (4 if view[0] < 68 else 3)
    for axis, integer, nbins in ((ax.xaxis, True, 5), (ax.yaxis, False, 5),
                                 (ax.zaxis, True, z_bins)):
        # 2.5 belongs here: without it the full band of 1200 Hz gets only
        # three ticks (-500, 0, 500), with it five.  It has no effect on the
        # narrow windows.
        axis.set_major_locator(
            MaxNLocator(nbins=nbins, steps=[1, 2, 2.5, 5, 10],
                        integer=integer))
    ax.set_xlabel(tr("Offset / Hz"), labelpad=12)
    ax.set_ylabel(tr("Time / s"), labelpad=12)
    ax.set_zlabel("SNR / dB", labelpad=6)
    ax.view_init(elev=view[0], azim=view[1])
    # Make the surface large.  A 3D axis by itself keeps plenty of distance
    # on all sides: measured, only 12 percent of the pixels carried data,
    # the rest was margin and labels.  Both together - the axes over the
    # whole figure and the zoom within the axes - bring that to 21 percent.
    # More than 1.4 is not worth it: then the surface no longer gets larger,
    # only the image. The height grows with the viewing angle - but only by
    # half.  Fully compensated (with 1/cos) the surface would be a tower at
    # 75 degrees; not compensated at all, the height information disappears,
    # which is what this is about.
    stretch = min(2.0, float(np.sqrt(
        np.cos(np.radians(REF_ELEV))
        / max(np.cos(np.radians(view[0])), 0.05))))
    # The base gets the aspect ratio of the measurement: a waterfall row is
    # drawn as long as a frequency bin is wide.  A fixed ratio would
    # otherwise depend on the crop - for a narrow window it happened to be
    # right (1.53 drawn against 1.48 in cells), for an echo with a Doppler
    # span it was off by a factor of 2 (1.53 against 3.09), and the same
    # event looked longer or wider than it is, depending on the window.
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
    """Like :func:`figure`, but straight into a file.

    ``path`` may also be an open buffer - then set ``fmt="png"``. The daily
    report needs the bytes, not the file.
    """
    import matplotlib.pyplot as plt

    fig = figure(*args, **kwargs)
    fig.savefig(path, format=fmt, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close(fig)
    return path if hasattr(path, "write") else Path(path)

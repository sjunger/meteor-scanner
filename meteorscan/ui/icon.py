"""Program icon - drawn instead of shipped.

An icon as a PNG in the repository would be dead weight: it would have to be
there in every size, and if the coloring changes it no longer fits.  Here it
is instead created on demand from the same colors the waterfall uses - in
exactly the edge length needed at the moment.

Three outputs are possible:

* **PNG** in any size - for the window and dock icon at run time
  (:func:`pixels`),
* **ICNS** for a macOS application bundle (:func:`write_icns`),
* **ICO** for Windows (:func:`write_ico`).

The module works without Qt.  It can thus also be tested headless and called
from a script without a window being created.
"""
from __future__ import annotations

import io
import struct
from pathlib import Path

import numpy as np

from . import colormaps

#: Accent color of the report and the interface.
ACCENT = (255, 115, 0)

#: Four times the resolution when drawing, scaled down afterwards.  That is
#: the cheapest way to smooth edges - PIL has no antialiasing when filling
#: polygons.
SUPER = 4

#: Image types of an ICNS container that take PNG, with their edge length.
#: macOS needs no more; it calculates the sizes in between itself.
ICNS_TYPES = {
    b"ic11": 32,     # 16 pt on Retina
    b"ic12": 64,     # 32 pt on Retina
    b"ic07": 128,
    b"ic08": 256,
    b"ic09": 512,
    b"ic10": 1024,   # 512 pt on Retina
}


def _rounded_mask(size: int, radius: float):
    from PIL import Image, ImageDraw
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def _background(size: int, colormap: str):
    """Gradient from the lower third of the color table.

    The waterfall shows noise in exactly these tones; the icon picks them up
    so that it does not look out of place next to the window.
    """
    from PIL import Image
    table = colormaps.lut(colormap, 256).astype(np.float32)
    # Dark at the top, the tone of the noise carpet at the bottom - as in
    # the waterfall, where new rows come in at the top.
    ramp = np.linspace(0.02, 0.30, size, dtype=np.float32) * 255.0
    low = np.floor(ramp).astype(int).clip(0, 255)
    high = np.minimum(low + 1, 255)
    frac = (ramp - low)[:, None]
    column = table[low] * (1.0 - frac) + table[high] * frac
    return Image.fromarray(
        np.repeat(column[:, None, :], size, axis=1).astype(np.uint8), "RGB")


def _streak(size: int, boost: float = 1.0):
    """The meteor: a tapering streak with a hot head.

    Horizontal would be closer to what the waterfall shows - there a track
    stands vertically at a fixed frequency.  As a symbol, however, the
    slanted one still reads as a meteor at 32 pixels, the vertical one does
    not.

    The result is RGBA and is later *laid on top*, not added: orange added
    to blue gives pink, and a pink meteor would be a calculation error, not
    a design.
    """
    from PIL import Image, ImageDraw, ImageFilter

    trail = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(trail)

    head = np.array([0.665, 0.665]) * size
    tail = np.array([0.135, 0.135]) * size
    unit = (head - tail) / float(np.hypot(*(head - tail)))
    normal = np.array([-unit[1], unit[0]])
    # The tail runs a little beyond the head: its blunt end then disappears
    # in the glow and is not visibly cut off.
    along = head + unit * 0.045 * size - tail

    # The tail tapers towards the end: many short trapezoids instead of one
    # polygon, so that width and brightness decrease steadily over the
    # length.  Behind the head the width goes back to zero as a semicircle -
    # a tail cut off straight would otherwise stick out of the glow as a
    # wedge.
    share = float(np.hypot(*(head - tail)) / np.hypot(*along))
    width = 0.062 * size * boost

    def half(a: float) -> float:
        if a <= share:
            return width * (a / share) ** 2
        rest = (a - share) / (1.0 - share)
        return width * float(np.sqrt(max(0.0, 1.0 - rest * rest)))

    steps = 128
    for i in range(steps):
        a, b = i / steps, (i + 1) / steps
        pa, pb = tail + along * a, tail + along * b
        draw.polygon([tuple(pa + normal * half(a)), tuple(pb + normal * half(b)),
                      tuple(pb - normal * half(b)), tuple(pa - normal * half(a))],
                     fill=int(255 * min(1.0, (a / share) ** 2)))

    trail = trail.filter(ImageFilter.GaussianBlur(0.008 * size))
    layer = Image.new("RGBA", (size, size), ACCENT + (0,))
    layer.putalpha(trail)

    # The head glows out to white: that is where the energy is, and a white
    # dot stays visible even at an edge length of 16 pixels.  Calculated
    # instead of drawn - three circles on top of each other leave visible
    # edges even after blurring.
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    dist = np.hypot(xx - head[0], yy - head[1]) / size
    halo = np.exp(-(dist / (0.076 * boost)) ** 2)
    core = 1.0 / (1.0 + (dist / (0.030 * boost)) ** 8)
    white = 1.0 / (1.0 + (dist / (0.017 * boost)) ** 6)

    rgb = (np.array(ACCENT, dtype=np.float32)[None, None, :]
           + (np.float32(255.0) - np.array(ACCENT, dtype=np.float32))
           * white[:, :, None])
    alpha = np.clip(0.85 * halo + core, 0.0, 1.0) * 255.0
    glow = Image.fromarray(
        np.dstack([rgb, alpha[:, :, None]]).astype(np.uint8), "RGBA")
    layer.alpha_composite(glow)
    return layer


def render(size: int = 512, source: str | Path | None = None,
           colormap: str = "sdr"):
    """The icon as a ``PIL.Image`` in RGBA.

    ``source`` puts an image of your own on the background instead of
    drawing the meteor - it is fitted, not distorted.
    """
    from PIL import Image, ImageDraw

    big = max(64, int(size)) * SUPER
    out = _background(big, colormap).convert("RGBA")

    if source:
        art = Image.open(source).convert("RGBA")
        # Fit it with a margin, so that nothing is cut off at the rounded
        # corner.
        inner = int(big * 0.76)
        art.thumbnail((inner, inner), Image.LANCZOS)
        out.alpha_composite(art, ((big - art.width) // 2,
                                  (big - art.height) // 2))
    else:
        # Below 64 pixels a head drawn to scale disappears when scaled down:
        # at an edge length of 16 pixels the white-hot core would be a
        # quarter of a pixel wide and average with the dark background to a
        # dull gray.  That is why it grows relatively the smaller the target
        # is.
        boost = 1.0 if size >= 64 else 1.0 + (64 - size) / 64.0 * 0.9
        out.alpha_composite(_streak(big, boost))
    radius = big * 0.22
    out.putalpha(_rounded_mask(big, radius))

    # Fine light edge - without it the icon blurs into a dark background.
    edge = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle(
        (0, 0, big - 1, big - 1), radius=radius, outline=(255, 255, 255, 38),
        width=max(1, int(big * 0.008)))
    out.alpha_composite(edge)
    return out.resize((int(size), int(size)), Image.LANCZOS)


def pixels(size: int = 512, source: str | Path | None = None,
           colormap: str = "sdr") -> bytes:
    """The icon as PNG bytes - for ``QPixmap.loadFromData``."""
    buf = io.BytesIO()
    render(size, source, colormap).save(buf, "PNG")
    return buf.getvalue()


def write_png(path: str | Path, size: int = 512,
              source: str | Path | None = None,
              colormap: str = "sdr") -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pixels(size, source, colormap))
    return out


def write_icns(path: str | Path, source: str | Path | None = None,
               colormap: str = "sdr") -> Path:
    """ICNS for macOS - without ``iconutil``, without a temporary folder.

    The format is a container: identifier, total length, then for each entry
    four characters of type, four bytes of length and the PNG data.  That
    can be written in ten lines and then also works where Apple's developer
    tools are missing.
    """
    blocks = []
    for tag, edge in ICNS_TYPES.items():
        data = pixels(edge, source, colormap)
        blocks.append(tag + struct.pack(">I", len(data) + 8) + data)
    body = b"".join(blocks)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"icns" + struct.pack(">I", len(body) + 8) + body)
    return out


def write_ico(path: str | Path, source: str | Path | None = None,
              colormap: str = "sdr") -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sizes = [16, 32, 48, 64, 128, 256]
    render(256, source, colormap).save(
        out, "ICO", sizes=[(s, s) for s in sizes])
    return out

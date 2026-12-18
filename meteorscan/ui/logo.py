"""Default logo of the daily report - drawn instead of painted.

The report header shows the logo of the station from ``[station] logo``. If
there is nothing, the space stays empty - and a report without any mark
looks like a printout, not like a measurement record.  This module provides
the default that then steps in.

As with the program icon it is made from colors instead of an image file: if
the accent color changes, the logo still fits.  Unlike the icon, however, it
is written *once* to ``assets/logo.png`` and shipped - it needs only one
size, and the report should get by without an installed font:

    python -c "from meteorscan.ui.logo import write_png; write_png()"

The design is the word mark ``meteorscan`` in two colors - ``meteor`` in the
text color of the report, ``scan`` in the accent -, preceded by the meteor
from :mod:`meteorscan.ui.icon`.  The same mark is the favicon in the tab;
that both carry the same sign is intended.
"""
from __future__ import annotations

from pathlib import Path

from ..report.theme import DARK, Theme
from .icon import SUPER, _streak

#: Height of the delivered file.  The report shows the logo with ``height:
#: 44px``; 112 leaves enough reserve for displays with double pixel density
#: and is also the height common word marks have.
HEIGHT = 112

#: Share of the height: font size, meteor, distance between the two.  The
#: three values are tuned to the display in the header, not to the file -
#: they were measured at 44 pixels, where below 0.6 the meteor turns into a
#: smear and above 0.8 it crushes the text.
FONT_SCALE = 0.40
MARK_SCALE = 0.72
GAP_SCALE = 0.16

#: Font candidates in descending order of suitability.  The report sets its
#: text in ``-apple-system, ..., Helvetica, Arial``; the word mark uses the
#: same family so that it does not look out of place in the header.
FONTS = (
    ("/System/Library/Fonts/HelveticaNeue.ttc", 10),   # Medium
    ("/System/Library/Fonts/Helvetica.ttc", 0),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
    ("/Library/Fonts/Arial.ttf", 0),
    ("C:/Windows/Fonts/arial.ttf", 0),
)


def _font(px: int):
    from PIL import ImageFont

    for path, index in FONTS:
        try:
            return ImageFont.truetype(path, px, index=index)
        except OSError:
            continue
    # The built-in font cannot be scaled; the result is not pretty, but
    # there is one at all - better than aborting.
    return ImageFont.load_default()


def _mark(height: int):
    """The meteor from the program icon, cropped tightly to its glow.

    ``_streak`` draws into a square because the icon is one; here there
    would be empty space to the left and below that pulls the logo apart. It
    is therefore drawn three times too large and then cut back to the
    visible area.
    """
    from PIL import Image

    art = _streak(height * 3, 1.0)
    art = art.crop(art.getbbox())
    width = max(1, round(art.width * height / art.height))
    return art.resize((width, height), Image.LANCZOS)


def _rgb(colour: str) -> tuple[int, int, int]:
    raw = colour.lstrip("#")[:6]
    return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))


def render(height: int = HEIGHT, theme: Theme = DARK):
    """The logo as a ``PIL.Image`` in RGBA, with a transparent background.

    ``theme`` colors word mark and meteor.  On a light background the text
    color of the dark report (``#e6e8ea``) would be invisible at 1.23:1, and
    a compromise gray would reach only 3.98:1 on both backgrounds - hence
    really two versions instead of one that suits neither.
    """
    from PIL import Image, ImageDraw

    big = int(height) * SUPER
    font = _font(int(big * FONT_SCALE))
    parts = (("meteor", _rgb(theme.text)),
             ("scan", _rgb(theme.accent)))

    ruler = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    text_w = int(sum(ruler.textlength(s, font=font) for s, _ in parts))
    # Measure across the whole word, not per part: otherwise "scan" aligns
    # to its own top edge and sits higher than "meteor".
    box = ruler.textbbox((0, 0), "".join(s for s, _ in parts), font=font)

    mark = _mark(int(big * MARK_SCALE))
    gap = int(big * GAP_SCALE)
    width = mark.width + gap + text_w + int(big * 0.04)

    out = Image.new("RGBA", (width, big), (0, 0, 0, 0))
    out.alpha_composite(mark, (0, (big - mark.height) // 2))

    draw = ImageDraw.Draw(out)
    x = mark.width + gap
    y = (big - (box[3] - box[1])) // 2 - box[1]
    for text, colour in parts:
        draw.text((x, y), text, font=font, fill=colour + (255,))
        x += draw.textlength(text, font=font)

    return out.resize((round(width / SUPER), int(height)), Image.LANCZOS)


def write_png(path: str | Path = "assets/logo.png",
              height: int = HEIGHT, theme: Theme = DARK) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    render(height, theme).save(out, "PNG", optimize=True)
    return out


def write_pair(path: str | Path = "assets/logo.png",
               height: int = HEIGHT,
               accent: str = "orange") -> tuple[Path, Path]:
    """Both versions: ``logo.png`` and next to it ``logo-light.png``.

    The report finds the light sibling image by exactly this naming rule -
    see :func:`meteorscan.report.daily._logo_for`.

    ``accent`` colors the word part ``scan`` and has to match the
    configuration by hand: the logo is a file, the report cannot recolor it.
    Whoever changes ``[report] accent`` generates it again.
    """
    from ..report.theme import LIGHT

    dunkel = Path(path)
    hell = dunkel.with_name(f"{dunkel.stem}-light{dunkel.suffix}")
    return (write_png(dunkel, height, DARK.with_accent(accent)),
            write_png(hell, height, LIGHT.with_accent(accent)))

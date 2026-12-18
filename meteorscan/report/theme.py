"""Color palettes of the daily report - light and dark.

The report is a single file that loads nothing later; a switch at run time
would thus be either JavaScript or nothing at all.  Both would be a pity:
whoever prints the report or reads it in a light window does not want a
black box, and whoever measures at night does not want a white one.

Hence three modes (:class:`~meteorscan.config.ReportConfig`):

``dark``
    As before.  One palette, one set of charts.
``light``
    Light background, dark text.  Also just one set.
``auto``
    Both palettes as CSS variables, switched via
    ``prefers-color-scheme``.  The charts are raster images and cannot
    follow - they are therefore in the report twice, and the CSS hides
    the wrong set.  Measured, all charts together take 243 kB of 29.8 MB,
    that is 0.84 percent; next to the recordings the second set does not
    matter.

The colors are not chosen freely but checked for contrast - :func:`contrast`
calculates it according to WCAG, and the self-test lets nothing pass that is
below 4.5:1 for text.  The accent ``#ff7300`` reaches only 2.73:1 on white
and is unusable there as a text color; the light palette therefore uses a
darkened orange (``#b85000``, 5.02:1 on white and 4.63:1 on the tile
surface).
"""
from __future__ import annotations

from dataclasses import dataclass, field


def _linear(value: float) -> float:
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def luminance(colour: str) -> float:
    """Relative luminance according to WCAG 2.1, 0 (black) to 1 (white)."""
    raw = colour.lstrip("#")[:6]
    rgb = [int(raw[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    r, g, b = (_linear(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(front: str, back: str) -> float:
    """Contrast ratio of two colors, 1:1 to 21:1."""
    a, b = luminance(front), luminance(back)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


@dataclass(frozen=True)
class Theme:
    """One set of colors for HTML *and* charts.

    The fields are named after their role, not their looks - ``surface`` is
    the raised area, whether it is lighter or darker than the background.
    Only that way can the same template be used for both palettes without
    the names lying in the light one.
    """
    name: str
    #: Page background and, in the charts, the area inside the axes.
    bg: str
    #: Raised areas: tiles, chart frames, recordings.  At the same time the
    #: background of the chart figure outside the axes.
    surface: str
    #: One more level: the small buttons on the recordings.
    surface2: str
    #: Borders and dividing lines.
    line: str
    #: The finer dividing lines between table rows.
    line_soft: str
    #: Body text.
    text: str
    #: Secondary text: labels, second-order headings.
    muted: str
    #: Event numbers, footer.
    faint: str
    #: The faintest hint, just above the limit of visibility.
    dim: str
    #: Accent - links, border on hover, active buttons.
    accent: str
    #: Text *on* the accent.
    on_accent: str
    #: Raised area with opacity - the paging buttons of the large view lie
    #: on it and should let the image below shine through.
    surface_veil: str
    #: Background of the large view, with the opacity at the end.
    veil: str
    #: Drop shadow below the large image.
    shadow: str
    #: Color per event class.  Has to be kept separately: the dark values
    #: are almost all so light that they disappear on white.
    kinds: dict[str, str] = field(default_factory=dict)

    @property
    def dark(self) -> bool:
        return luminance(self.bg) < 0.5

    def with_accent(self, name: str) -> "Theme":
        """The same palette with a different accent color.

        ``on_accent`` is determined anew instead of being kept: the text
        *on* the accent has to hold its own against it, and what is right on
        orange is not right on violet.  The one of the two base colors with
        more contrast is chosen.
        """
        from dataclasses import replace

        tone = ACCENTS[accent_name(name)][0 if self.dark else 1]
        auf = max(("#14161a", "#ffffff"), key=lambda c: contrast(c, tone))
        return replace(self, accent=tone, on_accent=auf)

    def css_vars(self) -> str:
        """The palette as CSS variables, without an enclosing block."""
        pairs = [
            ("bg", self.bg), ("surface", self.surface),
            ("surface2", self.surface2), ("line", self.line),
            ("line-soft", self.line_soft), ("text", self.text),
            ("muted", self.muted), ("faint", self.faint), ("dim", self.dim),
            ("accent", self.accent), ("on-accent", self.on_accent),
            ("surface-veil", self.surface_veil),
            ("veil", self.veil), ("shadow", self.shadow),
        ]
        pairs += [(f"kind-{k}", v) for k, v in self.kinds.items()]
        return " ".join(f"--{k}: {v};" for k, v in pairs)


#: The original version, unchanged - so that existing reports look the same
#: when generated again.
DARK = Theme(
    name="dark",
    bg="#14161a", surface="#1c1f25", surface2="#22262e",
    line="#2a2e36", line_soft="#21242b",
    text="#e6e8ea", muted="#9aa0a8", faint="#6c7480", dim="#4a4f57",
    accent="#ff7300", on_accent="#14161a",
    surface_veil="#1c1f25cc", veil="#0b0c0eee", shadow="#000a",
    kinds={
        "underdense": "#e9edf2", "overdense": "#ffd166",
        "head_echo": "#4cc9f0", "aircraft": "#8d99ae",
        "carrier": "#6c7480", "noise": "#c77dff",
    },
)

#: The light counterpart.  No pure white as the background of the tiles: on
#: a white page they would be invisible, which is why ``surface`` is
#: *darker* than ``bg`` here - the role stays, the direction turns around.
LIGHT = Theme(
    name="light",
    bg="#ffffff", surface="#f4f6f9", surface2="#e8ecf2",
    line="#d4d9e1", line_soft="#e6e9ef",
    text="#14161a", muted="#525a67", faint="#6f7885", dim="#9aa2ae",
    accent="#b85000", on_accent="#ffffff",
    surface_veil="#f4f6f9cc", veil="#e9ecf0f2", shadow="#0003",
    kinds={
        "underdense": "#333b47", "overdense": "#8a5a00",
        "head_echo": "#0b6f96", "aircraft": "#4f5b6d",
        "carrier": "#77808d", "noise": "#7326ad",
    },
)

THEMES = {"dark": DARK, "light": LIGHT}

#: Selectable accent colors, for each hue one version for dark and one for
#: light.  Both were searched for, not picked: for each hue the search takes
#: the *most saturated* version whose contrast on the tile surface matches
#: that of the existing orange (6.06:1 dark, 4.63:1 light).  That way all
#: eight carry the same visual weight, and none falls below 4.5:1 - not even
#: on the lighter of the two backgrounds, which sets the stricter condition
#: in each case.
#:
#: Red and violet do not reach this level at full saturation - their own
#: brightness is too low (red enters the luminance with 0.2126, green with
#: 0.7152).  In the dark scheme they are therefore desaturated, not
#: darkened; that costs color, but not legibility.
ACCENTS: dict[str, tuple[str, str]] = {
    "orange":  ("#ff7300", "#b85000"),
    "blue":    ("#429eff", "#046ede"),
    "green":   ("#04b55c", "#038242"),
    "red":     ("#ff6e63", "#e01304"),
    "magenta": ("#ff5cc3", "#d60489"),
    "cyan":    ("#04acc9", "#037c91"),
    "violet":  ("#be7dff", "#962eff"),
    "gray":    ("#949db0", "#69707d"),
}

#: German names next to the English ones: configurations from before the
#: translation stay valid.
ACCENT_ALIASES = {
    "blau": "blue", "gruen": "green", "gr\u00fcn": "green", "rot": "red",
    "violett": "violet", "purple": "violet", "grau": "gray", "grey": "gray",
}


def accent_name(name: str) -> str:
    """Canonical name of an accent color; raises for unknown ones."""
    key = (name or "orange").strip().lower()
    key = ACCENT_ALIASES.get(key, key)
    if key not in ACCENTS:
        raise ValueError(
            f"Unknown accent color {name!r} - allowed are "
            + ", ".join(ACCENTS))
    return key

#: Modes that ``[report] theme`` accepts.
MODES = ("dark", "light", "auto")


def resolve(mode: str, accent: str = "orange") -> tuple[Theme, Theme | None]:
    """``(base palette, counter palette)`` for a mode.

    The counter palette is set only for ``auto``; it goes into the CSS under
    ``prefers-color-scheme`` and gets a second set of charts. The base is
    ``dark``: if a browser states no preference at all, the report stays the
    way it has always been.
    """
    tone = accent_name(accent)
    key = (mode or "dark").strip().lower()
    if key == "auto":
        return DARK.with_accent(tone), LIGHT.with_accent(tone)
    if key not in THEMES:
        raise ValueError(
            f"Unknown color scheme {mode!r} - allowed are "
            + ", ".join(MODES))
    return THEMES[key].with_accent(tone), None

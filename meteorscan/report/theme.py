"""Farbpaletten des Tagesberichts - hell und dunkel.

Der Bericht ist eine einzelne Datei ohne Nachladen; ein Umschalter zur
Laufzeit waere also entweder Javascript oder gar nichts.  Beides waere
schade: wer den Bericht ausdruckt oder in einem hellen Fenster liest, will
keinen schwarzen Kasten, und wer nachts misst, keinen weissen.

Darum drei Betriebsarten (:class:`~meteorscan.config.ReportConfig`):

``dark``
    Wie bisher.  Eine Palette, ein Satz Diagramme.
``light``
    Heller Grund, dunkle Schrift.  Ebenfalls nur ein Satz.
``auto``
    Beide Paletten als CSS-Variablen, umgeschaltet ueber
    ``prefers-color-scheme``.  Die Diagramme sind Rasterbilder und koennen
    nicht mitwandern - sie stecken deshalb doppelt im Bericht, und das CSS
    blendet den falschen Satz aus.  Gemessen kosten alle Diagramme
    zusammen 243 kB von 29,8 MB, also 0,84 Prozent; der Doppelsatz faellt
    neben den Aufnahmen nicht ins Gewicht.

Die Farben sind nicht frei gewaehlt, sondern gegen den Kontrast geprueft -
:func:`contrast` rechnet ihn nach WCAG aus, und der Selbsttest laesst
nichts durch, was unter 4,5:1 fuer Text liegt.  Der Akzent ``#ff7300``
kommt auf Weiss nur auf 2,73:1 und ist dort als Schriftfarbe unbrauchbar;
die helle Palette nimmt darum ein abgedunkeltes Orange (``#b85000``,
5,02:1 auf Weiss und 4,63:1 auf der Kachelflaeche).
"""
from __future__ import annotations

from dataclasses import dataclass, field


def _linear(value: float) -> float:
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def luminance(colour: str) -> float:
    """Relative Helligkeit nach WCAG 2.1, 0 (schwarz) bis 1 (weiss)."""
    raw = colour.lstrip("#")[:6]
    rgb = [int(raw[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    r, g, b = (_linear(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(front: str, back: str) -> float:
    """Kontrastverhaeltnis zweier Farben, 1:1 bis 21:1."""
    a, b = luminance(front), luminance(back)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


@dataclass(frozen=True)
class Theme:
    """Ein Satz Farben fuer HTML *und* Diagramme.

    Die Felder sind nach ihrer Rolle benannt, nicht nach ihrem Aussehen -
    ``surface`` ist die erhabene Flaeche, ob sie nun heller oder dunkler
    als der Grund ist.  Nur so laesst sich dieselbe Vorlage fuer beide
    Paletten benutzen, ohne dass die Namen in der hellen luegen.
    """
    name: str
    #: Seitengrund und, in den Diagrammen, die Flaeche innerhalb der Achsen.
    bg: str
    #: Erhabene Flaechen: Kacheln, Diagrammrahmen, Aufnahmen.  Zugleich der
    #: Grund der Diagramm-Figur ausserhalb der Achsen.
    surface: str
    #: Noch eine Stufe: die kleinen Knoepfe an den Aufnahmen.
    surface2: str
    #: Rahmen und Trennlinien.
    line: str
    #: Die feineren Trennlinien zwischen Tabellenzeilen.
    line_soft: str
    #: Fliesstext.
    text: str
    #: Nebentext: Beschriftungen, Ueberschriften zweiter Ordnung.
    muted: str
    #: Ereignisnummern, Fusszeile.
    faint: str
    #: Der leiseste Hinweis, direkt ueber der Sichtbarkeitsgrenze.
    dim: str
    #: Akzent - Verweise, Umrandung beim Ueberfahren, aktive Knoepfe.
    accent: str
    #: Schrift *auf* dem Akzent.
    on_accent: str
    #: Erhabene Flaeche mit Deckkraft - die Blaetterknoepfe der Grossansicht
    #: liegen darauf und sollen das Bild darunter durchscheinen lassen.
    surface_veil: str
    #: Grund der Grossansicht, mit Deckkraft am Ende.
    veil: str
    #: Schlagschatten unter dem grossen Bild.
    shadow: str
    #: Farbe je Ereignisklasse.  Muss getrennt gefuehrt werden: die dunklen
    #: Werte sind fast alle so hell, dass sie auf Weiss verschwinden.
    kinds: dict[str, str] = field(default_factory=dict)

    @property
    def dark(self) -> bool:
        return luminance(self.bg) < 0.5

    def with_accent(self, name: str) -> "Theme":
        """Dieselbe Palette mit einer anderen Akzentfarbe.

        ``on_accent`` wird dabei neu bestimmt statt uebernommen: die
        Schrift *auf* dem Akzent muss sich gegen ihn behaupten, und was
        auf Orange richtig ist, ist es auf Violett nicht.  Gewaehlt wird
        die kontrastreichere der beiden Grundfarben.
        """
        from dataclasses import replace

        ton = ACCENTS[accent_name(name)][0 if self.dark else 1]
        auf = max(("#14161a", "#ffffff"), key=lambda c: contrast(c, ton))
        return replace(self, accent=ton, on_accent=auf)

    def css_vars(self) -> str:
        """Die Palette als CSS-Variablen, ohne umschliessenden Block."""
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


#: Die bisherige Fassung, unveraendert - damit vorhandene Berichte beim
#: Neuerzeugen gleich aussehen.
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

#: Der helle Gegenpart.  Kein reines Weiss als Grund fuer die Kacheln: auf
#: einer weissen Seite waeren sie unsichtbar, deshalb ist ``surface`` hier
#: *dunkler* als ``bg`` - die Rolle bleibt, die Richtung dreht sich.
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

#: Waehlbare Akzentfarben, je Ton eine Fassung fuer dunkel und eine fuer
#: hell.  Beide sind gesucht, nicht gegriffen: das Suchverfahren nimmt zu
#: jedem Farbwinkel die *saettigste* Fassung, deren Kontrast auf der
#: Kachelflaeche dem des bestehenden Orange entspricht (6,06:1 dunkel,
#: 4,63:1 hell).  Dadurch wiegen alle acht optisch gleich schwer, und
#: keine faellt unter 4,5:1 - auch nicht auf dem helleren der beiden
#: Gruende, der jeweils die schaerfere Bedingung stellt.
#:
#: Rot und Violett kommen bei voller Saettigung nicht auf dieses Niveau -
#: ihre Eigenhelligkeit ist zu gering (Rot geht mit 0,2126 in die
#: Leuchtdichte ein, Gruen mit 0,7152).  Sie sind darum im dunklen Schema
#: entsaettigt, nicht abgedunkelt; das kostet Farbigkeit, aber nicht
#: Lesbarkeit.
ACCENTS: dict[str, tuple[str, str]] = {
    "orange":  ("#ff7300", "#b85000"),
    "blau":    ("#429eff", "#046ede"),
    "gruen":   ("#04b55c", "#038242"),
    "rot":     ("#ff6e63", "#e01304"),
    "magenta": ("#ff5cc3", "#d60489"),
    "cyan":    ("#04acc9", "#037c91"),
    "violett": ("#be7dff", "#962eff"),
    "grau":    ("#949db0", "#69707d"),
}

#: Englische Schreibweisen daneben - die Betriebsarten heissen ``dark`` und
#: ``light``, da soll ``accent = "blue"`` nicht am Namen scheitern.
ACCENT_ALIASES = {
    "blue": "blau", "green": "gruen", "gruen": "gruen", "grün": "gruen",
    "red": "rot", "violet": "violett", "purple": "violett",
    "grey": "grau", "gray": "grau",
}


def accent_name(name: str) -> str:
    """Kanonischer Name einer Akzentfarbe; wirft bei unbekannten."""
    key = (name or "orange").strip().lower()
    key = ACCENT_ALIASES.get(key, key)
    if key not in ACCENTS:
        raise ValueError(
            f"Unbekannte Akzentfarbe {name!r} - erlaubt sind "
            + ", ".join(ACCENTS))
    return key

#: Betriebsarten, die ``[report] theme`` annimmt.
MODES = ("dark", "light", "auto")


def resolve(mode: str, accent: str = "orange") -> tuple[Theme, Theme | None]:
    """``(Grundpalette, Gegenpalette)`` zu einer Betriebsart.

    Die Gegenpalette ist nur bei ``auto`` gesetzt; sie kommt ins CSS unter
    ``prefers-color-scheme`` und bekommt einen zweiten Satz Diagramme.
    Grund ist ``dark``: sagt ein Browser gar keine Vorliebe, bleibt der
    Bericht so, wie er immer war.
    """
    ton = accent_name(accent)
    key = (mode or "dark").strip().lower()
    if key == "auto":
        return DARK.with_accent(ton), LIGHT.with_accent(ton)
    if key not in THEMES:
        raise ValueError(
            f"Unbekanntes Farbschema {mode!r} - erlaubt sind "
            + ", ".join(MODES))
    return THEMES[key].with_accent(ton), None

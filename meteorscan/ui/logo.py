"""Standardlogo des Tagesberichts - gezeichnet statt gemalt.

Der Berichtskopf zeigt das Logo der Station aus ``[station] logo``.  Steht
dort nichts, bleibt der Platz leer - und ein Bericht ohne jede Marke sieht
aus wie ein Ausdruck, nicht wie ein Messprotokoll.  Dieses Modul liefert
die Vorgabe, die dann einspringt.

Wie beim Programmicon entsteht sie aus Farben statt aus einer Bilddatei:
aendert sich die Akzentfarbe, passt das Logo weiter.  Anders als das Icon
wird es allerdings *einmal* nach ``assets/logo.png`` geschrieben und
mitgeliefert - es braucht nur eine Groesse, und der Bericht soll ohne
installierte Schrift auskommen:

    python -c "from meteorscan.ui.logo import write_png; write_png()"

Der Entwurf ist die Wortmarke ``meteorscan``, zweifarbig - ``meteor`` in
der Schriftfarbe des Berichts, ``scan`` im Akzent -, davor der Meteor aus
:mod:`meteorscan.ui.icon`.  Dieselbe Marke steht als Favicon im Reiter;
dass beide dasselbe Zeichen tragen, ist Absicht.
"""
from __future__ import annotations

from pathlib import Path

from ..report.theme import DARK, Theme
from .icon import SUPER, _streak

#: Kantenhoehe der gelieferten Datei.  Der Bericht zeigt das Logo mit
#: ``height: 44px``; 112 laesst genug Reserve fuer Bildschirme mit doppelter
#: Punktdichte und ist zugleich die Hoehe, die gaengige Wortmarken haben.
HEIGHT = 112

#: Anteil der Hoehe: Schriftgrad, Meteor, Abstand zwischen beiden.  Die drei
#: Werte sind gegen die Anzeige im Kopf abgestimmt, nicht gegen die Datei -
#: gemessen wurde bei 44 Pixel, wo der Meteor unter 0.6 zur Schliere wird
#: und ueber 0.8 die Schrift erdrueckt.
FONT_SCALE = 0.40
MARK_SCALE = 0.72
GAP_SCALE = 0.16

#: Schriftkandidaten in absteigender Eignung.  Der Bericht setzt seinen Text
#: in ``-apple-system, ..., Helvetica, Arial``; die Wortmarke nimmt dieselbe
#: Familie, damit sie im Kopf nicht als Fremdkoerper steht.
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
    # Die eingebaute Schrift laesst sich nicht skalieren; das Ergebnis ist
    # unschoen, aber es entsteht ueberhaupt eines - besser als ein Abbruch.
    return ImageFont.load_default()


def _mark(height: int):
    """Der Meteor aus dem Programmicon, eng auf sein Leuchten beschnitten.

    ``_streak`` zeichnet in ein Quadrat, weil das Icon eines ist; hier
    stuende links und unten leerer Raum, der das Logo auseinanderzoege.
    Gezeichnet wird darum dreifach zu gross und danach auf den sichtbaren
    Bereich zurueckgeschnitten.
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
    """Das Logo als ``PIL.Image`` in RGBA, mit durchsichtigem Grund.

    ``theme`` faerbt Wortmarke und Meteor.  Auf hellem Grund waere die
    Schriftfarbe des dunklen Berichts (``#e6e8ea``) mit 1,23:1 unsichtbar,
    und ein Kompromissgrau kaeme auf beiden Gruenden nur auf 3,98:1 -
    darum wirklich zwei Fassungen statt einer, die es keiner recht macht.
    """
    from PIL import Image, ImageDraw

    big = int(height) * SUPER
    font = _font(int(big * FONT_SCALE))
    parts = (("meteor", _rgb(theme.text)),
             ("scan", _rgb(theme.accent)))

    ruler = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    text_w = int(sum(ruler.textlength(s, font=font) for s, _ in parts))
    # Ueber das ganze Wort messen, nicht je Teil: sonst richtet sich
    # "scan" an seiner eigenen Oberkante aus und sitzt hoeher als "meteor".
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
    """Beide Fassungen: ``logo.png`` und daneben ``logo-light.png``.

    Der Bericht sucht das helle Geschwisterbild ueber genau diese
    Namensregel - siehe :func:`meteorscan.report.daily._logo_for`.

    ``accent`` faerbt den Wortteil ``scan`` und muss von Hand zur
    Konfiguration passen: das Logo ist eine Datei, der Bericht kann sie
    nicht umfaerben.  Wer ``[report] accent`` aendert, erzeugt es neu.
    """
    from ..report.theme import LIGHT

    dunkel = Path(path)
    hell = dunkel.with_name(f"{dunkel.stem}-light{dunkel.suffix}")
    return (write_png(dunkel, height, DARK.with_accent(accent)),
            write_png(hell, height, LIGHT.with_accent(accent)))

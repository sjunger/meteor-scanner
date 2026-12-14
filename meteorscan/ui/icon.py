"""Programmicon - gezeichnet statt mitgeliefert.

Ein Icon als PNG im Repository waere totes Gewicht: es muesste in jeder
Groesse dabeiliegen, und aendert sich die Farbgebung, passt es nicht mehr.
Hier entsteht es stattdessen bei Bedarf aus denselben Farben, die auch der
Wasserfall benutzt - in genau der Kantenlaenge, die gerade gebraucht wird.

Drei Ausgaben sind moeglich:

* **PNG** in beliebiger Groesse - fuer das Fenster- und Dock-Icon zur
  Laufzeit (:func:`pixels`),
* **ICNS** fuer ein macOS-Programmpaket (:func:`write_icns`),
* **ICO** fuer Windows (:func:`write_ico`).

Das Modul kommt ohne Qt aus.  Es laesst sich damit auch kopflos pruefen und
aus einem Skript heraus aufrufen, ohne dass ein Fenster entsteht.
"""
from __future__ import annotations

import io
import struct
from pathlib import Path

import numpy as np

from . import colormaps

#: Akzentfarbe des Berichts und der Oberflaeche.
ACCENT = (255, 115, 0)

#: Vierfache Aufloesung beim Zeichnen, danach herunterrechnen.  Das ist der
#: billigste Weg zu weichen Kanten - PIL kennt kein Antialiasing beim
#: Fuellen von Polygonen.
SUPER = 4

#: Bildtypen eines ICNS-Containers, die PNG aufnehmen, mit ihrer Kantenlaenge.
#: Mehr braucht macOS nicht; die Zwischengroessen rechnet es selbst.
ICNS_TYPES = {
    b"ic11": 32,     # 16 pt auf Retina
    b"ic12": 64,     # 32 pt auf Retina
    b"ic07": 128,
    b"ic08": 256,
    b"ic09": 512,
    b"ic10": 1024,   # 512 pt auf Retina
}


def _rounded_mask(size: int, radius: float):
    from PIL import Image, ImageDraw
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def _background(size: int, colormap: str):
    """Verlauf aus dem unteren Drittel der Farbtabelle.

    Der Wasserfall zeigt Rauschen in genau diesen Toenen; das Icon nimmt sie
    auf, damit es neben dem Fenster nicht wie ein Fremdkoerper wirkt.
    """
    from PIL import Image
    table = colormaps.lut(colormap, 256).astype(np.float32)
    # Oben dunkel, unten der Ton des Rauschteppichs - wie im Wasserfall,
    # in dem neue Zeilen oben einlaufen.
    ramp = np.linspace(0.02, 0.30, size, dtype=np.float32) * 255.0
    low = np.floor(ramp).astype(int).clip(0, 255)
    high = np.minimum(low + 1, 255)
    frac = (ramp - low)[:, None]
    column = table[low] * (1.0 - frac) + table[high] * frac
    return Image.fromarray(
        np.repeat(column[:, None, :], size, axis=1).astype(np.uint8), "RGB")


def _streak(size: int, boost: float = 1.0):
    """Der Meteor: ein spitz zulaufender Strich mit heissem Kopf.

    Waagerecht waere naeher an dem, was der Wasserfall zeigt - dort steht
    eine Spur senkrecht bei fester Frequenz.  Als Sinnbild liest sich die
    Schraege aber auf 32 Pixel noch als Meteor, die Senkrechte nicht.

    Das Ergebnis ist RGBA und wird spaeter *aufgelegt*, nicht addiert:
    Orange auf Blau addiert ergibt Rosa, und ein rosa Meteor waere ein
    Rechenfehler, kein Entwurf.
    """
    from PIL import Image, ImageDraw, ImageFilter

    trail = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(trail)

    head = np.array([0.665, 0.665]) * size
    tail = np.array([0.135, 0.135]) * size
    unit = (head - tail) / float(np.hypot(*(head - tail)))
    normal = np.array([-unit[1], unit[0]])
    # Der Schweif laeuft ein Stueck ueber den Kopf hinaus: sein stumpfes
    # Ende verschwindet dann im Leuchten und schneidet nicht sichtbar ab.
    along = head + unit * 0.045 * size - tail

    # Der Schweif verjuengt sich zum Ende: viele kurze Trapeze statt eines
    # Polygons, damit Breite und Helligkeit ueber die Laenge stetig
    # abnehmen.  Hinter dem Kopf laeuft die Breite als Halbkreis wieder auf
    # null - ein gerade abgeschnittener Schweif steht sonst als Keil aus
    # dem Leuchten heraus.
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

    # Der Kopf leuchtet weiss aus: dort steckt die Energie, und ein weisser
    # Punkt bleibt auch bei 16 Pixel Kantenlaenge sichtbar.  Gerechnet statt
    # gezeichnet - drei uebereinandergelegte Kreise hinterlassen selbst nach
    # dem Weichzeichnen sichtbare Raender.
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
    """Das Icon als ``PIL.Image`` in RGBA.

    ``source`` legt ein eigenes Bild auf den Grund, statt den Meteor zu
    zeichnen - es wird eingepasst, nicht verzerrt.
    """
    from PIL import Image, ImageDraw

    big = max(64, int(size)) * SUPER
    out = _background(big, colormap).convert("RGBA")

    if source:
        art = Image.open(source).convert("RGBA")
        # Einpassen mit Rand, damit nichts an der abgerundeten Ecke
        # abgeschnitten wird.
        inner = int(big * 0.76)
        art.thumbnail((inner, inner), Image.LANCZOS)
        out.alpha_composite(art, ((big - art.width) // 2,
                                  (big - art.height) // 2))
    else:
        # Unter 64 Pixel verschwindet ein massstaeblich gezeichneter Kopf
        # beim Herunterrechnen: bei 16 Pixel Kantenlaenge waere der
        # weissgluehende Kern eine Viertelpixel breit und mittelte sich mit
        # dem dunklen Grund auf ein mattes Grau.  Darum waechst er relativ
        # mit, je kleiner das Ziel ist.
        boost = 1.0 if size >= 64 else 1.0 + (64 - size) / 64.0 * 0.9
        out.alpha_composite(_streak(big, boost))
    radius = big * 0.22
    out.putalpha(_rounded_mask(big, radius))

    # Feine helle Kante - ohne sie verschwimmt das Icon auf dunklem Grund.
    edge = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle(
        (0, 0, big - 1, big - 1), radius=radius, outline=(255, 255, 255, 38),
        width=max(1, int(big * 0.008)))
    out.alpha_composite(edge)
    return out.resize((int(size), int(size)), Image.LANCZOS)


def pixels(size: int = 512, source: str | Path | None = None,
           colormap: str = "sdr") -> bytes:
    """Das Icon als PNG-Bytes - fuer ``QPixmap.loadFromData``."""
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
    """ICNS fuer macOS - ohne ``iconutil``, ohne Zwischenordner.

    Das Format ist ein Container: Kennung, Gesamtlaenge, danach je Eintrag
    vier Zeichen Typ, vier Byte Laenge und die PNG-Daten.  Das laesst sich
    in zehn Zeilen schreiben und funktioniert dann auch dort, wo die
    Entwicklerwerkzeuge von Apple fehlen.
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

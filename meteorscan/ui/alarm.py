"""Akustischer Hinweis auf ein Ereignis - erzeugt statt mitgeliefert.

Wie beim Programmicon liegt hier keine Datei im Baum: der Ping entsteht
beim Start aus ein paar Zeilen Rechnung.  Das spart nicht nur Gewicht, es
macht ihn auch aenderbar - wer ihn hoeher, laenger oder leiser will, dreht
an einer Zahl statt eine WAV-Datei zu suchen.

Der Klang ist ein Glockenanschlag, kein Piepton: Grundton plus Oktave,
harter Einsatz, exponentieller Abfall.  Ein reiner Sinus mit hartem Anfang
knackt, und ein Dauerton waere bei einer durchwachten Nacht mit
hundertvierzig Meteoren unertraeglich.

Gespielt wird ueber ``QSoundEffect``.  Das braucht eine Datei, keinen
Puffer - der Ping wird darum einmal in das Temporaerverzeichnis
geschrieben und von dort geladen.  Er ist 28 kB gross.

Dieses Modul gehoert zur Oberflaeche.  Im kopflosen Lauf entsteht gar kein
Fenster, also auch kein Alarm; das ist keine Abfrage, sondern folgt daraus,
dass nur :class:`~meteorscan.ui.mainwindow.MainWindow` ihn anlegt.
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

#: Abtastrate des erzeugten Klangs.
RATE = 44_100

#: Grundton in Hz.  Hoch genug, um sich gegen Zimmerlautstaerke
#: durchzusetzen, tief genug, um nicht zu stechen.
TONE = 988.0

#: Pegel der Oktave darueber, relativ zum Grundton.  Sie gibt dem Ton den
#: glockenartigen Anschlag; allein waere der Grundton ein Signalton.
OVERTONE_DB = -14.0

#: Einschwingzeit.  Ohne sie beginnt die Schwingung mit einem Sprung, und
#: ein Sprung ist ein Knacken.
ATTACK = 0.004

#: Ausblendzeit.  Am Ende steht die Schwingung gemessen noch 35 dB unter
#: der Spitze - hoerbar wenig, aber ein Abbruch bleibt ein Abbruch.  Die
#: Rampe kostet nichts und macht das Ende so sauber wie den Anfang.
RELEASE = 0.012

#: Abklingzeitkonstante und Gesamtlaenge.  Nach ``LENGTH`` ist der Ton auf
#: rund -33 dB abgefallen; laenger zu rechnen brauchte nur Platz.
DECAY = 0.080
LENGTH = 0.320

#: Spitzenaussteuerung.  Ein Hinweiston soll auffallen, nicht erschrecken -
#: und die Reserve verhindert Uebersteuerung, wenn das System noch etwas
#: darauflegt.
PEAK = 0.5


def samples() -> np.ndarray:
    """Der Ping als ``float64`` zwischen -1 und 1."""
    t = np.arange(int(LENGTH * RATE)) / RATE
    ton = (np.sin(2 * np.pi * TONE * t)
           + 10.0 ** (OVERTONE_DB / 20.0) * np.sin(4 * np.pi * TONE * t))
    # Einschwingen als Viertelwelle des Kosinus: stetig in Wert *und*
    # Steigung, damit weder am Anfang noch am Uebergang etwas knackt.
    huelle = np.exp(-t / DECAY)
    ein = t < ATTACK
    huelle[ein] *= 0.5 * (1.0 - np.cos(np.pi * t[ein] / ATTACK))
    rest = t[-1] - t
    aus = rest < RELEASE
    huelle[aus] *= 0.5 * (1.0 - np.cos(np.pi * rest[aus] / RELEASE))
    welle = ton * huelle
    return welle / np.abs(welle).max() * PEAK


def write_wav(path: str | Path) -> Path:
    """Den Ping als 16-Bit-Mono-WAV schreiben."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = np.clip(samples() * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(str(out), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(RATE)
        fh.writeframes(data.tobytes())
    return out


def cache_file() -> Path:
    """Ablageort des erzeugten Pings."""
    import tempfile

    return Path(tempfile.gettempdir()) / "meteorscan-ping.wav"


class Alarm:
    """Der Hinweiston, an- und abschaltbar.

    Angelegt wird er immer, gespielt nur bei ``enabled``.  Schlaegt das
    Anlegen fehl - kein Audiogeraet, kein Multimedia-Backend -, bleibt das
    Objekt stumm und meldet es ueber :attr:`error`, statt den Scanner
    mitzureissen.  Ein fehlender Lautsprecher ist kein Grund, keine
    Meteore mehr zu zaehlen.
    """

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = bool(enabled)
        self.error: str | None = None
        self.played = 0
        self._effect = None
        try:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtMultimedia import QSoundEffect

            datei = write_wav(cache_file())
            self._effect = QSoundEffect()
            self._effect.setSource(QUrl.fromLocalFile(str(datei)))
            self._effect.setVolume(1.0)
        except Exception as fehler:                     # noqa: BLE001
            self.error = f"{type(fehler).__name__}: {fehler}"

    @property
    def available(self) -> bool:
        return self._effect is not None

    def play(self) -> bool:
        """Einmal anschlagen.  Gibt zurueck, ob wirklich gespielt wurde."""
        if not self.enabled or self._effect is None:
            return False
        # Ein noch laufender Anschlag wird abgeschnitten und neu begonnen -
        # bei einem Meteorstrom sollen die Toene nicht uebereinanderlaufen
        # und zu einem Dauerton verschmelzen.
        self._effect.stop()
        self._effect.play()
        self.played += 1
        return True


#: Kantenlaenge, in der die Glocke gezeichnet wird.  Qt skaliert das
#: Ergebnis auf die Knopfgroesse; vierfach zu zeichnen kostet nichts und
#: spart das Ausfransen auf Bildschirmen mit doppelter Punktdichte.
BELL = 64


def bell_icon(on: bool, colour: str = "#ff7300", off: str = "#8b9096"):
    """Die Glocke als ``QIcon`` - an oder aus.

    Gezeichnet statt mitgeliefert, wie das Programmicon.  Der ausgeschaltete
    Zustand ist nicht bloss blasser, sondern durchgestrichen: eine graue
    Glocke neben einer orangen liest sich als "gerade nicht dran", eine
    durchgestrichene als "aus".  Der Unterschied zaehlt, weil der Knopf
    still ist, solange nichts passiert - man sieht ihm sonst nicht an, ob
    er wirkt oder nur wartet.
    """
    from PyQt6 import QtCore, QtGui

    px = QtGui.QPixmap(BELL, BELL)
    px.fill(QtCore.Qt.GlobalColor.transparent)
    mal = QtGui.QPainter(px)
    mal.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    ton = QtGui.QColor(colour if on else off)

    # Der Koerper: eine Haube auf einem waagerechten Rand.  Als Pfad
    # gezeichnet und nicht aus Kreisen zusammengesetzt - ein Kreissegment
    # laesst an der Naht eine sichtbare Kante zurueck.
    weg = QtGui.QPainterPath()
    weg.moveTo(14, 40)
    weg.cubicTo(14, 20, 20, 15, 32, 13)
    weg.cubicTo(44, 15, 50, 20, 50, 40)
    stift = QtGui.QPen(ton, 4.4)
    stift.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    stift.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    mal.setPen(stift)
    mal.drawPath(weg)
    mal.drawLine(10, 42, 54, 42)          # Rand
    mal.drawLine(32, 9, 32, 13)           # Griff
    # Der Kloeppel: ein kleiner Bogen unter dem Rand.
    mal.drawArc(QtCore.QRectF(26, 44, 12, 12), 180 * 16, 180 * 16)

    if not on:
        # Der Strich bekommt einen durchsichtigen Saum, damit er sich vom
        # Koerper absetzt, ueber den er laeuft.
        mal.setCompositionMode(
            QtGui.QPainter.CompositionMode.CompositionMode_Clear)
        mal.setPen(QtGui.QPen(QtCore.Qt.GlobalColor.transparent, 9.0))
        mal.drawLine(12, 54, 52, 10)
        mal.setCompositionMode(
            QtGui.QPainter.CompositionMode.CompositionMode_SourceOver)
        mal.setPen(QtGui.QPen(ton, 4.4,
                              cap=QtCore.Qt.PenCapStyle.RoundCap))
        mal.drawLine(12, 54, 52, 10)

    mal.end()
    return QtGui.QIcon(px)

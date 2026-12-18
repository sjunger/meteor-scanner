"""Audible hint for an event - generated instead of shipped.

As with the program icon there is no file in the tree: the ping is created
at the start from a few lines of calculation.  That not only saves weight,
it also makes it changeable - whoever wants it higher, longer or quieter
turns a number instead of looking for a WAV file.

The sound is a bell stroke, not a beep: fundamental plus octave, hard onset,
exponential decay.  A pure sine with a hard start clicks, and a continuous
tone would be unbearable during a wakeful night with a hundred and forty
meteors.

It is played via ``QSoundEffect``.  That needs a file, not a buffer - the
ping is therefore written once to the temporary directory and loaded from
there.  It is 28 kB in size.

This module belongs to the interface.  In the headless run no window is
created, hence no alarm either; that is not a check but follows from the
fact that only :class:`~meteorscan.ui.mainwindow.MainWindow` creates it.
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

#: Sample rate of the generated sound.
RATE = 44_100

#: Fundamental in Hz.  High enough to assert itself against room volume, low
#: enough not to be piercing.
TONE = 988.0

#: Level of the octave above, relative to the fundamental.  It gives the
#: tone its bell-like stroke; alone, the fundamental would be a beep.
OVERTONE_DB = -14.0

#: Attack time.  Without it the oscillation starts with a jump, and a jump
#: is a click.
ATTACK = 0.004

#: Fade-out time.  Measured, the oscillation is still 35 dB below the peak
#: at the end - hardly audible, but a cutoff remains a cutoff.  The ramp
#: costs nothing and makes the end as clean as the beginning.
RELEASE = 0.012

#: Decay time constant and total length.  After ``LENGTH`` the tone has
#: dropped to about -33 dB; calculating any longer would only need space.
DECAY = 0.080
LENGTH = 0.320

#: Peak level.  An alert sound should be noticed, not startle - and the
#: headroom prevents clipping if the system adds something on top.
PEAK = 0.5


def samples() -> np.ndarray:
    """The ping as ``float64`` between -1 and 1."""
    t = np.arange(int(LENGTH * RATE)) / RATE
    ton = (np.sin(2 * np.pi * TONE * t)
           + 10.0 ** (OVERTONE_DB / 20.0) * np.sin(4 * np.pi * TONE * t))
    # Attack as a quarter wave of the cosine: continuous in value *and*
    # slope, so that nothing clicks at the start or at the transition.
    huelle = np.exp(-t / DECAY)
    ein = t < ATTACK
    huelle[ein] *= 0.5 * (1.0 - np.cos(np.pi * t[ein] / ATTACK))
    rest = t[-1] - t
    aus = rest < RELEASE
    huelle[aus] *= 0.5 * (1.0 - np.cos(np.pi * rest[aus] / RELEASE))
    welle = ton * huelle
    return welle / np.abs(welle).max() * PEAK


def write_wav(path: str | Path) -> Path:
    """Write the ping as a 16-bit mono WAV."""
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
    """Where the generated ping is stored."""
    import tempfile

    return Path(tempfile.gettempdir()) / "meteorscan-ping.wav"


class Alarm:
    """The alert sound, can be switched on and off.

    It is always created but played only if ``enabled``.  If creating it
    fails - no audio device, no multimedia backend -, the object stays
    silent and reports it via :attr:`error` instead of taking the scanner
    down with it.  A missing loudspeaker is no reason to stop counting
    meteors.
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
        """Strike once.  Returns whether it was really played."""
        if not self.enabled or self._effect is None:
            return False
        # A stroke still sounding is cut off and started again - during a
        # meteor shower the tones should not run into each other and merge
        # into a continuous tone.
        self._effect.stop()
        self._effect.play()
        self.played += 1
        return True


#: Edge length in which the bell is drawn.  Qt scales the result to the
#: button size; drawing it four times as large costs nothing and avoids
#: frayed edges on displays with double pixel density.
BELL = 64


def bell_icon(on: bool, colour: str = "#ff7300", off: str = "#8b9096"):
    """The bell as a ``QIcon`` - on or off.

    Drawn instead of shipped, like the program icon.  The off state is not
    just paler but crossed out: a gray bell next to an orange one reads as
    "not its turn right now", a crossed-out one as "off".  The difference
    matters because the button is silent as long as nothing happens -
    otherwise one cannot tell whether it works or is only waiting.
    """
    from PyQt6 import QtCore, QtGui

    px = QtGui.QPixmap(BELL, BELL)
    px.fill(QtCore.Qt.GlobalColor.transparent)
    mal = QtGui.QPainter(px)
    mal.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    ton = QtGui.QColor(colour if on else off)

    # The body: a dome on a horizontal rim.  Drawn as a path and not
    # composed of circles - a circle segment leaves a visible edge at the
    # seam.
    weg = QtGui.QPainterPath()
    weg.moveTo(14, 40)
    weg.cubicTo(14, 20, 20, 15, 32, 13)
    weg.cubicTo(44, 15, 50, 20, 50, 40)
    stift = QtGui.QPen(ton, 4.4)
    stift.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    stift.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    mal.setPen(stift)
    mal.drawPath(weg)
    mal.drawLine(10, 42, 54, 42)          # rim
    mal.drawLine(32, 9, 32, 13)           # handle
    # The clapper: a small arc below the rim.
    mal.drawArc(QtCore.QRectF(26, 44, 12, 12), 180 * 16, 180 * 16)

    if not on:
        # The stroke gets a transparent border so that it stands out from
        # the body it crosses.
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

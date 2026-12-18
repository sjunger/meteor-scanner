"""RTL-SDR ueber das ``rtl_sdr``-Kommandozeilenwerkzeug.

Bewusst per Subprozess statt ueber ``pyrtlsdr``: das Homebrew-``librtlsdr``
(osmocom-Original) kennt einige Symbole des rtl-sdr-blog-Forks nicht, an denen
die Python-Bindings schon beim Import scheitern.  Das Binary funktioniert
dagegen mit jeder Variante der Bibliothek.
"""
from __future__ import annotations

import collections
import os
import shutil
import signal
import subprocess
import threading
import time

import numpy as np

from ..config import RadioConfig
from .base import Source

BLOCK_SECONDS = 0.1

_EXTRA_PATHS = ("/opt/homebrew/opt/rtl-sdr/bin", "/usr/local/opt/rtl-sdr/bin",
                "/opt/homebrew/bin", "/usr/local/bin")


def find_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for directory in _EXTRA_PATHS:
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


class RtlSdrSource(Source):
    name = "rtl-sdr"

    def __init__(self, cfg: RadioConfig) -> None:
        super().__init__(cfg.sample_rate)
        self.cfg = cfg
        self._proc: subprocess.Popen | None = None
        self._stderr: collections.deque[str] = collections.deque(maxlen=20)

    def describe(self) -> str:
        return (f"RTL-SDR #{self.cfg.device_index} @ "
                f"{self.cfg.tune_freq/1e6:.6f} MHz, "
                f"{self.sample_rate/1e6:.3f} MS/s, ppm={self.cfg.ppm}")

    @property
    def last_errors(self) -> list[str]:
        return list(self._stderr)

    def _command(self, tool: str) -> list[str]:
        cmd = [tool,
               "-f", f"{self.cfg.tune_freq:.0f}",
               "-s", f"{self.sample_rate:.0f}",
               "-d", str(self.cfg.device_index)]
        if self.cfg.ppm:
            cmd += ["-p", str(self.cfg.ppm)]
        if self.cfg.gain is not None:
            cmd += ["-g", f"{self.cfg.gain:g}"]
        cmd.append("-")           # IQ nach stdout
        return cmd

    def _enable_bias_tee(self) -> None:
        tool = find_tool("rtl_biast")
        if tool is None:
            self._stderr.append(("rtl_biast not found - the bias tee stays "
                                "off"))
            return
        subprocess.run([tool, "-d", str(self.cfg.device_index), "-b", "1"],
                       capture_output=True, check=False)

    def stop(self) -> None:
        # Der Lesethread haengt im blockierenden readinto und wuerde das
        # Stop-Flag erst nach dem naechsten vollstaendigen Block sehen.  Erst
        # den Subprozess beenden - dann liefert readinto EOF und der Thread
        # laeuft sauber aus.  Ohne das bleibt rtl_sdr am Leben und belegt
        # weiter das USB-Geraet.
        self._stop.set()
        self._terminate()
        super().stop()

    def _run(self) -> None:
        tool = find_tool("rtl_sdr")
        if tool is None:
            import sys
            hint = {"darwin": "brew install rtl-sdr",
                    "linux": "sudo apt install rtl-sdr",
                    "win32": ("unpack the rtl-sdr binaries and put them "
                             "into the PATH, set the driver to WinUSB with "
                             "Zadig"),
                    }.get(sys.platform, "install the rtl-sdr package")
            raise RuntimeError(f"rtl_sdr not found. This helps: {hint}")
        if self.cfg.bias_tee:
            self._enable_bias_tee()

        self._proc = subprocess.Popen(self._command(tool),
                                      stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, bufsize=0)
        threading.Thread(target=self._drain_stderr, daemon=True).start()

        skip = int(round(self.cfg.settle / BLOCK_SECONDS))
        nsamp = int(self.sample_rate * BLOCK_SECONDS)
        nbytes = nsamp * 2
        raw = bytearray(nbytes)
        view = memoryview(raw)
        assert self._proc.stdout is not None
        try:
            while not self._stop.is_set():
                got = 0
                while got < nbytes:
                    chunk = self._proc.stdout.readinto(view[got:])
                    if not chunk:
                        if self._stop.is_set():
                            return          # regulaeres Beenden
                        raise RuntimeError(
                            "rtl_sdr exited: " + " | ".join(self._stderr))
                    got += chunk
                # uint8 offset binary -> komplex, zentriert auf 0
                iq = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
                iq = (iq - 127.5) * (1.0 / 127.5)
                block = iq[0::2] + 1j * iq[1::2]
                # Die ersten Bloecke sind unbrauchbar - Tuner und Regelung
                # schwingen noch ein, gemessen lag die Leistung dort 14 dB zu
                # tief.  Wuerden sie in die Rauschstatistik des Detektors
                # laufen, startete er mit einem verdorbenen Noise Floor.
                if skip > 0:
                    skip -= 1
                    continue
                # Zeitstempel des ersten Samples des Blocks
                self.emit(block.astype(np.complex64),
                          time.time() - BLOCK_SECONDS)
        finally:
            self._terminate()

    def _drain_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in iter(proc.stderr.readline, b""):
            text = line.decode(errors="replace").strip()
            if text:
                self._stderr.append(text)

    def _terminate(self) -> None:
        """rtl_sdr geordnet beenden.

        Reihenfolge und Geduld sind hier wichtig: ``rtl_sdr`` faengt SIGINT ab
        und bricht damit die laufenden USB-Transfers sauber ab.  Ein SIGKILL
        mittendrin laesst den Stick dagegen in einem Zustand zurueck, aus dem
        er sich nur durch Aus- und Einstecken befreien laesst - danach
        antwortet der Tuner nicht mehr auf dem I2C-Bus.  Deshalb erst SIGINT
        und reichlich Zeit, SIGKILL nur als letztes Mittel.
        """
        proc, self._proc = self._proc, None
        if proc is None:
            return
        for sig, patience in ((signal.SIGINT, 5.0), (signal.SIGTERM, 3.0)):
            if proc.poll() is not None:
                return
            try:
                proc.send_signal(sig)
            except ProcessLookupError:
                return
            try:
                proc.wait(timeout=patience)
                return
            except subprocess.TimeoutExpired:
                continue
        self._stderr.append("rtl_sdr does not respond - SIGKILL")
        proc.kill()
        proc.wait(timeout=2.0)


def probe_devices() -> str:
    """Kurzer Hardware-Check ueber ``rtl_test``."""
    tool = find_tool("rtl_test")
    if tool is None:
        return "rtl_test not found (brew install rtl-sdr)"
    proc = subprocess.run([tool, "-t"], capture_output=True, text=True,
                          timeout=15, check=False)
    return (proc.stdout + proc.stderr).strip()

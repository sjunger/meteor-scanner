"""RTL-SDR via the ``rtl_sdr`` command line tool.

Deliberately by subprocess instead of ``pyrtlsdr``: the Homebrew
``librtlsdr`` (osmocom original) lacks some symbols of the rtl-sdr-blog
fork, and the Python bindings already fail on import because of that.  The
binary, however, works with every variant of the library.
"""
from __future__ import annotations

import collections
import os
import shutil
import signal
import subprocess
import sys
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
        cmd.append("-")           # IQ to stdout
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
        # The reader thread sits in the blocking readinto and would see the
        # stop flag only after the next complete block.  End the subprocess
        # first - then readinto returns EOF and the thread finishes cleanly.
        # Without this, rtl_sdr stays alive and keeps the USB device
        # occupied.
        self._stop.set()
        if os.name == "nt":
            # Windows knows no SIGINT for a subprocess.  There the reader
            # thread ends by itself after the next chunk and closes the
            # pipe, see _terminate_by_pipe.  A source that has stalled does
            # not get that far; _terminate then ends it from here.
            super().stop()
            self._terminate()
            return
        self._terminate()
        super().stop()

    def _run(self) -> None:
        tool = find_tool("rtl_sdr")
        if tool is None:
            raise RuntimeError("rtl_sdr not found. This helps: "
                               + install_hint())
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
                            return          # regular end
                        raise RuntimeError(
                            "rtl_sdr exited: " + " | ".join(self._stderr))
                    got += chunk
                    if os.name == "nt" and self._stop.is_set():
                        return              # see stop()
                # uint8 offset binary -> complex, centered on 0
                iq = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
                iq = (iq - 127.5) * (1.0 / 127.5)
                block = iq[0::2] + 1j * iq[1::2]
                # The first blocks are unusable - tuner and gain control are
                # still settling, measured the power there was 14 dB too
                # low.  If they went into the noise statistics of the
                # detector, it would start with a corrupted noise floor.
                if skip > 0:
                    skip -= 1
                    continue
                # Time stamp of the first sample of the block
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
        """End rtl_sdr in an orderly way.

        Order and patience matter here: ``rtl_sdr`` catches SIGINT and then
        aborts the running USB transfers cleanly.  A SIGKILL in the middle,
        however, leaves the dongle in a state from which only unplugging and
        replugging frees it - after that the tuner no longer answers on the
        I2C bus.  Hence SIGINT first and plenty of time, SIGKILL only as a
        last resort.
        """
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if os.name == "nt":
            self._terminate_by_pipe(proc)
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


    def _terminate_by_pipe(self, proc: subprocess.Popen) -> None:
        """End rtl_sdr by closing its output - the way for Windows.

        ``rtl_sdr`` reacts to a failed write like to Ctrl-C: it cancels the
        running USB transfers and closes the device.  ``terminate()`` on
        Windows is a hard kill and therefore only the last resort.  The pipe
        stays open while another thread still reads from it, because closing
        it would then block.
        """
        if proc.stdout is not None and not self.stuck:
            proc.stdout.close()
            try:
                proc.wait(timeout=5.0)
                return
            except subprocess.TimeoutExpired:
                pass
        self._stderr.append("rtl_sdr does not respond - terminated")
        proc.kill()
        proc.wait(timeout=2.0)


def install_hint() -> str:
    """How to get the rtl-sdr tools on this system."""
    return {"darwin": "brew install rtl-sdr",
            "linux": "sudo apt install rtl-sdr",
            "win32": ("unpack the rtl-sdr binaries and put them into the "
                      "PATH, set the driver to WinUSB with Zadig"),
            }.get(sys.platform, "install the rtl-sdr package")


def probe_devices() -> str:
    """Short hardware check via ``rtl_test``."""
    tool = find_tool("rtl_test")
    if tool is None:
        return f"rtl_test not found ({install_hint()})"
    proc = subprocess.run([tool, "-t"], capture_output=True, text=True,
                          timeout=15, check=False)
    return (proc.stdout + proc.stderr).strip()

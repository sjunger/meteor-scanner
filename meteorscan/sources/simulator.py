"""Signalgenerator: Meteorscatter ohne Hardware.

Erzeugt Basisbandsamples so, wie sie nach dem DDC aussehen wuerden - 0 Hz ist
der GRAVES-Traeger.  Damit laesst sich die komplette Kette (Dezimation, FFT,
Anzeige und spaeter der Detektor) ohne Antenne entwickeln und testen.

Alle SNR-Angaben beziehen sich auf 1 Hz Rauschbandbreite; im Wasserfall mit
1.5-Hz-Bins liegt der sichtbare Wert rund 1.6 dB darunter.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from ..config import SimConfig
from .base import Source

BLOCK_SECONDS = 0.1


@dataclass
class _Event:
    kind: str
    t0: float                      # Startzeit relativ zum Streambeginn
    duration: float
    snr_db: float
    f0: float = 0.0
    f1: float = 0.0
    tau: float = 0.2
    rise: float = 0.02
    flicker: np.ndarray = field(default_factory=lambda: np.zeros(0))
    phase: float = 0.0             # laufende Phase, sorgt fuer Kontinuitaet

    def freq(self, t: np.ndarray) -> np.ndarray:
        if self.kind == "head":
            # schneller, nahezu linearer Doppler-Abfall
            return self.f0 + (self.f1 - self.f0) * np.clip(t / self.duration, 0, 1)
        if self.kind == "aircraft":
            # glatter S-foermiger Durchgang durch die Nulldopplerlage
            u = (t / self.duration) * 2.0 - 1.0
            return self.f0 * -np.tanh(2.5 * u)
        if self.kind == "overdense":
            # langsame Drift des ionisierten Schlauchs im Hoehenwind
            return self.f0 + 3.0 * np.sin(0.7 * t)
        return np.full_like(t, self.f0)

    def amp(self, t: np.ndarray) -> np.ndarray:
        env = np.zeros_like(t)
        live = (t >= 0.0) & (t <= self.duration)
        tt = t[live]
        if self.kind in ("underdense", "head"):
            rise = np.clip(tt / max(self.rise, 1e-3), 0.0, 1.0)
            env[live] = rise * np.exp(-np.maximum(tt - self.rise, 0.0) / self.tau)
        elif self.kind == "overdense":
            # Plateau mit Fading, weiche Flanken
            edge = np.minimum(np.clip(tt / 0.05, 0, 1),
                              np.clip((self.duration - tt) / (0.3 * self.duration), 0, 1))
            fade = np.ones_like(tt)
            for f, ph in self.flicker.reshape(-1, 2):
                fade *= 1.0 + 0.45 * np.sin(2 * np.pi * f * tt + ph)
            env[live] = edge * fade / 2.0
        elif self.kind == "aircraft":
            edge = np.minimum(np.clip(tt / 3.0, 0, 1),
                              np.clip((self.duration - tt) / 3.0, 0, 1))
            env[live] = edge * (1.0 + 0.3 * np.sin(0.9 * tt))
        return env


class SimulatorSource(Source):
    name = "simulator"

    def __init__(self, cfg: SimConfig) -> None:
        super().__init__(cfg.sample_rate)
        self.cfg = cfg
        self.rng = np.random.default_rng(cfg.seed)
        self._events: list[_Event] = []
        #: Alles, was je erzeugt wurde - Sollwerte zum Bewerten des Detektors.
        self.log: list[_Event] = []
        self._t = 0.0  # Streamzeit in Sekunden
        self._noise_power = 10.0 ** (cfg.noise_floor_db / 10.0)

    def describe(self) -> str:
        return ((f"Simulator @ {self.sample_rate/1e3:.1f} kS/s, "
                f"{self.cfg.meteor_rate:.0f} meteors/min"))

    # -- Ereigniserzeugung ------------------------------------------------
    def _emit_event(self, event: _Event) -> None:
        self._events.append(event)
        self.log.append(event)

    def _spawn(self, block_dur: float) -> None:
        rng = self.rng
        n_meteor = rng.poisson(self.cfg.meteor_rate / 60.0 * block_dur)
        for _ in range(n_meteor):
            t0 = self._t + rng.uniform(0, block_dur)
            roll = rng.random()
            if roll < 0.70:      # underdense: der klassische kurze Ping
                self._emit_event(_Event(
                    kind="underdense", t0=t0, duration=rng.uniform(0.15, 1.2),
                    snr_db=rng.uniform(12, 42), f0=rng.uniform(-120, 40),
                    tau=rng.uniform(0.06, 0.5)))
            elif roll < 0.90:    # overdense: sekunden- bis minutenlang
                dur = rng.uniform(2.0, 25.0)
                flick = np.stack([rng.uniform(0.3, 3.0, 3),
                                  rng.uniform(0, 2 * np.pi, 3)], axis=1).ravel()
                self._emit_event(_Event(
                    kind="overdense", t0=t0, duration=dur,
                    snr_db=rng.uniform(20, 45), f0=rng.uniform(-80, 30),
                    flicker=flick))
            else:                # Head-Echo: steiler Doppler-Sweep
                self._emit_event(_Event(
                    kind="head", t0=t0, duration=rng.uniform(0.08, 0.35),
                    snr_db=rng.uniform(10, 24), f0=rng.uniform(-60, 0),
                    f1=rng.uniform(-560, -220), tau=0.4, rise=0.01))

        if rng.random() < self.cfg.aircraft_rate / 60.0 * block_dur:
            self._emit_event(_Event(
                kind="aircraft", t0=self._t, duration=rng.uniform(40, 140),
                snr_db=rng.uniform(14, 30), f0=rng.uniform(120, 400)))

    # -- Blockerzeugung ---------------------------------------------------
    def _block(self, n: int) -> np.ndarray:
        fs = self.sample_rate
        sigma = np.sqrt(self._noise_power / 2.0)
        out = (self.rng.normal(0, sigma, n) +
               1j * self.rng.normal(0, sigma, n)).astype(np.complex64)

        t_local = np.arange(n, dtype=np.float64) / fs
        t_abs = self._t + t_local

        if self.cfg.carrier_snr_db is not None:
            a = self._amplitude(self.cfg.carrier_snr_db)
            out += (a * np.exp(1j * 2 * np.pi * 0.0 * t_abs)).astype(np.complex64)

        alive: list[_Event] = []
        for ev in self._events:
            if ev.t0 + ev.duration + 1.0 < self._t:
                continue
            alive.append(ev)
            te = t_abs - ev.t0
            env = ev.amp(te)
            if not np.any(env):
                continue
            # Phase als Integral der Momentanfrequenz -> keine Spruenge an
            # Blockgrenzen, auch bei gleitendem Doppler
            inst = ev.freq(np.clip(te, 0.0, ev.duration))
            phase = ev.phase + 2 * np.pi * np.cumsum(inst) / fs
            ev.phase = float(phase[-1] % (2 * np.pi))
            out += (self._amplitude(ev.snr_db) * env *
                    np.exp(1j * phase)).astype(np.complex64)
        self._events = alive
        return out

    def _amplitude(self, snr_db_per_hz: float) -> float:
        psd = self._noise_power / self.sample_rate      # Rauschen je Hz
        return float(np.sqrt(psd * 10.0 ** (snr_db_per_hz / 10.0)))

    def generate(self, seconds: float, block: float = BLOCK_SECONDS):
        """Signal so schnell wie moeglich erzeugen (fuer Messlaeufe).

        Liefert (Samples, Zeitstempel) - dieselbe Folge wie im Echtzeitbetrieb,
        nur ohne Warten.
        """
        n = int(self.sample_rate * block)
        dur = n / self.sample_rate
        while self._t < seconds:
            self._spawn(dur)
            samples = self._block(n)
            yield samples, self._t
            self._t += dur

    def _run(self) -> None:
        n = int(self.sample_rate * BLOCK_SECONDS)
        block_dur = n / self.sample_rate
        wall0 = time.time()
        while not self._stop.is_set():
            self._spawn(block_dur)
            block = self._block(n)
            self.emit(block, wall0 + self._t)
            self._t += block_dur
            # in Echtzeit takten
            lag = (wall0 + self._t) - time.time()
            if lag > 0:
                self._stop.wait(lag)

"""Signal generator: meteor scatter without hardware.

Generates baseband samples the way they would look after the DDC - 0 Hz is
the GRAVES carrier.  With this the complete chain (decimation, FFT, display
and later the detector) can be developed and tested without an antenna.

All SNR figures refer to 1 Hz of noise bandwidth; in the waterfall with 1.5
Hz bins the visible value is about 1.6 dB lower.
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
    t0: float                      # start time relative to the start of the stream
    duration: float
    snr_db: float
    f0: float = 0.0
    f1: float = 0.0
    tau: float = 0.2
    rise: float = 0.02
    flicker: np.ndarray = field(default_factory=lambda: np.zeros(0))
    phase: float = 0.0             # running phase, provides continuity

    def freq(self, t: np.ndarray) -> np.ndarray:
        if self.kind == "head":
            # fast, almost linear Doppler drop
            return self.f0 + (self.f1 - self.f0) * np.clip(t / self.duration, 0, 1)
        if self.kind == "aircraft":
            # smooth S-shaped pass through zero Doppler
            u = (t / self.duration) * 2.0 - 1.0
            return self.f0 * -np.tanh(2.5 * u)
        if self.kind == "overdense":
            # slow drift of the ionized trail in the high-altitude wind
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
            # plateau with fading, soft edges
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
        #: Everything ever generated - reference values to judge the
        #: detector.
        self.log: list[_Event] = []
        self._t = 0.0  # stream time in seconds
        self._noise_power = 10.0 ** (cfg.noise_floor_db / 10.0)

    def describe(self) -> str:
        return ((f"Simulator @ {self.sample_rate/1e3:.1f} kS/s, "
                f"{self.cfg.meteor_rate:.0f} meteors/min"))

    # -- Event generation --------------------------------------------------
    def _emit_event(self, event: _Event) -> None:
        self._events.append(event)
        self.log.append(event)

    def _spawn(self, block_dur: float) -> None:
        rng = self.rng
        n_meteor = rng.poisson(self.cfg.meteor_rate / 60.0 * block_dur)
        for _ in range(n_meteor):
            t0 = self._t + rng.uniform(0, block_dur)
            roll = rng.random()
            if roll < 0.70:      # underdense: the classic short ping
                self._emit_event(_Event(
                    kind="underdense", t0=t0, duration=rng.uniform(0.15, 1.2),
                    snr_db=rng.uniform(12, 42), f0=rng.uniform(-120, 40),
                    tau=rng.uniform(0.06, 0.5)))
            elif roll < 0.90:    # overdense: lasts seconds to minutes
                dur = rng.uniform(2.0, 25.0)
                flick = np.stack([rng.uniform(0.3, 3.0, 3),
                                  rng.uniform(0, 2 * np.pi, 3)], axis=1).ravel()
                self._emit_event(_Event(
                    kind="overdense", t0=t0, duration=dur,
                    snr_db=rng.uniform(20, 45), f0=rng.uniform(-80, 30),
                    flicker=flick))
            else:                # head echo: steep Doppler sweep
                self._emit_event(_Event(
                    kind="head", t0=t0, duration=rng.uniform(0.08, 0.35),
                    snr_db=rng.uniform(10, 24), f0=rng.uniform(-60, 0),
                    f1=rng.uniform(-560, -220), tau=0.4, rise=0.01))

        if rng.random() < self.cfg.aircraft_rate / 60.0 * block_dur:
            self._emit_event(_Event(
                kind="aircraft", t0=self._t, duration=rng.uniform(40, 140),
                snr_db=rng.uniform(14, 30), f0=rng.uniform(120, 400)))

    # -- Block generation --------------------------------------------------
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
            # Phase as the integral of the instantaneous frequency -> no
            # jumps at block boundaries, even with sliding Doppler
            inst = ev.freq(np.clip(te, 0.0, ev.duration))
            phase = ev.phase + 2 * np.pi * np.cumsum(inst) / fs
            ev.phase = float(phase[-1] % (2 * np.pi))
            out += (self._amplitude(ev.snr_db) * env *
                    np.exp(1j * phase)).astype(np.complex64)
        self._events = alive
        return out

    def _amplitude(self, snr_db_per_hz: float) -> float:
        psd = self._noise_power / self.sample_rate      # noise per Hz
        return float(np.sqrt(psd * 10.0 ** (snr_db_per_hz / 10.0)))

    def generate(self, seconds: float, block: float = BLOCK_SECONDS):
        """Generate the signal as fast as possible (for measurement runs).

        Returns (samples, time stamps) - the same sequence as in real-time
        operation, only without waiting.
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
            # pace in real time
            lag = (wall0 + self._t) - time.time()
            if lag > 0:
                self._stop.wait(lag)

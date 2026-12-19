<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo.png">
  <img src="assets/logo-light.png" alt="" height="56">
</picture>

# Meteor-Scanner

Live waterfall for meteor scatter with an RTL-SDR: receives the echoes of the
French radar **GRAVES** (143.050 MHz, the default) or of other beacons such as
the Belgian **BRAMS** (49.970 MHz). Developed and measured with GRAVES; for
BRAMS a few settings are enough, see
[A beacon other than GRAVES](#a-beacon-other-than-graves), but its reception
has not been tried out yet.

What it does: signal chain, display, detector, automatic event recording,
continuous archive with re-evaluation, long-term series of the noise floor,
data stream monitoring, evaluation with a colorgramme, daily report and web
interface. Measured with an RTL-SDR Blog V4.

The program is called Meteor-Scanner; the Python package and the command are
`meteorscan`.

![Program window with spectrum and waterfall](docs/manual/img/window-en.jpg)

*The program window, here with the built-in simulator: the long curve is an aircraft, the circles mark detected events.*

**User manual (PDF):** [English](docs/meteor-scanner-manual-en.pdf) |
[Deutsch](docs/meteor-scanner-handbuch-de.pdf). Sources and the build script
are in `docs/manual/`. The manual is the place to start; this file explains how
things work inside and why they are the way they are.

## Installation

```bash
brew install rtl-sdr python@3.12
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

This is the macOS way. What is different on Linux and Windows is described
under [Differences between macOS, Linux and
Windows](#differences-between-macos-linux-and-windows).

## Starting

Without hardware, with the built-in signal generator:

```bash
.venv/bin/python -m meteorscan
```

With a real dongle:

```bash
.venv/bin/python -m meteorscan --source rtl
```

To avoid typing this every time, the source can also be set in the
configuration - `source = "rtl"` at the very top, before the first `[group]`.
`--source` overrides it, and the default remains `sim`.

More options:

| Command | Purpose |
| --- | --- |
| `--headless` | without a GUI, events on the console (Raspberry Pi) |
| `--gain 33` | tuner gain; default 40 dB, see below |
| `--agc` | leave the gain to the dongle |
| `--threshold 15` | trigger threshold of the detector in dB above the noise |
| `--no-record` | only detect, write nothing |
| `--events PATH` | target directory of the events |
| `--adsb` | match aircraft via ADS-B (needs `--station`) |
| `--station 50.1,8.5,150` | your own location |
| `--heading` | show the direction to the transmitter and exit |
| `--plot3d 42` | show an event in three dimensions (also `best` or a UTC time) |
| `--plot3d-span 20` | time window by hand instead of cropped automatically |
| `--plot3d-full` | show the whole band |
| `--calibrate` | estimate the oscillator error from aircraft echoes |
| `--lo-offset 137` | correct a known oscillator error |
| `--archive PATH` | switch on the continuous spectrogram archive |
| `--replay PATH` | evaluate an archive again, without a receiver |
| `--stats` | hourly rates from the event database |
| `--report` | colorgramme and export of the hourly rates per month |
| `--daily` | daily report as a self-contained HTML file |
| `--daily-no-audio` | daily report without embedded sounds |
| `--daily-no-noise` | daily report without filling in from the archive |
| `--daily-3d-snr 16` | from this SNR on, a 3D view to download |
| `--daily-3d-ms 1000` | ... or from this duration on, regardless of the SNR |
| `--daily-theme auto` | color scheme: `dark`, `light` or `auto` |
| `--daily-accent blue` | accent color of the report |
| `--noise` | evaluate and draw the noise floor over time |
| `--noise-days 30` | show only the last N days |
| `--noise-scan archive` | fill in the noise floor from the archive afterwards |
| `--serve` | web interface for the home network (port from `[web]`, default 8143) |
| `--probe` | check the connected dongles (`rtl_test`) |
| `--selftest` | check the signal chain numerically, without a GUI |
| `--make-app` | create a clickable launcher with an icon |
| `--make-app-log FILE` | write the output of the launcher to a log |
| `--make-app-awake` | the launcher keeps the computer awake |
| `--make-web-service` | create the web interface as a background service (LaunchAgent / systemd) |
| `--make-icon` | write the program icon as PNG, ICNS and ICO |
| `--nfft 16384 --hop 2048` | finer frequency resolution, fewer rows/s |
| `--bw 2000` | show a wider band (head echoes) |
| `--config config.toml` | settings from a file |

## Structure

```
Source ---queue---> DSP thread ---queue---> GUI (25 Hz)
 rtl_sdr | simulator   DDC -> decimation -> FFT
```

There are bounded queues between the stages. When one runs full, the oldest
data is dropped and counted in the status bar - the receiver is never slowed
down.

| Module | Content |
| --- | --- |
| `meteorscan/config.py` | all parameters as dataclasses, optionally from TOML |
| `meteorscan/sources/` | `rtl.py` (subprocess `rtl_sdr`), `simulator.py` |
| `meteorscan/dsp/decimator.py` | phase-continuous mixer + polyphase decimator |
| `meteorscan/dsp/spectrogram.py` | overlapping FFT, time stamp per row |
| `meteorscan/dsp/pipeline.py` | chain, queues, statistics |
| `meteorscan/detect/detector.py` | noise floor per bin, hysteresis, tracking |
| `meteorscan/record/` | ring buffers and event recording |
| `meteorscan/archive/` | spectrogram archive: format, writer, reader |
| `meteorscan/report/` | hourly rates, colorgramme, RMOB export, HTML daily report |
| `meteorscan/adsb/` | aircraft matching: geometry, data source, assignment |
| `meteorscan/dsp/pipeline.py` (watchdog) | monitoring of the data stream |
| `meteorscan/ui/` | waterfall, toolbar, status bar |
| `meteorscan/web/` | web interface for the home network: status, events, statistics, reports |
| `meteorscan/locales/` | German texts of the user interface |
| `meteorscan/selftest.py` | numerical tests of the chain |

Default chain: 2.4 MS/s -> DDC -> 12 kS/s -> FFT 8192 (1.46 Hz/bin) -> 11.7
rows/s, +/- 600 Hz around the carrier displayed. Computing load without a
window and with the archive: about 1.5 % of one core of an Apple M6.

## Measured with the real dongle

RTL-SDR Blog V4 (R828D), macOS, 2.4 MS/s:

| Quantity | Result |
| --- | --- |
| Data rate | 2.393 MS/s = 100 % of the nominal rate |
| Continuous run of 130 s | 1293 blocks, 1508 rows, **0 dropped** |
| Computing load, with the window, before the filter was sped up | 8-9 % of one core |
| Startup time | ~0.65 s until the first samples |
| Noise floor at 143.05 MHz | -91 dB, smooth within the +/- 600 Hz window, no birdies |

Two checks prove that the chain is really right:

- **Frequency axis:** with a tuning offset of 2000 Hz, the DC spike of the
  receiver is measured at -1999.5 Hz - exactly where it belongs, to within one
  FFT bin. This checks mixer, decimation and axis labels in one go.
- **Real RF:** on a strong FM station, the level in the +/- 3 kHz window is
  19.4 dB higher than on an empty VHF frequency. So the signal really comes
  through the whole narrowband chain and is not just noise.

### Why the default is 40 dB

All 29 gain steps of the R828D were measured on the connected log-periodic
antenna (7 s each, confirmed with 45 s each). The noise floor falls into two
regions:

| Gain | Noise floor | Level | SNR loss |
| --- | --- | --- | --- |
| 0.9 dB | -103.9 dB | -44.0 dBFS | 23.9 dB |
| 16.6 dB | -103.2 dB | -43.3 dBFS | 8.8 dB |
| 25.4 dB | -101.3 dB | -41.5 dBFS | 2.7 dB |
| 33.8 dB | -95.9 dB | -36.3 dBFS | 0.5 dB |
| **40.2 dB** | **-88.5 dB** | **-28.8 dBFS** | **0.12 dB** |
| 49.6 dB | -78.0 dB | -18.6 dBFS | 0.01 dB |

Below about 25 dB the noise floor does not move: there, the receiver's own
noise determines the sensitivity, and every missing dB of gain directly costs
SNR. Above about 34 dB the noise floor rises 1:1 with the gain - the noise then
comes from the antenna, and more gain achieves nothing.

A fit over all 28 valid points (residual 0.84 dB) gives a receiver noise of
**-104.0 dBFS** and puts the crossover of the two contributions at **24.7 dB**.
This leads to the thresholds: from 30.6 dB the loss stays below 1 dB, from 33.9
dB below 0.5 dB, from 38.0 dB below 0.2 dB. **40 dB** is 0.12 dB away from the
optimum and keeps 29 dB of headroom; maximum gain would bring 0.11 dB more and
cost 10 dB of that.

No overload caused by the wide bandwidth of the log-periodic antenna: not a
single sample at full scale over the whole range, and the noise floor rises 1:1
up to 49.6 dB - with compression the curve would flatten at the top. The
distance between total power and noise floor stays constant at 59.7 dB, so the
whole 2.4 MHz window contains only noise and no dominant carrier.

`--gain 0` is unusable: librtlsdr treats zero as a special case, and a noise
floor of -72.6 dB at -13.1 dBFS was measured. To hand over control of the gain,
use `--agc`.

Still open: calibration of the oscillator error against a known reference.

### Alert sound for an event

On the right of the toolbar there is a **bell**. When it is switched on, a ping
sounds for every detected event. **It is off by default** - a scanner runs
overnight, and a night with a hundred and forty meteors would otherwise ring a
hundred and forty times. `[ui] alarm = true` switches it on permanently.

The sound is **generated, not shipped**, like the program icon: a fundamental
of 988 Hz plus the octave at -14 dB, 4 ms attack, 80 ms decay time constant,
320 ms long. Beginning and end are exactly at zero - a jump there *is* the
click. The largest measured step in the curve is 0.0922, against 0.1830 that
the fastest partial could have by calculation.

It is played through `QSoundEffect`, which needs a file: the ping is written
once to the temporary directory as a WAV of 28 kB.

Two things you would notice in operation:

- **The sound comes up to half a second later** than the counter in the status
  bar. It is triggered where the counter is read - every half second. This also
  absorbs a shower: several events in the same half second produce *one* sound,
  not a rattle.
- **It strikes once when switched on.** Otherwise you would learn only with the
  next meteor whether anything comes out at all, and that can take an hour.

It counts the same as "Events" in the status bar - so aircraft and interfering
carriers too, not only meteors.

**There is no sound in a headless run.** This is not a condition in the code:
`--headless` builds no toolbar, so no alarm comes into being. The self-test
verifies that neither the sound module nor a multimedia module is loaded after
`import meteorscan.app`.

If creating it fails - no audio device, no multimedia backend -, the bell stays
visibly switched off and gives the reason in its tooltip instead of taking the
scanner down with it. A missing loudspeaker is no reason to stop counting
meteors.

## Detector

Three stages: noise floor per bin (lower quantile over a sliding 30 s window,
with occupied bins masked), hysteresis, and tracking with linear prediction.
Detected events are classified by duration, Doppler span and Doppler rate:
`underdense`, `overdense`, `head_echo`, `aircraft`, `carrier`.

The thresholds are measured, not guessed. Measurement against the simulator, 20
minutes with known target events:

| Configuration | >30 dB | 20-30 dB | 15-20 dB | False alarms/h |
| --- | --- | --- | --- | --- |
| off=7  | 98 % | 95 % | 76 % | 1977 |
| off=9  | 97 % | 93 % | 64 % | 81 |
| **off=10 (default)** | **98 %** | **90 %** | **56 %** | **0** |
| off=11 | 96 % | 87 % | 53 % | 0 |

The decisive value is the **hold threshold**, not the trigger threshold: if it
is too low, a track once started finds some noise peak within reach in every
row and never dies. At 7 dB, on average five bins per row are above it in the
819-bin band - enough for an endless random walk.

An echo that briefly drops below the hold threshold would be counted as several
meteors. Completed events are therefore held back for two seconds and merged
with stragglers that follow on in time and frequency. Measured on target events
that overlap with no other: **exactly 1.00 detections per event**.

### Why the band is +/- 600 Hz wide

`display_bw = 1200` spans 819 bins around 143.050 MHz. That is generous - on
purpose, and measurably so.

The baseline Broye-les-Pesmes -> Duesseldorf is 441 km long; at the specular
point at a height of 100 km the bistatic angle is 107-130 degrees, depending on
the position, so `cos(beta/2) = 0.43...0.60`. This factor **attenuates** the
Doppler - with forward scattering at such an obtuse angle, less than half to
just over half of the radial velocity remains:

| What is moving | Doppler at a wavelength of 2.096 m |
| --- | --- |
| High-altitude wind 100 m/s (trail drift) | 41-57 Hz |
| Gust 150 m/s | 61-85 Hz |
| Airliner 250 m/s | 102-142 Hz |
| Meteor head echo 11-72 km/s | 4.5-29 kHz |

The first three rows fit in with a factor of 4-15. The fourth does not - that
would take a band of about 60 kHz. Head echoes can only be caught as a chirp
that sweeps through the window anyway.

**Checked on 273 real events:** the largest frequency span of a single echo is
79 Hz (the strongest one, 22.1 dB over 2.3 s), the second largest 70 Hz. Broken
down by strength:

| SNR | 0-100 Hz | 100-300 | 300-500 | 500-600 |
| --- | --- | --- | --- | --- |
| from 13 dB (all 273) | 89 | 77 | 66 | 41 |
| from 16 dB (30) | 25 | 3 | 2 | **0** |
| from 20 dB (16) | 14 | 2 | **0** | **0** |

The flat distribution up to the edge of the band looks like a truncated
population but is a **carpet of false alarms**: the 41 events beyond 500 Hz are
all at 13-16 dB, just above `threshold_on`, and are 1.8 Hz wide on average - a
little more than one bin. Two of them sit exactly at the edge of the band with
`f_min = f_max = 596.2 Hz` and `drift = 0.0`, motionless. In addition, they
cluster around 20-21 h UTC, which the group near zero hertz does not: evening
interference, not a meteor shower.

So the band is not too narrow; if anything, the threshold is too low. It should
still not become narrower than +/- 300 Hz - the same bins carry the noise floor
estimate (row median over 819 bins) and the Poisson test for interference
lines, and both become less certain with fewer bins.

### Safeguarding the noise floor

The estimate replaces occupied bins with a substitute value, so that a standing
signal does not raise its own noise floor. This method has a **stable wrong
state**: once the noise floor of a bin is too low, something there always
counts as occupied, the low substitute value fills the statistics and keeps the
noise floor down. The bin locks in and reports events without end.

Exactly this happened in a real night. It was triggered by a single second: at
startup the tuner has not settled yet, the power there was 14 dB too low, and
this second ended up in the first estimate. After that, one bin at -479 Hz
stood at -100.6 dB instead of -90.6 dB for the whole night.

| the same archive hour | Events | of these at -479 Hz |
| --- | --- | --- |
| without the safeguard | 193 | 188 |
| with the safeguard | 3 | 0 |

A single bin out of 819 produced 97 % of all events of that hour; over the
whole night it was 1886 false `carrier` reports out of 2067 events.

Two measures prevent this:

- **Lower bound from the neighborhood.** The noise floor is smooth over
  frequency - measured on real data, a bin deviates by at most 0.5 dB from the
  median of its 61 neighbors. No bin may slip more than `noise_guard_db` (3 dB)
  below it. This bound never affects a healthy bin but breaks up the lock-in (8
  to 10 dB there) immediately.
- **Discard the settling time.** The first second after the start of the
  receiver does not enter the chain at all (`radio.settle`).

### The broadband filter

Switching operations, ignition sparks and power supplies raise the *whole* band
for one row. The tracker does not notice: it follows one bin and measures its
surroundings, and because impulse interference does not form a wide *connected*
track, it dutifully records a bandwidth of 1.5 Hz. In one measured night, 67
false events came about this way, all of which are instantly recognizable in
the waterfall image as a horizontal stripe across all 819 bins.

The distinguishing feature is the **median over all bins**. A meteor raises 1
to 3 out of 819 - the median stays unaffected. An impulse raises every cell at
once - the median rises with it. The comparison is made against its own
baseline of the last 30 s, so that a drifting noise floor is not mistaken for
an impulse.

Measured on twelve hours of archive (819 bins, 506000 rows):

| Threshold | marked rows | affected events |
| --- | --- | --- |
| 1.5 dB | 0.44 % | 61 of 124 |
| **2.0 dB** | **0.28 %** | **53 of 124** |
| 2.5 dB | 0.15 % | 42 of 124 |
| 3.0 dB | 0.03 % | 16 of 124 |

Quiet rows scatter by about 1.4 dB around their own baseline, impulse rows are
2.5 to 4 dB above it; 2.0 dB lies in between. In the undisturbed half of the
night the rule marked 0.00 to 0.11 % of the rows, in the disturbed half 0.61 to
0.78 % - a clean separation.

The class is called `noise`, is listed in `skip_kinds` and does not count as a
meteor. Whatever `skip_kinds` sorts out (and whatever stays below `min_snr`) is
still written by the recorder as key figures to the table `rejected` of the
same database, with `log_skipped = true` (default): time, class, SNR, duration,
frequency, drift, bandwidth and reason (`class` or `snr`), without image, sound
and IQ. That costs a few hundred bytes per event. The entries are collected and
written in the writer thread from a separate buffer limited to 5000 entries - a
flood of interfering carriers thus takes no meteor's place in the queue. The
table is created at the first start with this version; what was rejected before
is not recorded anywhere. The baseline is usable after only 2 s, not only after
30, and it is collected while the detector is still silent after the start.
Otherwise the filter would be blind for the first seconds - on December 18, 2026
an impulse in this gap counted as two meteors.

### The interference line filter

With the real dongle, a problem appeared that does not exist in the simulator:
a stationary interference line at -435 Hz kept flickering above the threshold
and produced 65 supposed meteors in three minutes. A repeat offender filter
takes care of this: if something occurs on the same frequency more than five
times within a 5 minute window, it counts as a `carrier`.

The first design with a tolerance of +/- 6 Hz was a mistake and would have
thrown most of it away in the most interesting night of all - meteor Doppler
clusters near zero and does not spread over the whole band:

| Meteor rate | Tolerance +/- 6 Hz, from 4 | Tolerance +/- 1.5 Hz, from 6 |
| --- | --- | --- |
| 10/min | **26 % of the real meteors discarded** | 0 % |
| 20/min | **61 % discarded** | 1.5 % |

The tighter setting still detects the real interference reliably. Measured with
the dongle, 20 minutes with four simultaneous interference lines in the band:

| Frequency | reported before the filter acted | then as `carrier` |
| --- | --- | --- |
| -328.1 Hz | 6 | 112 |
| -584.5 Hz | 6 | 96 |
| -54.2 Hz | 6 | 10 |
| -498.0 Hz | 6 | 3 |

Each line is recognized after exactly six reports and suppressed from then on -
of 251 events, 29 remained. An interference line stands still, meteors do not.

## Event recording

![Waterfall section of an overdense Geminid with cuts in time and frequency](docs/manual/img/overdense-en.jpg)

*The image saved for an event: an overdense Geminid on December 15, 2026, 36.6 dB above the noise and 3.5 seconds long.*

The trigger fires only when a ping is already over. That is why ring buffers
for the spectrogram and the baseband IQ run along; writing starts `pre_roll`
seconds **before** the trigger. Without this, exactly the steep leading edge
would be missing that distinguishes underdense from overdense.

For each event, `events/YYYY-MM-DD/HHMMSS_mmm/` is created:

| File | Content |
| --- | --- |
| `spectro.png` | waterfall section plus time and frequency cuts |
| `audio.wav` | baseband mixed to 800 Hz - for listening |
| `iq.npz` | decimated IQ for later analysis |
| `trace.npz` | peak frequency and SNR per row |
| `meta.json` | all key figures plus receiver settings |

In addition, a row in `events/events.db` (SQLite) for later statistics. Writing
takes place in a separate thread - a PNG costs more than a hundred
milliseconds, and done in the DSP thread this tears holes in the data stream
(measured: 124 dropped blocks in 45 s before this was separated).

**The screenshot shows the event in three ways.** The waterfall section alone
is deceptive for weak events: 13 dB above the noise is only a few dB above the
strongest noise outlier of the same row, and no color scale turns that into a
visible spot. Beside it there are therefore a cut in time (the peak bin over
the whole section) and one in frequency (the whole band at the moment of the
peak), in which the strongest noise outlier is drawn as a reference line. If
the marker is below it, there was nothing - and one should be able to see that
without resorting to the archive.

## Archive and re-evaluation

With `--archive PATH` a continuous spectrogram archive runs along: one file per
hour, and per row a float64 time stamp and one uint8 per bin (0.5 dB per step).
That costs **837 MB per day** instead of 3.4 GB in float32.

```bash
.venv/bin/python -m meteorscan --source rtl --archive archive --headless
.venv/bin/python -m meteorscan --replay archive/2026-08-21 --threshold 16
.venv/bin/python -m meteorscan --stats
```

Why this matters early on: detector parameters change, good nights do not. With
the archive, every past night can be sent through the detector again without a
receiver - in a test the re-evaluation yielded 40 events against 39 in the live
run, and the difference lies solely in the warm-up phase at the beginning of
the file.

Be careful with lower thresholds: for December 14, 2026, 12 dB instead of 13
yielded 1534 supposed meteors instead of 250, and 11 dB more than 13000 -
almost all of the additional ones are noise.

Three design decisions that have proved their worth:

- **Fixed reference level** (-160 dB, 0.5 dB per step) instead of an estimate
  from the first rows. The first design derived it from the first row - the
  least reliable one of all, because right after tuning an RTL-SDR delivers
  nonsense at first. In one measurement run this put the reference 120 dB too
  low, and 0.73 percent of the values were clipped at the top and thus
  destroyed. As a side effect, archives with a fixed reference can be compared
  directly across sessions.

- **Time stamp per row** instead of start time plus row rate. Costs one percent
  of space and makes the archive immune to gaps - otherwise a single dropped
  block shifts the entire time axis after it.
- **Number of rows from the file size** instead of from the metadata. This way
  even a recording that was cut off hard can be read completely.

The archive contains no IQ - so a re-evaluation creates PNG and metadata, but
no WAV.

## Long-term monitoring of the noise floor

The detector works relatively: it reports how far an event is above the noise.
That makes it insensitive to a drifting noise floor - and blind to it. If the
noise floor rises by 6 dB over weeks, half of the weakest meteors fall below
the threshold without anything in operation pointing to it. The count drops,
and one blames the sky.

That is why a separate series runs along: **one row per minute** in the same
database that holds the events. It is on by default, because it costs a
measured 129 bytes per section - 180 kB per day, 66 MB per year - and 12
microseconds per waterfall row, so 0.015 percent of computing time. Unlike the
archive, it can never be obtained afterwards if it was off.

```bash
# Evaluation and chart (default: events/events.db -> noise.png)
.venv/bin/python -m meteorscan --noise
.venv/bin/python -m meteorscan --noise --noise-days 30 --noise-out month.png

# Fill in the series afterwards from an existing archive
.venv/bin/python -m meteorscan --noise-scan archive
```

Filling in from the archive runs at about **5800 times real time** (one hour of
material in 0.6 seconds) and can be repeated at will: the time grid is fixed,
so a second pass hits the same sections and overwrites them with the same
values.

### What is measured - and why this way

**Per row, the median over all frequency bins.** A meteor occupies one to three
of more than eight hundred bins; the median is unaffected by it - measured, a
40 dB echo across three bins shifts the noise floor by 0.001 dB. A broadband
impulse, however, raises the whole band and is counted as such instead of
distorting the noise floor.

**Per minute a trimmed mean, not a median.** The archive stores in steps of 0.5
dB, and in a quiet night the band median of a row took on just ten different
values. A median over these would itself lie on the coarse grid and show steps
instead of drift. The mean over seven hundred rows, in contrast, resolves 0.02
dB - the noise spreads the values over the steps and acts like a dither. It is
trimmed to the middle eighty percent so that individual impulse rows do not
interfere after all.

**The span between the quietest and the loudest row** is stored beside it. It
is the most informative by-product: a wide span means restless surroundings, a
narrow one means that the receiver essentially hears itself.

**The gain is recorded too.** If it changes, a jump in the noise floor is a
change of equipment and no statement about interference - the report marks the
spot and warns instead of reporting a drift.

### Interference lines: why not by height

It seems obvious to take the strongest excess of a single bin as an indicator
of interference. That is deceptive: measured over our own archive, the maximum
over 819 bins is **about 3 dB** above the noise floor even for **pure noise**,
and its distribution is a smooth bell right there. A fixed dB threshold would
therefore have reported noise as an interference line.

What separates an interference line from noise is not its height but its
constancy: it is always in the same bin. Counted over many sections, the
maximum of a noisy band is uniformly distributed, so it follows a Poisson
distribution with `lambda = sections / bins`. In our own archive (1344
sections, 819 bins, `lambda` = 1.6) the most frequent bin had 7 hits with a
threshold of 9.7 - correctly recognized as nothing. The self-test checks both
directions: a built-in line is found in 480 of 480 sections, and pure noise
reports nothing.

### What the value is not

A level in dBm. Without calibration against a known source, the value is in
dBFS and comparable only with itself - that is, for as long as gain, FFT length
and antenna stay the same. For the question at hand ("is it louder today than
last week?") that is entirely sufficient.

### What came out of it

The first run over the existing 22 hours of archive showed something that could
not be seen in the list of events:

```
2026-08-21 20:48 to 2026-08-22 22:33 UTC   1344 sections, 22.4 h measured
  Median            -91.58 dBFS
  quietest minute   -96.26 dBFS  (2026-08-22 08:47 UTC)
  loudest minute    -87.74 dBFS  (2026-08-22 19:50 UTC)
  Span                8.52 dB
```

At **04:12 UTC the noise floor drops by 3.5 dB within one minute** and then
stays there for seven hours. At the same time the fluctuation of the minute
value shrinks from 1 to 2 dB to 0.04 dB - the statistical lower limit, so
purely thermal noise without any external contribution. From 04:12 on, the
receiver essentially heard itself.

The list of events would not have revealed this: in exactly these hours the
count was highest (21 in hour 06), which without the series looks like a
beautiful morning maximum. The two are compatible - a noise floor that is 4 dB
lower lets weaker echoes above the threshold -, but how much which night counts
can only be judged with the series beside it.

The daily course over the remaining hours is as expected: quiet between 21 and
03 UTC, a rise of about 3 dB over the afternoon with the maximum around 16 to
19 UTC.

### In the daily report

The HTML report gets its own section with the course of the night and a tile
with median and span.

If an archive is available, **the report first fills in the series for its day
itself**. Without this, you end up with a report that omits the section without
comment - namely whenever no series was running in the night in question.

Filling in concerns only this one day, and only what is missing is calculated.
Measured on the same night:

| Run | Duration |
| --- | --- |
| first report, database without any series | 14.1 s (1239 sections from 20.6 h) |
| second report, series present | 1.7 s |
| report with `--daily-no-noise` | 1.6 s |

So the check costs 0.1 seconds - at that point it is no longer worth switching
it off.

```bash
# Report with filling in (default as soon as there is an archive)
.venv/bin/python -m meteorscan --daily --report-archive archive

# ... without filling in - in case the archive is on a slow disk or you
# deliberately want the report the way it was
.venv/bin/python -m meteorscan --daily --report-archive archive --daily-no-noise
```

An hour counts as covered by looking at which sections it *will* deliver at
all: only the time stamp column of the archive file is read for this, not the
power values - 8 instead of 18 milliseconds per hour -, and the same rule is
applied to it as when writing (a section counts if it has enough rows).

The first design instead estimated from the beginning and the end how many
sections to expect and let a shortfall of 2 percent pass. That failed on real
dropouts: two hours with gaps never counted as covered and were calculated anew
for every report - 94 sections, every time. With the same rule on both sides
this disappears: the second run over a completely covered archive takes 0.10 s
and calculates nothing.

## Three-dimensional view of single events

![Event as a surface over frequency and time](docs/manual/img/event3d-en.jpg)

*An event as a surface over frequency and time, drawn with `--plot3d-dark`.*

```bash
.venv/bin/python -m meteorscan --config config.toml --plot3d best \
    --report-archive archive
```

Draws an event as a surface over frequency and time. It can be selected in
three ways: `--plot3d 42` takes the event ID from `events.db`, `--plot3d
2026-08-22T04:24:27` a UTC time, and `--plot3d best` the strongest meteor event
of the database. `--plot3d-view ELEVATION,ROTATION` sets the viewing angle
(default 55,-62 - steep enough for the structure of an echo in the
time-frequency plane to become legible, flat enough for the height to be read
comfortably; from a flat view a Doppler drift disappears behind its own ridge,
from a very steep one the height information does), `--plot3d-dark` switches to
a black background with white text - the lower end of `inferno` is itself
almost black, the noise carpet gets lost in it and the peak stands free. If the
ID belongs to a recorded event, the image is stored as `spectro3d.png` in its
folder, otherwise below `--report-out`.

### The window follows the event

A fixed window of 20 s and 1200 Hz shows a typical echo as a needle. Measured
on our own data, an underdense echo lasts 0.8 to 1.5 s and is 2 to 70 Hz wide -
that is four percent of the time axis and a few percent of the frequency axis.
You see *that* there is something but not what it looks like.

That is why `--plot3d` crops to the extent of the event as soon as it knows one
(event ID or `best`). From `duration`, `f_min` and `f_max` of the database a
window is built that contains the event in the middle and the same extent again
as a margin on each side - without this margin one could not see that there is
nothing around it, and that is exactly the message.

| Option | Effect |
| --- | --- |
| `--plot3d-span 20` | time window by hand instead of `auto` |
| `--plot3d-pad 2` | more margin: multiple of the event's extent per side (default 1.0) |
| `--bw 400` | bandwidth by hand - stays centered on the event |
| `--plot3d-full` | the whole band instead of the cropped section |

Time and frequency are independent of each other here: whoever sets
`--plot3d-span` does not necessarily want to see the whole band - and certainly
not a narrow band around 0 Hz that does not even contain the echo at -101 Hz.
So the frequency section always moves to the event.

The lower limits are 4 s and 100 Hz. Below that, fewer than about 47 rows and
68 bins remain, and the surface becomes so coarse that the facets catch the eye
more than the event does. For event 199 (0.94 s, 70 Hz Doppler span) the margin
applies instead: 3.9 s x 211 Hz instead of 20 s x 1198 Hz - a needle turns into
a ridge from which the drift can be read.

### The noise floor comes from a wider window than the image

Otherwise the cropping would have harmed itself. The height is the distance to
the noise floor, which is estimated per bin as a lower quantile over time - and
that takes rows. Measured on a real night, the estimate scatters over the bins
by **1.44 dB if only 53 rows are available but only by 0.50 dB with 703**.
Since the true floor is practically constant over a hundred hertz, this scatter
is purely an estimation error.

On the surface it looks like structure, and it works in both directions: a bin
whose floor came out too low sticks out too high, one with too high a floor
disappears. So a cropped window would have built itself a noise mountain range
that does not exist.

The floor is therefore estimated from 60 s, regardless of how much is shown. In
the self-test - where the true floor is known because the noise was generated
at -95 dB - this reduces the mean estimation error from 1.10 dB to 0.29 dB.

**The data comes from the archive, not from the event folder** - that contains
only the track, here it is the whole band over the whole time. So it does not
work without an archive.

Several decisions went into the display:

- **Height is the signal-to-noise ratio, not the raw level.** The raw level
  carries the slope of the band and the absolute reception level with it;
  neither says anything about the event, and both make two images incomparable.
- **Downsizing uses the maximum, not the mean.** A meteor occupies one to three
  of more than eight hundred bins. Averaging eight of them can lose it entirely -
  in the self-test, -1.2 dB remain of a 25 dB peak after averaging, but the
  full 25 dB with the maximum. With the usual windows no downsizing takes place
  at all; with 900 points per axis the grid is larger than the band.
- **At the bottom it is cut off at the median.** The downward outliers of the
  noise reach -25 dB, carry no information and would hang a curtain in front of
  the surface. Nothing is touched at the top.
- **The base has the scale of the measurement.** A waterfall row is drawn as
  long as a frequency bin is wide; the shape in the image is thus the shape in
  resolution cells. Before, the aspect ratio was fixed (1.53) and was right
  only by chance: for a narrow window it was correct (1.48 in cells), for an
  echo with Doppler span it was off by a factor of 2 (1.53 against 3.09) - the
  same event looked longer or wider than it is, depending on the window. Very
  unequal windows are capped at 2.6, otherwise the time axis would become a
  strip with the full band.
- **The height axis grows with the viewing angle.** At 75 degrees it would
  appear barely a third as long as at 34 - without compensation the dB values
  would be on top of each other and the height information gone. Half of it is
  compensated (with the square root of the cosine ratio, capped at a factor of
  2); fully compensated, the surface would be a tower in a steep view. In
  addition, the steeper the view, the fewer tick marks on the height axis.
- **A gap remains below the surface.** After the cutoff its floor lies exactly
  on the median - and thus at the same height as the lower axis line. The two
  then fight pixel by pixel over which is in front, and the axis appears
  dashed. Four percent of air settle the dispute without the surface visibly
  floating.
- **The surface gets the space, not the scale.** By itself a 3D axis keeps
  plenty of distance on all sides - measured, only twelve percent of the pixels
  carried data, the rest was margin and labels. The axis therefore covers the
  whole figure and is enlarged once more within itself; that achieves
  twenty-one percent. In addition there are at most five tick marks per axis at
  round values: the default goes by the length of the axis in inches and set
  more than a dozen in a cropped window, and values such as 17.5 dB read like a
  precision that is none.

What the view is **not** good for: borderline cases. What is 13 dB above the
noise remains a bump in the carpet in three dimensions too. Whether there is
anything at all is answered by the cuts in `spectro.png`.

### In the daily report: attached, not shown

In the daily report, strong events get a download icon for the
three-dimensional view as a PNG. It is **not** displayed - the report already
contains the waterfall section with its cuts, and two hundred kilobytes per
event just for a second view of the same echo would be poorly spent.

**Two triggers, combined as an OR** - strong enough *or* long enough will do.
The second has a reason of its own: a long echo is worth the 3D view even if it
stays weak. Only beyond one second does the Doppler spread out visibly, and
that is exactly what the third axis shows; a short strong echo is a ridge, a
long weak one a ridge with a course. Neither meets the threshold of the other.

```toml
[report]
plot3d_min_snr = 16.0     # signal-to-noise ratio in dB
plot3d_min_ms  = 1000.0   # duration in milliseconds
```

0 switches off the respective trigger, 0 for both the three-dimensional views
altogether. `--daily-3d-snr` and `--daily-3d-ms` override them for a single
run. Views are calculated only for events that also made it into the gallery;
without `--report-archive` there are none at all, because the data for them
exists only in the archive - the card then has no icon instead of offering a
dead button.

The value is compared **as it appears on the card** - the SNR rounded to one
decimal place, the duration to two. The first design took the full value: event
126 with 15.9712 dB, shown in the report as "16.0 dB", got nothing at a
threshold of 16.0. A limit that cannot be seen in the report is not one.

Measured on a real night (143 meteors, 12 of them from 16.0 dB):

| | Report | Duration |
| --- | --- | --- |
| without three-dimensional views | 15.7 MB | 1.7 s |
| with 12 views from 16 dB | 17.8 MB | 4.4 s |
| with 5 views from 20 dB | 16.6 MB | 3.0 s |

That is about 180 kB per event. It became possible only through a second look
at the reading: `window()` used to unpack every archive hour completely just to
check whether it covers the point in time - 1186 ms per image. Now the time
stamps are read first and then only the section needed is unpacked, 47 rows
instead of 42188: **97 ms**. Without this, a report with a dozen views would
have cost half a minute.

## Evaluation: colorgramme and export

![Colorgramme of five days](docs/manual/img/colorgramme-en.jpg)

*Five days around the maximum of the Geminids 2026 as a colorgramme, here from the statistics page of the web interface.*

```bash
.venv/bin/python -m meteorscan --report events/events.db \
    --report-archive archive --report-out report
```

Three files are created per month:

| File | Content |
| --- | --- |
| `colorgramme_YYYY-MM.png` | hours horizontally, days vertically, color = meteors per hour of observation |
| `RMOB<MM><YYYY>.TXT` | days as rows, 24 hours as columns, semicolon; raw counts |
| `hourly_YYYY-MM.csv` | one row per hour: count, coverage and rate |

Only `underdense`, `overdense` and `head_echo` are counted - interference lines
and aircraft stay out.

Things that easily go wrong:

- **Not observed is not zero.** Hours without a running receiver are shown in
  gray in the colorgramme, not in black. Otherwise a night without reception
  reads like a night without meteors - and exactly that is how false activity
  curves come about.
- **The coverage comes from the archive, not from the list of events.** The
  list of events knows only when something happened, not when observation took
  place. With `--report-archive` it is counted to the hour how much of it was
  really recorded - including gaps from dropouts, because the archive has a
  time stamp per row. Without it, the report falls back to the rough assumption
  that observation was continuous on days with events.
- **Partial hours distort rates.** That is why the colorgramme, the mean, the
  maximum and the busiest hour are normalized to the observing time: 3 meteors
  in half an hour are a rate of 6. `hourly_*.csv` has all three columns,
  `count`, `coverage` from 0 to 1 and `rate`. Below 20 % coverage, that is 12
  minutes, there is no rate: the column stays empty and the colorgramme gray,
  because extrapolating from a few minutes produces outliers. The monthly file
  for RMOB keeps the raw counts.
- **The month is filled to its full length.** A monthly file always has all
  days, including those without observation.

On the RMOB format: rmob.org publishes no format specification. What is
documented is the file naming `RMOB<MM><YYYY>.TXT` and the convention of
separating hour and count by semicolons; this export is built accordingly.
**Before a real submission, please check it against the current requirements of
RMOB.**

## Daily report as HTML

![Beginning of a daily report with key figures and course of the day](docs/manual/img/report-en.jpg)

*The beginning of a daily report.*

```bash
.venv/bin/python -m meteorscan --config config.toml --daily \
    --report-archive archive
```

Writes `report/daily_YYYY-MM-DD.html`: key figures, course of the day,
colorgramme of the month with the day highlighted, duration versus SNR chart,
class overview, all screenshots and a table of events. Without `--daily-date`
the last day with events is taken; `YYYY-MM-DD`, `today` and `yesterday` are
allowed.

**The report is a single file.** Charts and screenshots are embedded as Base64 -
it can be moved, attached and archived without losing images. Nothing is
loaded from elsewhere, no script either.

### Light, dark or as the reader prefers

```toml
[report]
theme = "dark"   # or "light" or "auto"
```

`--daily-theme` overrides the value for a single run. The default remains
`dark`, so that an existing report looks the same as before when it is created
again.

With **`auto`**, both palettes are in the header as CSS variables, and
`prefers-color-scheme` decides. The charts cannot follow this - a raster image
knows no media query. They are therefore contained in the report **twice**, and
the CSS hides the wrong set. Measured, all charts together are 243 kB of 29.8
MB, so **0.84 percent**; next to the recordings the double set is negligible.

**The light palette is not the dark one with its ends swapped.** On white, the
accent `#ff7300` reaches 2.73:1 and is unusable there as a text color; light
therefore uses `#b85000` (5.02:1). The same applies to the class colors -
`#e9edf2` for underdense cannot be seen on white. The self-test does not check
for equality but for the only bar that can be held: **wherever dark achieves
4.5:1, light must do so too.**

### Eight accent colors

```toml
[report]
accent = "orange"   # blue, green, red, magenta, cyan, violet, gray
```

`--daily-accent` overrides the value; German names (`blau`, `gruen`, `rot`,
`violett`, `grau`) are accepted too. The color is used for links, tile values,
the outline of the day in the colorgramme and the lines in the charts.

**Each color has two versions, one per color scheme.** The same color cannot be
legible on black *and* on white. Both are searched for, not picked by hand: for
each hue the method takes the **most saturated** version whose contrast on the
tile surface matches that of the existing orange (6.06:1 dark, 4.63:1 light).
All eight therefore carry the same visual weight.

| Color | dark | light | | Color | dark | light |
| --- | --- | --- | --- | --- | --- | --- |
| orange | `#ff7300` | `#b85000` | | magenta | `#ff5cc3` | `#d60489` |
| blue | `#429eff` | `#046ede` | | cyan | `#04acc9` | `#037c91` |
| green | `#04b55c` | `#038242` | | violet | `#be7dff` | `#962eff` |
| red | `#ff6e63` | `#e01304` | | gray | `#949db0` | `#69707d` |

The weakest value across all sixteen versions is **4.52:1** - on the tile
surface, which sets the stricter condition than the page background. Orange is
bit for bit the same as before, so that existing reports look the same when
created again.

**Red and violet are desaturated in the dark scheme, not darkened.** At full
saturation they do not reach this contrast level: red enters the luminance with
0.2126, green with 0.7152. That costs color, but not legibility.

The text *on* the accent - in the pressed button, in the browsing arrow - is
determined anew for each color instead of being carried over: what is right on
orange is not right on violet.

**The logo does not change color.** It is a file; the report cannot recolor it.
Whoever changes the accent creates it anew:

```bash
python -c "from meteorscan.ui.logo import write_pair; write_pair(accent='blue')"
```

Two places needed more than one color:

- **Days not observed in the colorgramme.** On a dark background, dark gray
  reads as absence; on a light one the same value would stand there as a heavy
  block and look like "very much" instead of "nothing measured".
- **The logo.** A gray that works on both backgrounds reaches at most 3.98:1.
  That is why there is an `assets/logo-light.png` beside `assets/logo.png`, and
  the report uses it in the light scheme. **The rule applies to every logo:**
  if there is a `<name>-light.png` beside `<name>.png`, it is used for light.
  If it is missing, the one image is used - that is then a decision, not a
  silent error.

Both versions of the default logo are created with:

```bash
python -c "from meteorscan.ui.logo import write_pair; write_pair()"
```

**A click on a recording shows it large** - an overlay with an X to close it,
or Esc; browse with the arrows on the left and right or with the arrow keys.
The gallery and the large view use the same embedded image: the screenshots are
embedded in full resolution (990 pixels) as JPEG, measured 138 kB per image
instead of 217 kB as PNG. Embedding two versions would double the report for no
gain. **The report shows every recording of the day**, in chronological order.
`--daily-shots N` caps the number if that becomes too heavy; the strongest ones
are then included. The default is 0, so no cap.

**Four icons per recording**, on the tile as well as in the large view:

| Icon | What it does |
| --- | --- |
| **i** | unfolds the metadata: time to the millisecond, class, SNR, duration, peak frequency, Doppler drift, bandwidth, rows, frequency span, transmit and tuning frequency, baseband rate, FFT and hop size, source, folder |
| **Triangle** | plays the recording; a second click stops it, and only one ever plays at a time |
| **Sound track with an arrow** | downloads the recording as a WAV, the way it is embedded (trimmed and resampled, see below); if the WAV file is missing, so is the icon |
| **Arrow** | downloads the image, named after day, time and event number |

The header data comes from the `meta.json` beside the image; if it is missing,
the values from the database remain. In the large view the same four icons are
below the image, with **i** and the **space bar** as keyboard shortcuts.

**The sound is trimmed and resampled.** The recorder puts the baseband on an
800 Hz tone and filters at 1.5 kHz - above a sample rate of 8 kHz there is
nothing left that could be heard. Together with trimming to the event plus 1.5
s before and after, a recording shrinks from a measured 195 kB to 53 kB.
`--daily-no-audio` leaves the sound out altogether.

Measured on a real night, a report with 60 recordings weighs 16.0 MB, without
sound 11.6 MB - Base64 adds a third on top. Without a cap, the same day grew to
38.7 MB with all 143 meteors. If you need it lighter, lower `--daily-shots` or
leave out the sound with `--daily-no-audio`.

To keep the browser from collapsing with so many images, the recordings carry
`loading="lazy"`: only what scrolls into view is built. The sound is attached
with `preload="none"` anyway and is touched only when it is played.

The download button gets its address only in the browser, from the image beside
it. If it were in the HTML, every image would be in the file twice. It
therefore delivers the embedded version (990 px JPEG), not the original PNG
from the event folder.

Header and location come from `[station]` in the configuration:

```toml
[station]
beacon  = "GRAVES"
name    = "Jane Doe"
qth     = "Exampletown"
locator = "JO40IC"
lat     = 50.11
lon     = 8.68
alt     = 40.0
logo    = "assets/logo.png"
url     = "example.org"
```

The location also serves as the default for the ADS-B matching: if there is no
`rx_lat` in `[adsb]`, the scanner takes the one from `[station]`. `--station
LAT,LON[,ALT]` sets it on the command line.

### A beacon other than GRAVES

The default is GRAVES on 143.050 MHz. But nothing is calculated with this
number anywhere: the scanner takes the wavelength for the Doppler from `[radio]
signal_freq` and the direction from `[adsb] tx_lat`/`tx_lon`. Entries in three
groups are enough for another beacon - for example **BRAMS** (Dourbes,
Belgium):

```toml
[radio]
signal_freq = 49_970_000.0
tune_freq   = 49_968_000.0

[station]
beacon = "BRAMS"

[adsb]
tx_lat = 50.0970
tx_lon = 4.5880
```

`[station] beacon` is purely a label, but it belongs there: it appears in the
report header, in the bearing above the waterfall, in the status line of the
headless run and in the comment of the Linux launcher. These places used to say
"GRAVES" in all cases - even on the way to Dourbes. If left empty, the
information is omitted instead of a name being invented.

Measured from Duesseldorf:

| | GRAVES | BRAMS |
| --- | --- | --- |
| Frequency | 143.050 MHz | 49.970 MHz |
| Wavelength | 2.096 m | 5.999 m |
| Direction | 192.6 degrees (SSW) | 231.8 degrees (SW) |
| Distance | 441 km | 200 km |
| Scattering point | 23 degrees high | 44 degrees high |

**The Doppler is 2.86 times smaller with BRAMS**, because the wavelength is
almost three times longer: 100 m/s of high-altitude wind produce 33 Hz
monostatically instead of 95. The band of +/- 600 Hz would be even more
generous there than here - for GRAVES a measured +/- 300 Hz suffice, for BRAMS
accordingly about +/- 120 Hz. The resolution of 1.46 Hz, however, remains
right: the echo width comes from the duration, not from the wavelength.

Two things are **not** checked by this: the thresholds of the detector were
measured against GRAVES simulations, not against 6 m reception, and how an
RTL-SDR performs at 50 MHz is unknown - the R820T covers the range from 24 MHz
but is less sensitive at the lower end, and 49.97 MHz is close to the 6 m
amateur band.

### Two instances in parallel

Possible - GRAVES and BRAMS at the same time, two dongles via `[radio]
device_index`. There is no lock and no single-instance protection. Measured
before the filter was sped up, a headless run costs 3-5 percent of a core and
about 100 MB; two in parallel ran without a single dropped block.

**But each instance needs its own directories:**

```toml
[record]
directory = "graves/events"
[archive]
directory = "graves/archive"
```

In addition its own `--report-out`, otherwise the second run overwrites the
daily report of the first.

**`--daily`, `--report`, `--noise` and `--stats` follow `[record] directory`.**
Without an argument they take the database that *this* configuration writes to -
it used to be fixed to `events/events.db`, and two instances with separate
directories got the same report from both, namely that of a third database. An
explicit argument (`--daily path/to/events.db`) still overrides the
configuration, and without a configuration file it remains `events/events.db`
as before.

**Why this is more than tidiness.** If two scanners point to the same archive
directory, their rows end up alternately in the same hourly file, and the
sidecar file is won by whoever writes last. Measured, this produced a
structurally valid file with **398 instead of 198 rows**, half of them recorded
on a frequency that is not noted there - without an error message.

The archive writer now checks this when opening: if `bins`,
`freq_lo`/`freq_hi`, `row_rate`, `offset_db`, `step_db` or `signal_freq` do not
match what is already in the file, nothing is written. The message names the
field, both values and the way out:

```
[archive] disabled: .../19.bin belongs to a different recording
(signal_freq: found 143050000.0, now 49970000.0). Is a second scanner writing
to the same archive directory? Every instance needs its own.
```

It is switched off **immediately**, not only after the five errors granted to a
write error: a full disk may resolve itself, this never would. The scanner
keeps running and counting events - only the archive is silent.

Two cases deliberately do *not* trigger it: restarting the same instance in the
middle of the hour appends normally, and an old archive without `signal_freq`
is left in peace - what is not stated there cannot be refuted.

**The event database keeps the beacons apart.** Each event carries its beacon
in the column `beacon`. Without it, two beacons in one file could not be
separated: `peak_freq` is an offset from the respective center frequency, and
-324 Hz then means 143.0497 MHz in one row and 49.9697 MHz in the next.

Existing databases get the column by `ALTER TABLE` at the next write; older
rows keep the empty text - unknown is more honest than guessed. When reading, a
missing column is filled with an empty string instead of losing the day.

If the recorder finds another beacon in a file, it says so:

```
[events] .../events.db already contains events from GRAVES, now BRAMS is being
written. The column keeps the two apart, but the daily report counts them
together - better use a separate [record] directory per instance.
```

Unlike with the archive, nothing is switched off: nothing is lost here, and the
file remains usable. The daily report then names both beacons in its header
(`BRAMS + GRAVES`), **omits the frequency** - it would be wrong for one of the
two - and states below that rate, course of the day and class overview count
them together.

**The header names what was recorded, not what is configured.** If the data
contains a beacon, it overrides `[station] beacon`; otherwise the configuration
applies. An old day would otherwise claim to have been recorded on the beacon
you happen to listen to today.

**What is missing is left out.** Each line of the header block stands on its
own: without a name the bold line disappears, without a locator the place name
stands alone (without a dangling `·`), and without `url` there is no link.
`alt` is attached to the coordinate line (`51.23°N 6.79°E · 40 m`) instead of
getting its own - alone it would be an altitude without a place. The default is
`None` and not `0.0`, so that "not entered" can be distinguished from "at sea
level": otherwise every unconfigured report would get a `0 m`, and a location
on the coast would not be allowed to keep its zero. If nothing at all is set,
the whole block disappears instead of standing there as an empty box. The
defaults are empty or `None` - in particular `lat` and `lon` are *not* preset,
so another operator does not get Duesseldorf coordinates in their report.

One exception makes itself heard: **if only one of the two coordinates is
given**, the scanner says so at startup. Half a coordinate is not a location
and is discarded - omitted silently, it was the quietest error in the whole
configuration, and it used to travel as `rx_lon = None` all the way into the
ADS-B geometry.

**Without a logo of your own, the default is in the header.** `assets/logo.png`
ships with the tree: the word mark `Meteor-Scanner` in two colors - `Meteor-`
in the text color of the report, `Scanner` in the accent -, preceded by the
meteor from the program icon. It is intended that header and browser tab carry
the same mark.

It is drawn, not painted, and can be created again if the accent color changes:

```bash
python -c "from meteorscan.ui.logo import write_pair; write_pair()"
```

It was tuned not to the file but to the display: the report shows the logo with
`height: 44px`, and there the meteor turns into a smear below 0.6 of the height
and crushes the text above 0.8. Measured at 44 pixels, the value is 0.72.

**The program icon is in the header as a favicon** - the same one that sits in
the Dock and in the window, from `[ui] icon` or drawn if nothing is given
there. It is **drawn separately in two sizes** (16 and 32 pixels, 2.7 kB
together) instead of once in large and scaled down by the browser: below 64
pixels, `ui/icon.py` draws the white-hot head relatively larger, because
otherwise it washes out to a dull gray when scaled down. Measured by the color
energy of the streak, this gives **116 % more** at 16 pixels and 64 % more at
32 pixels - exactly the correction that would be lost if the scaling were left
to the browser. An icon path that leads nowhere does not cost you the report:
the meteor is then drawn.

Two things the report deliberately does differently from a mere count:

- **The rate is normalized to the observing time**, not to 24 hours. An hour in
  which the receiver ran for only 30 minutes counts double. Without
  `--report-archive` this observing time is only estimated - the report then
  assumes continuous reception between the first and the last event and says so
  in the text.
- **The coverage is shown below the course of the day.** A low count in an hour
  without a receiver is not a minimum of activity, and one should be able to
  see that without putting the CSV beside it.

## Web interface for the home network

![Page Live of the web interface](docs/manual/img/live-en.jpg)

*The page Live: every number states the period it refers to.*

![Page Statistics of the web interface](docs/manual/img/statistics-en.jpg)

*The page Statistics with the Geminids 2026.*

```bash
.venv/bin/python -m meteorscan --config config.toml --serve
```

Then open `http://<name-of-the-computer>.local:8143/` in a browser on any
device in the home network. The web interface is a **separate process** that
only reads: the database (`mode=ro`), event folders, the age of the archive
file and the log. It can therefore be started and stopped at any time, even in
the middle of a production run, without touching the reception. It does not
load Qt, and it needs nothing to serve pages beyond the standard library.

- **Live** always shows the last 24 hours, rolling and not from midnight, and
  states the period with times for every number: receiving or stopped, meteors
  of the last 24 hours and of the last hour, noise floor of the last minute,
  watchdog restarts since the scanner was started, meteors per hour as bars,
  and the meteors themselves with spectrogram and sound. Without meteors there
  is only a line with the last one; older days are under Days. A click on an
  image opens the large view as in the daily report (browse with the arrow
  keys, `i` for the metadata, space bar for the sound, Esc closes it). Image
  and recording can be downloaded from the card and from the large view, the
  recording as the full `audio.wav` from the event folder. The tiles reload
  every 15 s, the whole page every five minutes, but not while an echo is
  playing or the large view is open.
- **Days** lists all days with events, each with all events of the day and the
  daily report, if there is one.
- **Statistics** calculates over a freely selectable period (date fields, or
  Today, 7 days, 30 days, This month, All; at most 400 days), if needed
  narrowed down to full hours in UTC, for example from December 13, 18:00 to
  December 14, 06:00. The time applies to the beginning and the end of the
  whole period, not to each day in it, and affects key figures, charts and CSV;
  the RMOB file stays with the full month. It shows key figures with observing
  time and strongest hour, and charts - the linear course (every hour a bar,
  stacked by class, with marks at midnight and 12:00 for up to 16 days), the
  days on top of each other over the time of day (extrapolated to the observing
  time, with the mean) and the colorgramme. Every chart can be downloaded as a
  PNG, and the numbers behind it as CSV per hour and class as well as per
  meteor. In addition there are the distributions (SNR, duration and peak
  frequency as histograms stacked by class with the median, duration versus
  SNR; the duration with one bar per spectrogram row, collected above 2.5 s)
  and the noise floor of the period with impulses, grid and daily course, so
  that a drop in the rate can be attributed to the receiver or to the sky. SNR
  and duration are also shown as a time series (two axes over the same time,
  duration logarithmic): median and middle half per time section - one hour to
  one week, depending on the length of the period, from 5 meteors -, with the
  individual meteors as dots behind them. **Rejected** shows aircraft,
  interfering carriers and broadband interference from the table `rejected`:
  course per hour, total over the time of day, and duration versus SNR with the
  meteors pale behind it, plus a CSV. What stays below the trigger threshold of
  the detector (13 dB) never becomes an event and does not appear there either.
  **Meteor shower** compares the counted rates with what a known shower should
  deliver at this station: a trail is heard only if it reflects the beacon to
  the receiver, and that depends on the position of the radiant
  (`report/showers.py`). Only three strengths are fitted - constant background,
  daily course of the sporadics, shower; maximum, radiant and duration come
  from the IMO calendar 2026 and from Jenniskens 1994. The model knows no
  antenna patterns, so individual hours can deviate. Needs `[station]
  lat`/`lon`, at least 48 h of observing time and 50 meteors, at most 31 days.
  The comparison of years lays the same calendar period (up to 366 days) from
  all years with data on top of each other - up to three days as hourly rates,
  beyond that as daily rates, always meteors divided by observing time; it
  appears as soon as the period exists from two years. For every month of the
  period, the RMOB monthly file can be downloaded, the same as with `--report`
  (on the format, see the note there). The observing time comes from the
  spectrogram archive; hours with less than 20 % observing time count as not
  observed and are shown in gray instead of as zero.
- **Reports** shows the daily reports and creates a new one for today,
  yesterday or a date at the press of a button.

"Receiving" means: the archive file of the current hour is younger than 30 s.
That is a more honest sign of life than the process, because a stalled dongle
leaves the process alive and the archive standing still. Without an archive,
the noise series applies instead (younger than three minutes).

**Automatic daily report.** The report of the previous day is created once a
day from `daily_at` (default 00:15 UTC), with the night complete and the last
archive hour closed. What counts is the reception, not the events: a day on
which the noise floor was measured gets a report even without a single event,
a day without reception gets none. A report for the current day every N minutes is possible
with `report_every` but off by default: it is recalculated completely each time
(a full day comes to about 66 MB and takes about a minute), whereas the live
view costs nothing. Reports always run as a separate process with `nice -n 15`,
and only one at a time.

**Starting automatically.** As a background service, the interface starts at
login and restarts by itself after a crash (throttled to 30 s, with `Nice 10`,
output to `web.log`). This creates the service file:

```bash
.venv/bin/python -m meteorscan --config config.toml --make-web-service
```

On macOS this creates a LaunchAgent in `~/Library/LaunchAgents/`, on Linux a
systemd user unit in `~/.config/systemd/user/`. The name follows from
`[station] url` - `example.org` becomes `org.example.meteorscan.web`, and
without an address it is `org.meteorscan.scanner.web`. The working directory is
the project directory (the paths in `events.db` are relative). The service is
not loaded; the call prints the matching commands, on macOS for example:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.example.meteorscan.web.plist
```

```bash
launchctl kickstart -k gui/$(id -u)/org.example.meteorscan.web
```

```bash
launchctl bootout gui/$(id -u)/org.example.meteorscan.web
```

Load, restart after a code change, switch off. Because of `KeepAlive`, `pkill`
does not help here: launchd starts the server again after 30 s.

**What it does not do.** No login, no control of the scanner, no live
waterfall. Only PNG, WAV, HTML, JSON and CSV from `events/` and `report/` are
served. `config.toml`, `iq.npz` and the database itself stay closed, also via
`..` in the address. With `lan_only = true` (default) only senders from private
networks are answered. That helps against a port forwarded by accident but is
no substitute for a password: in the home network, everyone sees everything. A
report can only be started from the form on the page itself, not from someone
else's website.

```toml
[web]
host         = "0.0.0.0"      # "127.0.0.1" = from this computer only
port         = 8143
lan_only     = true
log          = "scanner.log"
reports      = "report"
recent       = 30
daily_at     = "00:15"        # UTC; "" = no automatic report
report_every = 0              # report for today every N minutes; 0 = off
```

## Your own icon and a launcher

```bash
.venv/bin/python -m meteorscan --config config.toml --make-app . --source rtl
```

Creates `Meteor-Scanner.app` - clickable, with its own icon in the Dock and in
the Finder. The bundle can be moved to the desktop or to `/Applications`.

**Everything that does not control the build goes into the start script.** So
you write the call exactly the way it should run later and just put
`--make-app` in front of it. `--config`, `--make-app` and `--make-icon` control
the build; everything else ends up in the bundle. The path to the configuration
is stored as an absolute path - the bundle later starts from the Finder, not
from this working directory.

**This applies to `--source` in particular.** The default is `sim`, the
generator without hardware. So a bundle without `--source rtl` starts the
simulator, and you notice only when there are too many beautiful meteors in the
waterfall. If you do not want to think of this with every build, write it into
the configuration:

```toml
source = "rtl"     # at the very top, before the first [group]
```

The order is: default `sim`, then `source` from the configuration, then
`--source` from the command line. When building, the command announces what it
has stored and warns if the simulator would come out of it.

More options can be added at startup without rebuilding - the start script
passes on whatever arrives:

```bash
open Meteor-Scanner.app --args --headless --archive archive
```

### The overnight run as a launcher

**A command line can do two things that would otherwise be lost in the
bundle:** keep the computer awake and write the output to a log. There are two
build options of their own for this. By hand, the usual overnight run is

```bash
caffeinate -is \
    .venv/bin/python -m meteorscan --config config.toml --source rtl \
    --archive archive --events events --headless > scanner.log 2>&1
```

and it is built as a launcher like this:

```bash
.venv/bin/python -m meteorscan --config config.toml --make-app . \
    --make-app-log scanner.log --make-app-awake \
    --source rtl --archive archive --events events --headless
```

The build announces what it has stored:

```
  Meteor-Scanner.app
Starts:  --source rtl --archive archive --events events --headless
  (configuration: /Users/.../config.toml)
Log: /Users/.../scanner.log  (appended, not overwritten)
Keep awake: caffeinate -is, tied to the scanner process
```

The bundle then contains:

```sh
#!/bin/sh
cd /Users/.../Meteor-Scanner || exit 1
printf '\n===== %s =====\n' "$(date -u '+%Y-%m-%d %H:%M:%S UTC')" >> .../scanner.log
exec >> .../scanner.log 2>&1
caffeinate -is -w $$ &
exec .../.venv/bin/python -m meteorscan --config .../config.toml \
    --source rtl --archive archive --events events --headless "$@"
```

With this, the night runs without a window: a double-click, the computer stays
awake, everything ends up in `scanner.log`, and in the morning `--daily` turns
it into the report. If you leave out `--headless`, the waterfall appears
instead - the same bundle, one option different.

**The headless run is ended with SIGINT, not with SIGTERM:**

```bash
pkill -INT -f "meteorscan.*--headless"
```

The scanner catches `KeyboardInterrupt` and then runs through its `finally`:
close the archive hour, close the database, print the summary. Measured on a
run via the launcher, the log then says

```
0 events, 0 recorded, 54 blocks (0 dropped), 56 rows
Archive: 56 rows, 0.0 MB
```

A `pkill` without `-INT` sends SIGTERM, and that ends Python immediately - the
run ends, but this summary is missing.

**The version with a window reacts to neither.** Qt sits in its own event loop
and does not pass SIGINT on to Python; an `osascript ... to quit` does not find
the program, because the interpreter runs from the Python framework and
presents itself to macOS as *Python*, not as *Meteor-Scanner*. There you quit
through the window - its `closeEvent` stops the chain and closes archive and
database. For an unattended run, `--headless` is the right version anyway, if
only because it can be ended cleanly from a script.

Is the archive lost if the program is cut off hard? No, only the last seconds:
the archive writer empties its buffer every 128 rows, so about every 11
seconds. After a SIGTERM in the middle of reception, 14336 rows (20.4 minutes)
could be read back completely - header, time stamps and all frames intact.

**Two copies of the bundle are not harmless.** Both carry the same bundle
identifier, and macOS resolves `open` via the identifier - an `open` on one
copy can start the other. So when trying out a second version, clear away the
old one first, or start the new one only via its full path in the bundle:

```bash
Meteor-Scanner.app/Contents/MacOS/meteor-scanner --heading
```

This bypasses LaunchServices altogether and is also the fastest way to check a
freshly built bundle without starting the reception.

Three decisions went into it:

- **Appended instead of overwritten.** `>` would delete the previous night at
  the second double-click. The separator line with a UTC time stamp keeps the
  runs in the log apart. Those who prefer to overwrite change the `>>` in the
  script - it is an ordinary text file.
- **`exec >>` instead of a redirection at the end of the line.** This way the
  scanner inherits the file channels already redirected; that then also applies
  to everything below it that produces output.
- **`caffeinate -is -w $$ &` instead of `caffeinate -is python ...`.** Put in
  front, `caffeinate` would become the main process and Python its child - the
  bundle would lose its name in the Dock. With `-w $$` it ties itself to *this*
  process, and because `exec` keeps the process ID, the lock ends exactly when
  the scanner ends, also in a crash. Verified with `pmset -g assertions`:
  `PreventUserIdleSystemSleep 1` during the run, afterwards `caffeinate` is
  gone by itself.

On Linux, `systemd-inhibit --what=idle:sleep` takes the role of `caffeinate`;
without systemd the option has no effect, and the build says so.

**The icon is drawn, not shipped.** A PNG in the repository would have to be
there in every size and would no longer match after every change of color.
Instead it is created in `meteorscan/ui/icon.py` from the same colors as the
waterfall, in exactly the size needed: a meteor with a white-hot head above the
night blue of the `sdr` color map. If you want an image of your own, enter it
in the configuration - it is fitted, not distorted:

```toml
[ui]
icon = "assets/my-icon.png"
```

The three formats are available individually with `--make-icon` (default:
`assets/`):

| File | What for |
| --- | --- |
| `icon.png` | 512 pixels, for everything else |
| `icon.icns` | macOS bundle, six sizes from 32 to 1024 |
| `icon.ico` | Windows shortcut, six sizes from 16 to 256 |

The ICNS file is created without `iconutil`: the format is a container of
identifier, total length and, per entry, four characters of type, four bytes of
length and the PNG data. That is ten lines, and it also works where Apple's
developer tools are missing. It was checked against `iconutil`, `sips` and
Pillow.

**The Dock icon arrives in two ways**, and both are necessary:

- When started from the Finder, macOS takes the `icon.icns` from the bundle.
  That is also the image on the bundle in the Finder.
- While the program is running, Qt sets it once more via
  `QApplication.setWindowIcon()` - so the window carries the same icon even if
  the scanner was started from the command line and no bundle is involved. The
  Cocoa part of Qt passes it on to `setApplicationIconImage:`, exactly the
  place the Dock reads.

**The bundle is a reference, not a copy.** It contains a short shell script:
change to the project directory, start the interpreter of *this* venv, append
`-m meteorscan --config <absolute path>`. Nothing is compiled, nothing is
packed; changed code runs at the next start. The price: if you move the project
or the venv, the bundle points to nothing - then run `--make-app` again.

There is a trap in it that did snap shut at the first attempt: the interpreter
must **not** go through `Path.resolve()`. In a venv, `bin/python` is a link to
the system Python, and whoever follows the link starts Python without the
packages of the venv. The bundle would then abort with "No module named
pyqtgraph" - when clicked, where nobody sees the message.

On Linux the same command writes a `.desktop` file with the PNG beside it. On
Windows there is no launcher; there you create a shortcut to `pythonw.exe -m
meteorscan` and select the `icon.ico`.

## Differences between macOS, Linux and Windows

The scanner itself is independent of the platform - NumPy, SciPy and matplotlib
run the same everywhere. What differs is everything the operating system
contributes: driver, launcher, keeping awake, ending.

| | macOS | Linux | Windows |
| --- | --- | --- | --- |
| Driver | `brew install rtl-sdr` | `apt install rtl-sdr`, exclude the DVB driver | Zadig: WinUSB instead of the DVB driver |
| Interpreter in the venv | `.venv/bin/python` | `.venv/bin/python` | `.venv\Scripts\python.exe` |
| `--make-app` creates | `Meteor-Scanner.app` | `meteor-scanner.desktop` + PNG | nothing - shortcut by hand |
| Icon | `.icns` in the bundle | PNG beside the `.desktop` | `.ico` from `--make-icon` |
| `--make-app-awake` | `caffeinate -is -w $$` | `systemd-inhibit --what=idle:sleep` | not implemented |
| end a headless run | `pkill -INT -f "meteorscan.*--headless"` | the same | no SIGINT; Ctrl-C in the window |
| Status | measured | checked in a container, without a real dongle | untested |

This is developed and in continuous operation on macOS. Status of the other
platforms on December 18, 2026:

| Platform | Status |
| --- | --- |
| Linux ARM64 | Debian 13, Python 3.13: full self-test passes |
| Linux AMD64 | Ubuntu 24.04, Python 3.12, emulated: self-test passes without the three time-critical groups |
| Raspberry Pi 5 | **untested**, by calculation about 7 % of one core |
| Raspberry Pi 4 | **untested**, by calculation about 16-22 % of one core |
| Windows | **untested** |

On both Linux variants, the following also worked: the launcher via `gio
launch`, ending by SIGINT up to closing the receiver, the window under X11 and
the web interface; `desktop-file-validate` and `systemd-analyze verify` have no
complaints. The dongle was a stand-in that delivers noise in real time - so USB
and driver are **not** checked.

The Pi values are extrapolated: headless with the archive, 1.18 % of one M6
core was measured under Linux ARM64, converted with the single-core value from
Geekbench 6 (M6 about 4650, Pi 5 about 764, Pi 4 247 to 340 depending on the
source). The event images and the process `rtl_sdr` are not included. Throttled
to 0.21 of a core - as much as the four cores of a Pi 4 achieve together
according to the worse value - the scanner kept up with real time. A 64-bit
system is required; for 32 bits there are no ready-made packages of NumPy and
SciPy.

**Linux.** Two things are different from macOS with the RTL dongle. First, the
kernel claims it as a DVB receiver when it is plugged in; the module must go:

```bash
echo 'blacklist dvb_usb_rtl28xxu' | sudo tee /etc/modprobe.d/no-rtl-dvb.conf
```

Second, access without `sudo` needs a udev rule - the package `rtl-sdr` usually
already brings it as `/lib/udev/rules.d/60-librtlsdr.rules`. For the RTL-SDR
Blog V4 the package must be 2.0.1 or newer (Debian 13, Ubuntu 24.04). The
window needs `libxcb-cursor0`, the bell `libva2` and `libpulse0`. The
`.desktop` file created belongs in `~/.local/share/applications/`;
`desktop-file-validate` tells whether it is in order. On a Raspberry Pi it
makes sense to run the scanner headless only - PyQt6 does not have to be
installed at all for this (see below).

**Windows.** There is no launcher. The way by hand: `--make-icon` writes
`assets\icon.ico`, then create a shortcut to

```
.venv\Scripts\pythonw.exe -m meteorscan --config config.toml --source rtl
```

enter the project directory under *Start in* and select the `icon.ico` under
*Change Icon*. `pythonw.exe` instead of `python.exe` suppresses the console
window. For a log, use a `.cmd` file with `> scanner.log 2>&1` at the end
instead. Keeping the computer awake has no counterpart in the code; use the
power options or a `powercfg` scheme.

**Qt is loaded only for the window.** Every call used to bring the whole Qt
layer along: `from ..ui import colormaps` in the recorder loads the package
`meteorscan.ui`, and its `__init__` loaded the main window including pyqtgraph
and PyQt6. A headless run on a Raspberry Pi without PyQt6 would have failed
with an ImportError - although it does not need Qt. Since the change to
`__getattr__`, measured:

| Call | Qt modules loaded |
| --- | --- |
| `import meteorscan.app` (headless, report, icon) | 0 |
| `from meteorscan.ui import MainWindow` | 172 |

The self-test checks this in an interpreter of its own, so that it does not
come back unnoticed.

## Aircraft matching via ADS-B (optional, default: off)

The heuristic aircraft filter in the detector goes by duration and Doppler span -
it is usually right, but only usually. With ADS-B it can instead be
calculated which frequency shift a known aircraft **must** produce at this
place and at this time:

    f_d = -(1/lambda) * d/dt (|P - transmitter| + |P - receiver|)

If the calculated frequency matches the observed Doppler span, the matter is
decided - no heuristics any more.

```bash
.venv/bin/python -m meteorscan --source rtl --headless \
    --adsb --station 50.1234,8.5678,150
```

It reads `aircraft.json` from dump1090, readsb or tar1090 - by URL or from a
file. The file variant is there for more than testing: a recording can be held
against the events again later. Only the standard library is used, no
additional package.

Four things that matter here:

- **Your own location is mandatory.** Without it, half the geometry is
  undefined; the start aborts with a clear message.
- **The radio horizon reaches further than the geometric one.** Because of
  refraction, one usually calculates with 4/3 of the Earth's radius, which
  pushes the horizon out by about 15 percent - for an airliner at a height of
  10 km about -0.5 degrees of elevation. Without this allowance, aircraft just
  behind the horizon are discarded and their echoes end up in the meteor
  statistics. In a test this makes the difference between "invisible" and -137
  Hz.
- **Old positions are not extrapolated.** An aircraft covers 15 km in one
  minute; extrapolated for longer, the calculated frequency is worthless and
  produces false matches.
- **The whole course is compared**, not just the frequency at the moment of the
  peak: the aircraft moves on during the event, and this movement must match
  the observed span.

This is checked against analytically known cases: a vertical climb at 100 m/s
above a location with transmitter and receiver in the same place gives exactly
-2v/lambda = -95.4 Hz, a horizontal pass exactly overhead gives exactly zero,
and a flight along the line between transmitter and receiver gives zero
regardless of the speed - the known peculiarity of bistatic arrangements.

The matching has not yet been tried out with the real receiver; a running
dump1090 is still missing for this.

## Calibrating the oscillator

At 143 MHz, 1 ppm is about 143 Hz - a quarter of the half display window. An
uncalibrated receiver therefore measures the meteor Doppler systematically
wrong, and the carrier visibly drifts through the image while warming up.

ADS-B finally provides a reference: for a known aircraft the frequency shift
can be calculated, and the difference to the measured frequency is your own
error.

    observed = calculated - error    =>    error = calculated - observed

```bash
.venv/bin/python -m meteorscan --source rtl --headless \
    --adsb --station 50.1234,8.5678,150 --calibrate
```

At the end it prints the oscillator error in Hz and ppm, the spread and the
number of aircraft echoes it is based on - and the suggestion to start with
`--lo-offset 137.4`, for example, from now on. With `--calibrate-apply` the
value is applied as soon as it is reliable; the mixer continues with continuous
phase, so there is no jump.

Why `--lo-offset` and not `--ppm`: `ppm` is applied by the dongle itself, with
its own sign convention. `lo_offset` acts purely by calculation in the DDC, and
its sign is measured - the self-test sends a tone through the chain with an
artificially detuned oscillator and checks that the correction puts it back in
the right place.

The estimate uses the **median**: a single false match, or an echo whose peak
is not on the carrier line, does not shift it. The scatter stated tells how
reliable the value is.

## Monitoring the data stream

An RTL-SDR can stop delivering in the middle of operation without anything
reporting an error: the process is alive, the USB transfers simply stand still.
In a 20 minute measurement run the stream dried up after 7.5 minutes - and the
scanner ran on for 12.5 minutes, with zero dropped blocks and without a single
warning. For an overnight run this is the worst conceivable failure: in the
morning the file is empty and nobody knows since when.

Measured with the dongle, twenty minutes each:

| | without watchdog | with watchdog | with watchdog and a good cable |
| --- | --- | --- | --- |
| Dropouts | 1 (fatal) | 10 (caught) | 0 |
| Data yield | 38 % | 91 % | 100 % |

The watchdog therefore checks the age of the last block. If none arrives for
`stall_timeout` seconds, this is reported (status bar of the GUI, console in
headless operation) and the source is restarted - with increasing waiting
times, so that a truly dead device is not addressed every second.

## Details that are not obvious

- **Tuning 2 kHz beside the wanted signal.** Otherwise the DC spike of the
  RTL-SDR lies exactly on the carrier. The DDC then shifts the signal to
  exactly 0 Hz.
- **Stateful filters.** Mixer and decimator continue seamlessly across block
  boundaries. Without this, the transients produce periodic stripes in the
  waterfall that cover up weak pings. The self-test checks exactly this.
- **Sample clock instead of system clock.** The time axis counts samples; only
  when blocks are lost is it adjusted to the system time.
- **`rtl_sdr` as a subprocess instead of `pyrtlsdr`.** With the Homebrew
  `librtlsdr`, the Python bindings fail at the import already
  (`rtlsdr_set_dithering` exists only in the rtl-sdr-blog fork).
- **Dropouts can be caused by the cable.** Ten dropouts in twenty minutes
  disappeared completely after the USB cable was replaced: 12076 instead of
  10969 blocks, zero restarts - and as a side effect the noise floor fell from
  -88.3 to -90.0 dB. So a bad cable costs not only data but also sensitivity.
  Before suspecting the software: swap the cable and the port.
- **A stalled receiver reports no error.** It simply delivers nothing any more.
  Whoever looks only at exceptions and dropped blocks never notices - both stay
  clean. Only the age of the last block gives it away.
- **A write error must not take the scanner down.** If the disk fills up, the
  archive thread catches this, reports it and gives up the archive after five
  failed attempts - the scanner keeps detecting. Before, the thread died
  silently and nobody would have noticed that nothing was being written any
  more.
- **rtl_sdr needs an orderly exit.** SIGINT and several seconds of patience,
  SIGKILL only as a last resort. A hard kill in the middle of running USB
  transfers leaves the dongle in a state in which the tuner no longer answers
  on the I2C bus: the device then keeps streaming at the full data rate, but
  the band is empty. The symptoms are `r82xx_write: i2c wr failed` and a device
  identifier that falls back from `RTLSDRBlog, Blog V4` to empty. Only
  unplugging and plugging in again helps.
- **Ending means: end the subprocess first.** The reading thread is stuck in
  the blocking `readinto`. Whoever only sets a stop flag and waits for the
  thread leaves `rtl_sdr` running - the dongle stays occupied and the next
  start gets no device.
- **Oscillator error.** At 143 MHz, 1 ppm is about 143 Hz - a quarter of the
  half display window. Without a TCXO the carrier visibly drifts through the
  image while the dongle warms up.

## Simulator

The generator produces baseband signals the way they look after the DDC:
underdense pings (short, exponential decay), overdense echoes (seconds to
minutes, with fading), head echoes (steep Doppler sweep) and aircraft
reflections (a smooth S-curve through zero Doppler). All SNR values refer to a
noise bandwidth of 1 Hz.

```bash
.venv/bin/python -m meteorscan --meteor-rate 60
```

**Simulator runs stay separate.** Without an explicit `--events`, the simulator
writes its events to `events-sim/` and, if the archive is switched on, to
`archive-sim/`, never to the real directories. It used to take the default
`events/`, and on December 12, 2026 two artificial meteors ended up in the real
database that way. They could be recognized only by `source = "sim"` in their
`meta.json`. `--daily`, `--stats` and `--serve` still read `events/`.

## Next steps

- Try out ADS-B matching and calibration against a running dump1090

## Known limits

- The classification is a heuristic based on duration and Doppler rate.
- The interference line filter is designed for realistic rates. From about 20
  meteors per minute - ten times a strong shower - it begins to discard real
  events; then raise `repeat_min`.
- After the start, the detector stays silent for 8 seconds until the noise
  floor estimate is reliable. In a re-evaluation, this also applies per archive
  file.
- The noise floor is in dBFS and cannot be converted to dBm without
  calibration. A jump after a change of gain, FFT length or antenna is no
  statement about interference - that is why the gain is recorded and a change
  marked in the chart; the other two are not.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).

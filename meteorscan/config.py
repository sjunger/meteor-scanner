"""Configuration of the scanner.

All frequencies in Hz, all times in seconds.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

# GRAVES radar (Dijon, F): continuous wave carrier
GRAVES_HZ = 143_050_000.0


@dataclass
class RadioConfig:
    #: Frequency the receiver is tuned to.  Deliberately next to the wanted
    #: signal, so that the DC spike of the RTL-SDR does not lie on the
    #: carrier.
    tune_freq: float = GRAVES_HZ - 2_000.0
    #: Frequency of the expected signal; ends up at 0 Hz after the DDC.
    signal_freq: float = GRAVES_HZ
    sample_rate: float = 2_400_000.0
    #: None = AGC of the dongle, otherwise the gain in dB. 40 dB comes from
    #: a measurement over all 29 steps of the R828D on the log-periodic
    #: antenna: below about 25 dB the noise of the receiver itself (-104
    #: dBFS) determines the sensitivity, above about 34 dB the noise floor
    #: rises 1:1 with the gain, so it comes from the antenna.  At 40.2 dB
    #: the SNR loss is still 0.12 dB, but 29 dB of headroom remain - full
    #: gain gained 0.11 dB more and cost 10 dB of it.
    gain: float | None = 40.0
    #: Frequency error of the oscillator. At 143 MHz, 1 ppm ~ 143 Hz!
    ppm: int = 0
    #: Known residual offset of the oscillator in Hz, removed in the DDC.
    #: Unlike ``ppm`` (which the dongle evaluates) this value acts purely in
    #: the calculation - sign and effect are thus unambiguous.  It can be
    #: determined from aircraft echoes with --adsb --calibrate.
    lo_offset: float = 0.0
    device_index: int = 0
    bias_tee: bool = False
    #: Settling time of the receiver.  The first samples after the start are
    #: unusable - measured, the power there was 14 dB too low.  If they end
    #: up in the noise statistics, the detector starts with a corrupted
    #: noise floor.
    settle: float = 1.0


@dataclass
class DspConfig:
    #: Target rate after decimation (complex).
    decim_rate: float = 12_000.0
    #: Length of the decimation filter = taps_per_phase * decimation factor
    #: + 1.
    taps_per_phase: int = 8
    #: FFT length. 8192 @ 12 kHz -> 1.46 Hz/bin, 0.68 s window length.
    nfft: int = 8192
    #: Advance between two waterfall rows. 1024 -> ~11.7 rows/s.
    hop: int = 1024
    #: Displayed bandwidth around signal_freq (+/- half of it).
    display_bw: float = 1_200.0

    @property
    def bin_width(self) -> float:
        return self.decim_rate / self.nfft

    @property
    def row_rate(self) -> float:
        return self.decim_rate / self.hop


@dataclass
class UiConfig:
    #: Time depth of the waterfall in seconds.
    history: float = 120.0
    colormap: str = "viridis"
    #: Level range in dB relative to the estimated noise floor.
    level_low: float = -3.0
    level_high: float = 35.0
    auto_levels: bool = True
    #: Alert sound on an event.  Off, because a scanner runs overnight and a
    #: night with a hundred and forty meteors would otherwise ring a hundred
    #: and forty times.  In the interface the bell in the toolbar toggles
    #: it; the headless run has no interface and therefore no sound either.
    alarm: bool = False

    #: Program icon of your own (PNG).  Empty means: the meteor is drawn.
    #: The image is fitted, not distorted; a square one with a transparent
    #: background fits best.
    icon: str = ""

    #: Language of web pages, daily report, charts and window: "en" or "de".
    #: Console output and --help are always English.
    language: str = "en"


@dataclass
class DetectConfig:
    """Thresholds of the detector. All SNR figures in dB above the noise
    floor.
    """
    # The following four values come from a measurement run against the
    # simulator (20 min, known reference events): 98 % hit rate above 30 dB,
    # 90 % between 20 and 30 dB, zero false alarms.  What matters is not
    # threshold_on but threshold_off - a hold threshold that is too low lets
    # tracks wander from noise peak to noise peak and never die.
    #: An event starts here.
    threshold_on: float = 13.0
    #: An ongoing event is followed down to here (hysteresis).
    threshold_off: float = 10.0
    #: Shorter events count as noise peaks.
    min_duration: float = 0.10
    #: This many rows without a hit end a track.  Short fading is then
    #: caught by the merging (see merge_window).
    gap_frames: int = 5
    #: How far a track may jump in frequency per row.
    track_tol_hz: float = 8.0
    #: Hard upper limit for that.  Without it, a track in a restless band
    #: collects arbitrary segments and never dies.
    max_jump_hz: float = 30.0
    #: Time window for the noise floor estimate.
    noise_window: float = 30.0
    #: Recalculate the noise floor every n rows.
    noise_update: int = 12
    #: Gaps of up to this many bins are closed before tracks are formed.
    #: Without that, a strong signal falls apart into several tracks at
    #: dips.
    merge_gap_bins: int = 3
    #: Quantile of the noise estimate; 0.25 copes even with heavily occupied
    #: bins.
    noise_quantile: float = 0.25
    max_tracks: int = 64
    # Merging of fragmented events.  An echo that briefly drops below the
    # hold threshold would otherwise be counted as several meteors.
    #: Completed events are held back this long, so that a successor can
    #: still join.
    merge_window: float = 2.0
    #: Largest gap between two parts of the same event.
    merge_gap_s: float = 1.0
    #: Frequency distance up to which two parts count as belonging together.
    merge_tol_hz: float = 15.0
    # Repeat offender filter.  A stationary interference line keeps
    # flickering across the threshold and would otherwise be counted as
    # dozens of single meteors - measured on the real dongle: 65 supposed
    # meteors in three minutes, all on the same frequency.  Meteors scatter
    # over hundreds of Hz, an interference line does not.
    #: Time window in which repetitions are counted. Safeguard against a
    #: noise floor that locks in.  The estimate replaces occupied bins with
    #: a substitute; if the noise floor of a bin ever gets too low,
    #: something there always counts as occupied, the substitute keeps the
    #: estimate down and the bin reports events endlessly.  Measured on real
    #: data, a bin deviates by at most 0.5 dB from the median of its
    #: neighbors - a margin of 3 dB thus never hits a healthy bin but
    #: catches the lock-in (8 to 10 dB there) at once.
    noise_guard_db: float = 3.0
    #: Width of the neighborhood window for this safeguard.
    noise_guard_bins: int = 61
    #: Broadband impulses (switching operations, ignition sparks, power
    #: supplies) raise the *whole* band for one row.  A meteor raises 1 to 3
    #: of more than 800 bins - the median over all bins is untouched by it.
    #: Exactly that separates the two, independent of the strength of the
    #: interference.  Measured over a whole night: quiet rows scatter by
    #: about 1.4 dB around their own baseline, impulse rows lie 2.5 to 4 dB
    #: above it.
    broadband_db: float = 2.0
    #: Window for the sliding baseline of the band median.
    broadband_window: float = 30.0
    repeat_window: float = 300.0
    #: Frequency distance up to which two events count as equal.  Just one
    #: bin - an interference line always stays the same to within 0.1 Hz,
    #: meteors scatter over several Hz even with similar Doppler.  With the
    #: 6 Hz chosen at first, the filter swallowed 26 percent of the real
    #: events at 10 meteors/min - that is, precisely in a shower night.
    repeat_tol_hz: float = 1.5
    #: From this many hits in the window on, the frequency counts as
    #: interference.
    repeat_min: int = 6


@dataclass
class RecordConfig:
    enabled: bool = True
    directory: str = "events"
    #: Recording starts this many seconds before the trigger.
    pre_roll: float = 3.0
    post_roll: float = 5.0
    #: Only events of at least this strength are written.
    min_snr: float = 13.0
    #: Aircraft echoes otherwise fill the disk.
    skip_kinds: tuple[str, ...] = ("aircraft", "carrier", "noise")
    #: Still write what is sorted out here as key figures to the table
    #: ``rejected`` - without image, sound and IQ, so a few hundred bytes
    #: per event.  Without that, nobody knows how much the classifier throws
    #: away and when.
    log_skipped: bool = True
    save_png: bool = True
    save_wav: bool = True
    save_iq: bool = True
    #: Pitch to which the carrier is shifted in the WAV.
    audio_tone: float = 800.0
    #: Size of the IQ ring buffer in seconds.
    iq_ring: float = 60.0


@dataclass
class AdsbConfig:
    """Aircraft matching via ADS-B (dump1090/readsb).

    Off by default.  When switched on, the scanner calculates for every
    known aircraft which frequency shift it would have to produce at this
    place, and compares it with the event.  This turns the heuristic "long
    and smooth, so probably an aircraft" into a decision.

    It does not work without your own location - ``rx_lat`` and ``rx_lon``
    must be set.
    """
    enabled: bool = False
    #: ``aircraft.json`` - URL of a running dump1090 or a file path.
    source: str = "http://localhost:8080/data/aircraft.json"
    interval: float = 1.0
    history: float = 300.0
    #: Permitted deviation between calculated and measured Doppler.
    tolerance_hz: float = 25.0
    max_range_km: float = 1200.0
    #: A position must not be older than this to be projected forward.
    max_age: float = 60.0
    #: Below this elevation the aircraft counts as invisible.  The value is
    #: negative because, through refraction in the atmosphere, radio line of
    #: sight reaches further than the geometric one: instead of the earth
    #: radius one usually calculates with 4/3 of it, which pushes the
    #: horizon out by about 15 percent.  For an airliner at 10 km this
    #: corresponds to about -0.5 degrees.  With 0.0, aircraft just beyond
    #: the geometric horizon would wrongly be discarded - and their echoes
    #: then counted as meteors.
    min_elevation_deg: float = -0.5
    #: Your own location.
    rx_lat: float | None = None
    rx_lon: float | None = None
    rx_alt: float = 0.0
    #: Estimate the oscillator error from aircraft echoes.
    calibrate: bool = False
    #: Apply the estimated error automatically as soon as it is reliable.
    calibrate_apply: bool = False
    calibrate_min_samples: int = 15
    #: GRAVES transmitter near Broye-les-Pesmes.
    tx_lat: float = 47.3480
    tx_lon: float = 5.5151
    tx_alt: float = 220.0

    @property
    def ready(self) -> bool:
        return self.rx_lat is not None and self.rx_lon is not None


@dataclass
class WatchdogConfig:
    """Monitoring of the data stream.

    An RTL-SDR can stop delivering in the middle of operation without the
    read call reporting an error: the process is alive, the USB transfers
    stand still.  Without monitoring the scanner then runs on for hours and
    records nothing - in one measurement run 12.5 of 20 minutes.  The
    watchdog raises the alarm and tries to restart the source.
    """
    enabled: bool = True
    #: No block may arrive for this long before the alarm is raised.
    stall_timeout: float = 5.0
    auto_restart: bool = True
    #: Waiting time before the first restart attempt, doubled afterwards.
    restart_delay: float = 5.0
    max_restart_delay: float = 120.0


@dataclass
class ArchiveConfig:
    """Continuous spectrogram archive.

    Takes about 840 MB per day of continuous operation and is the
    precondition for evaluating a night again later with better detector
    parameters. Hence off by default - but whoever observes seriously
    switches it on before the first good night is over.
    """
    enabled: bool = False
    directory: str = "archive"


@dataclass
class ReportConfig:
    """Settings of the daily report."""
    #: From this SNR on, an event in the report additionally gets a spatial
    #: view for download.  It is not displayed, only included - as a PNG
    #: about 125 kB, in the report as Base64 about 180 kB per event; with
    #: every meteor, the report would become uselessly large. It only makes
    #: sense above the limit at which an echo becomes recognizable as a
    #: mountain range anyway; below that it stays a bump in the carpet.
    #:
    #: The value is compared as it is printed on the card - that is, rounded
    #: to one decimal place.  Otherwise an event with 15.9712 dB, which the
    #: report shows as "16.0 dB", would get nothing at a threshold of 16.0,
    #: and nobody could explain why.
    #:
    #: 0 switches the spatial views off.  Without a spectrogram archive they
    #: are not created in the first place - the data for them is only there.
    plot3d_min_snr: float = 16.0

    #: Second trigger: minimum duration in milliseconds.  It applies *next
    #: to* the SNR, not together with it - an event gets the view as soon as
    #: *one* of the two thresholds is reached.
    #:
    #: The reason is a different one than for the SNR.  A long echo is
    #: interesting in space even if it stays weak: only beyond a second does
    #: the Doppler visibly fan out, and exactly that is what the third axis
    #: shows.  A short strong echo is a ridge, a long weak one a ridge with
    #: a course - both would be lost otherwise.
    #:
    #: Here, too, the displayed value is compared, rounded to two decimal
    #: places as printed on the card.
    #:
    #: 0 switches this trigger off; then only the SNR counts.
    plot3d_min_ms: float = 1000.0

    #: Color scheme of the report: ``dark``, ``light`` or ``auto``.
    #:
    #: ``auto`` sets up both palettes as CSS variables and lets
    #: ``prefers-color-scheme`` decide.  The charts are raster images and
    #: cannot follow - they are then in the report twice.  Measured, all
    #: charts together are 0.84 percent of its size, so next to the
    #: recordings the second set does not matter.
    #:
    #: The default stays ``dark``, so that an existing report looks the same
    #: as before when generated again.
    theme: str = "dark"

    #: Contrast color of the report: ``orange`` (default), ``blue``,
    #: ``green``, ``red``, ``magenta``, ``cyan``, ``violet`` or ``gray``.
    #: The German names are accepted as well.
    #:
    #: For each hue there are two versions, one per color scheme - the same
    #: color cannot be legible on black *and* on white.  Both are chosen so
    #: that they carry the same contrast as the original orange; none falls
    #: below 4.5:1.
    accent: str = "orange"


@dataclass
class NoiseConfig:
    """Long-term record of the noise floor.

    Takes about 180 kB per day in the same database that holds the events -
    against 840 MB of archive per day that is nothing, and it needs 0.015
    percent of the computing time (measured: 12 us per waterfall row). Hence
    on by default: the value cannot be obtained afterwards if the archive
    was off, and without it slowly rising interference stays invisible.
    """
    enabled: bool = True
    #: Length of a section in seconds.  One minute averages over about seven
    #: hundred rows; that resolves 0.02 dB, finer than any real drift.
    interval: float = 60.0
    #: A section must contain at least this many seconds, otherwise it is
    #: discarded - incomplete sections at the start and the end are shaky.
    min_rows: float = 20.0
    #: From how many dB above the noise floor a row counts as a broadband
    #: impulse.  The same value as detect.broadband_db, but separate: here
    #: they are counted, there they are rejected.
    impulse_db: float = 2.0


@dataclass
class StationConfig:
    """Who observes, and where.  Appears in the header of the daily report.

    The location is here and not only under ``adsb`` because it is needed
    even without aircraft matching.  If ``adsb.rx_lat`` is empty, the
    scanner takes the coordinates from here.
    """
    name: str = ""
    #: Name of the beacon being listened to.  Only a label - what is really
    #: received is in ``[radio] signal_freq``, and the direction follows
    #: from ``[adsb] tx_lat``/``tx_lon``.  Only together do they make sense:
    #: with ``beacon = "BRAMS"``, 49.97 MHz and the coordinates of Dourbes
    #: the scanner calculates correctly *and* labels correctly.
    #:
    #: Empty leaves the information out everywhere instead of inventing a
    #: name.
    beacon: str = "GRAVES"

    #: Maidenhead locator, e.g. "JO40IC".
    locator: str = ""
    #: Name of the place in plain text.
    qth: str = ""
    lat: float | None = None
    lon: float | None = None
    #: Altitude above sea level in meters.  ``None`` and not ``0.0``, so
    #: that "not entered" can be told from "at sea level" - the report
    #: header shows the value only if it is really there, and a location on
    #: the North Sea coast should be allowed to keep its zero. Calculations
    #: use 0.0 instead; a few dozen meters have no measurable effect on the
    #: scattering geometry at a height of 100 km anyway.
    alt: float | None = None
    #: Logo for the report header (PNG, JPEG or SVG).  It is embedded, so
    #: the report remains a single file.
    logo: str = ""
    url: str = ""


@dataclass
class WebConfig:
    """Small web interface for the home network (``--serve``).

    A process of its own next to the scanner that only reads.  It can
    therefore be started and stopped at any time without touching the
    reception.
    """
    #: Empty or "0.0.0.0" = on all addresses of the computer.  To look only
    #: from this computer, use "127.0.0.1".
    host: str = "0.0.0.0"
    #: 8143 as a nod to 143 MHz - and far away from the usual development
    #: ports, which tend to be occupied on a Mac.
    port: int = 8143
    #: Answer only senders from private networks.  Protects against a port
    #: accidentally forwarded at the router but does not replace a password:
    #: within the home network everyone sees everything.
    lan_only: bool = True
    #: Log of the launcher, relative to the project directory.
    log: str = "scanner.log"
    #: The interface writes daily reports to here and reads them from here.
    reports: str = "report"
    #: The status page shows this many events.
    recent: int = 30
    #: From this UTC time on, the report of the previous day is written;
    #: empty switches that off.  A quarter of an hour after midnight, so
    #: that the last hour in the archive is safely closed.
    daily_at: str = "00:15"
    #: Report for the current day every N minutes; 0 = off.  It is
    #: recalculated completely each time - the live view of the status page,
    #: on the other hand, costs nothing.
    report_every: float = 0.0


@dataclass
class SimConfig:
    """Parameters of the signal generator (operation without hardware)."""
    sample_rate: float = 48_000.0
    noise_floor_db: float = -60.0
    #: Meteors per minute (Poisson distributed).
    meteor_rate: float = 12.0
    #: Probability that an aircraft echo is currently running.
    aircraft_rate: float = 1.0
    #: Continuous wave reference at 0 Hz; None = off.
    carrier_snr_db: float | None = None
    seed: int | None = None


@dataclass
class Config:
    #: Signal source: "sim" (generator, without hardware) or "rtl" (dongle).
    #: Deliberately here and not under [radio]: it decides whether [radio]
    #: is needed at all.  --source takes precedence over this value.
    source: str = "sim"
    radio: RadioConfig = field(default_factory=RadioConfig)
    dsp: DspConfig = field(default_factory=DspConfig)
    detect: DetectConfig = field(default_factory=DetectConfig)
    record: RecordConfig = field(default_factory=RecordConfig)
    archive: ArchiveConfig = field(default_factory=ArchiveConfig)
    watchdog: WatchdogConfig = field(default_factory=WatchdogConfig)
    noise: NoiseConfig = field(default_factory=NoiseConfig)
    report: ReportConfig = field(default_factory=ReportConfig)
    adsb: AdsbConfig = field(default_factory=AdsbConfig)
    station: StationConfig = field(default_factory=StationConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    web: WebConfig = field(default_factory=WebConfig)
    sim: SimConfig = field(default_factory=SimConfig)

    @classmethod
    def load(cls, path: str | Path | None) -> "Config":
        cfg = cls()
        if path is None:
            return cfg
        try:
            import tomllib
        except ModuleNotFoundError:  # < 3.11
            raise SystemExit("--config needs Python 3.11+ (tomllib)")
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        _merge(cfg, data)
        # Relative paths to images are meant relative to the configuration
        # file, not to the working directory - otherwise the report header
        # depends on the folder it was generated from.
        beside = Path(path).resolve().parent
        for holder, field_name in ((cfg.station, "logo"), (cfg.ui, "icon")):
            value = getattr(holder, field_name)
            if value and not Path(value).is_absolute():
                candidate = beside / value
                if candidate.is_file():
                    setattr(holder, field_name, str(candidate))
        return cfg


def _merge(obj: Any, data: dict) -> None:
    known = {f.name: f for f in fields(obj)}
    for key, value in data.items():
        if key not in known:
            raise SystemExit(f"Unknown configuration key: {key}")
        current = getattr(obj, key)
        if is_dataclass(current) and isinstance(value, dict):
            _merge(current, value)
        else:
            setattr(obj, key, value)

"""Einstiegspunkt: Argumente auswerten, Kette aufbauen, GUI starten."""
from __future__ import annotations

import argparse
import sys

from .config import Config
from .detect.detector import Detector
from .dsp.pipeline import Pipeline
from .record.recorder import Recorder
from .sources.rtl import RtlSdrSource, probe_devices
from .report.counts import METEOR_KINDS
from .sources.simulator import SimulatorSource


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="meteorscan",
        description="Live-Wasserfall fuer Meteorscatter. Voreingestellt ist "
                    "GRAVES auf 143.050 MHz; andere Baken - etwa BRAMS auf "
                    "49.970 MHz - ueber [radio] signal_freq, [adsb] tx_lat/"
                    "tx_lon und [station] beacon.")
    p.add_argument("--source", choices=("sim", "rtl"), default=None,
                   help="Signalquelle; sticht [source] in der Konfiguration "
                        "(Vorgabe: sim = Generator ohne Hardware)")
    p.add_argument("--config", metavar="DATEI.toml", help="Konfigurationsdatei")
    p.add_argument("--freq", type=float, metavar="HZ",
                   help="Nutzsignal in Hz (Vorgabe: 143050000 = GRAVES; "
                        "BRAMS waere 49970000)")
    p.add_argument("--offset", type=float, default=2_000.0, metavar="HZ",
                   help="Abstimmablage, haelt den DC-Spike vom Traeger fern")
    p.add_argument("--rate", type=float, metavar="SPS", help="Samplerate der Quelle")
    p.add_argument("--gain", type=float, metavar="DB", help="Tunerverstaerkung")
    p.add_argument("--agc", action="store_true", help="Verstaerkung automatisch")
    p.add_argument("--ppm", type=int, help="Korrektur des Oszillatorfehlers")
    p.add_argument("--device", type=int, metavar="N", help="Index des RTL-Sticks")
    p.add_argument("--bias-tee", action="store_true", help="Bias-T einschalten")
    p.add_argument("--nfft", type=int, help="FFT-Laenge")
    p.add_argument("--hop", type=int, help="Vorschub je Wasserfallzeile")
    p.add_argument("--bw", type=float, metavar="HZ", help="angezeigte Bandbreite")
    p.add_argument("--history", type=float, metavar="S", help="Zeittiefe des Wasserfalls")
    p.add_argument("--colormap", help="Farbtabelle")
    p.add_argument("--meteor-rate", type=float, metavar="PRO_MIN",
                   help="Simulator: Meteore pro Minute")
    p.add_argument("--threshold", type=float, metavar="DB",
                   help="Ansprechschwelle des Detektors ueber Rauschen")
    p.add_argument("--min-snr", type=float, metavar="DB",
                   help="Ereignisse erst ab dieser Staerke aufzeichnen")
    p.add_argument("--events", metavar="VERZEICHNIS",
                   help="Zielverzeichnis fuer Ereignisse (Vorgabe: events/)")
    p.add_argument("--no-detect", action="store_true", help="Detektor aus")
    p.add_argument("--no-record", action="store_true",
                   help="nur erkennen, nichts auf die Platte schreiben")
    p.add_argument("--headless", action="store_true",
                   help="ohne GUI laufen lassen, Ereignisse auf die Konsole")
    p.add_argument("--adsb", nargs="?", const="", metavar="QUELLE",
                   help="Flugzeugabgleich ueber ADS-B einschalten; optional "
                        "URL oder Datei mit aircraft.json")
    p.add_argument("--calibrate", action="store_true",
                   help="Oszillatorfehler aus Flugzeugechos schaetzen "
                        "(braucht --adsb)")
    p.add_argument("--calibrate-apply", action="store_true",
                   help="geschaetzten Fehler sofort herausrechnen")
    p.add_argument("--lo-offset", type=float, metavar="HZ",
                   help="bekannten Oszillatorfehler in Hz herausrechnen")
    p.add_argument("--station", metavar="BREITE,LAENGE[,HOEHE]",
                   help="eigener Standort, noetig fuer --adsb")
    p.add_argument("--archive", metavar="VERZEICHNIS",
                   help="fortlaufendes Spektrogramm-Archiv einschalten")
    p.add_argument("--replay", nargs="+", metavar="PFAD",
                   help="Archiv erneut auswerten (Datei, Tag oder ganzes Archiv)")
    p.add_argument("--report", nargs="?", const="",
                   metavar="DB",
                   help="Colorgramm und RMOB-Export aus der Ereignisdatenbank")
    p.add_argument("--report-out", metavar="VERZEICHNIS", default="report",
                   help="Zielverzeichnis fuer --report (Vorgabe: report/)")
    p.add_argument("--report-archive", metavar="PFAD",
                   help="Archiv fuer die Beobachtungsabdeckung des Berichts")
    p.add_argument("--daily", nargs="?", const="",
                   metavar="EVENTS.DB",
                   help="Tagesbericht als HTML schreiben")
    p.add_argument("--daily-date", metavar="JJJJ-MM-TT",
                   help="Tag fuer --daily (auch: heute, gestern; "
                        "Vorgabe: letzter Tag mit Ereignissen)")
    p.add_argument("--daily-out", metavar="DATEI",
                   help="Zieldatei fuer --daily "
                        "(Vorgabe: <report-out>/tagesbericht_<Datum>.html)")
    p.add_argument("--daily-shots", type=int, default=0, metavar="N",
                   help="Hoechstzahl eingebetteter Screenshots; gedeckelt "
                        "bleiben die staerksten (Vorgabe: 0 = alle)")
    p.add_argument("--daily-3d-snr", type=float, metavar="DB",
                   help="ab diesem SNR bekommt ein Ereignis im Bericht eine "
                        "raeumliche Ansicht zum Herunterladen; 0 schaltet "
                        "diesen Ausloeser ab "
                        "(Vorgabe aus [report] plot3d_min_snr: 16)")
    p.add_argument("--daily-accent", metavar="FARBE",
                   help="Kontrastfarbe des Berichts: orange, blau, gruen, "
                        "rot, magenta, cyan, violett oder grau "
                        "(Vorgabe aus [report] accent: orange)")
    p.add_argument("--daily-theme", choices=("dark", "light", "auto"),
                   help="Farbschema des Berichts; auto folgt der Einstellung "
                        "des Lesers (Vorgabe aus [report] theme: dark)")
    p.add_argument("--daily-3d-ms", type=float, metavar="MS",
                   help="zweiter Ausloeser fuer die raeumliche Ansicht: ab "
                        "dieser Dauer, unabhaengig vom SNR; 0 schaltet ihn ab "
                        "(Vorgabe aus [report] plot3d_min_ms: 1000)")
    p.add_argument("--daily-no-noise", action="store_true",
                   help="beim Tagesbericht den Noise Floor nicht aus dem "
                        "Archiv nachtragen")
    p.add_argument("--daily-no-audio", action="store_true",
                   help="Tagesbericht ohne eingebettete Toene (halb so gross)")
    p.add_argument("--noise", nargs="?", const="",
                   metavar="DATENBANK",
                   help="Noise-Floor-Langzeitreihe auswerten")
    p.add_argument("--noise-out", metavar="DATEI", default="noise.png",
                   help="Zieldatei fuer --noise")
    p.add_argument("--noise-days", type=float, metavar="N",
                   help="nur die letzten N Tage zeigen")
    p.add_argument("--noise-scan", nargs="+", metavar="PFAD",
                   help="Noise Floor nachtraeglich aus dem Archiv nachtragen")
    p.add_argument("--stats", nargs="?", const="",
                   metavar="DB", help="Statistik aus der Ereignisdatenbank")
    p.add_argument("--make-icon", nargs="?", const="assets",
                   metavar="VERZEICHNIS",
                   help="Programmicon als PNG, ICNS und ICO schreiben "
                        "(Vorgabe: assets/)")
    p.add_argument("--make-app", nargs="?", const=".", metavar="ZIEL",
                   help="Startobjekt zum Anklicken anlegen: unter macOS ein "
                        ".app, unter Linux eine .desktop-Datei")
    p.add_argument("--make-app-log", metavar="DATEI",
                   help="Ausgabe des Startobjekts in diese Datei anhaengen "
                        "(relativ zum Projektverzeichnis)")
    p.add_argument("--make-app-awake", action="store_true",
                   help="Startobjekt haelt den Rechner wach, solange der "
                        "Scanner laeuft (macOS: caffeinate -is)")
    p.add_argument("--make-web-service", nargs="?", const="", metavar="ZIEL",
                   help="Weboberflaeche als Hintergrunddienst anlegen, der "
                        "mit der Anmeldung startet (macOS: LaunchAgent, "
                        "Linux: systemd --user); laedt ihn nicht")
    p.add_argument("--plot3d", nargs="?", const="best", metavar="WAS",
                   help="Ereignis raeumlich darstellen: Ereignis-ID aus der "
                        "Datenbank, ein UTC-Zeitpunkt, oder 'best' fuer das "
                        "staerkste Ereignis")
    p.add_argument("--plot3d-span", default="auto", metavar="S",
                   help="Laenge des Zeitfensters in Sekunden; 'auto' (Vorgabe) "
                        "schneidet auf die Ausdehnung des Ereignisses zu")
    p.add_argument("--plot3d-pad", type=float, default=None, metavar="F",
                   help="wie viel Umgebung der Zuschnitt mitnimmt, als "
                        "Vielfaches der Ereignisausdehnung je Seite "
                        "(Vorgabe: 1.0)")
    p.add_argument("--plot3d-full", action="store_true",
                   help="ganzes Band statt des zugeschnittenen "
                        "Frequenzausschnitts")
    p.add_argument("--plot3d-view", metavar="HOEHE,DREHUNG",
                   help="Blickwinkel in Grad (Vorgabe: 55,-62)")
    p.add_argument("--plot3d-dark", action="store_true",
                   help="schwarzer Grund, weisse Schrift")
    p.add_argument("--plot3d-out", metavar="DATEI", help="Zieldatei")
    p.add_argument("--serve", nargs="?", const=0, type=int, metavar="PORT",
                   help="Weboberflaeche fuers Heimnetz starten; laeuft neben "
                        "dem Scanner und liest nur (Vorgabe aus [web] port: "
                        "8143)")
    p.add_argument("--serve-host", metavar="ADRESSE",
                   help="Bindung der Weboberflaeche (Vorgabe aus [web] host)")
    p.add_argument("--heading", action="store_true",
                   help="Richtung zum Sender anzeigen und beenden")
    p.add_argument("--probe", action="store_true",
                   help="angeschlossene RTL-Sticks pruefen und beenden")
    p.add_argument("--selftest", nargs="?", const=6.0, type=float, metavar="S",
                   help="Signalkette ohne GUI pruefen und beenden")
    return p


def apply_args(cfg: Config, args: argparse.Namespace) -> None:
    if args.source is not None:
        cfg.source = args.source
    if args.freq is not None:
        cfg.radio.signal_freq = args.freq
    cfg.radio.tune_freq = cfg.radio.signal_freq - args.offset
    if args.rate is not None:
        cfg.radio.sample_rate = args.rate
    if args.gain is not None:
        cfg.radio.gain = args.gain
    if args.agc:
        cfg.radio.gain = None
    if args.ppm is not None:
        cfg.radio.ppm = args.ppm
    if args.device is not None:
        cfg.radio.device_index = args.device
    if args.bias_tee:
        cfg.radio.bias_tee = True
    if args.nfft is not None:
        cfg.dsp.nfft = args.nfft
    if args.hop is not None:
        cfg.dsp.hop = args.hop
    if args.bw is not None:
        cfg.dsp.display_bw = args.bw
    if args.history is not None:
        cfg.ui.history = args.history
    if args.colormap is not None:
        cfg.ui.colormap = args.colormap
    if args.meteor_rate is not None:
        cfg.sim.meteor_rate = args.meteor_rate
    if args.threshold is not None:
        cfg.detect.threshold_on = args.threshold
        cfg.detect.threshold_off = min(cfg.detect.threshold_off,
                                       args.threshold - 2.0)
    if args.min_snr is not None:
        cfg.record.min_snr = args.min_snr
    if args.events is not None:
        cfg.record.directory = args.events
    if args.no_record:
        cfg.record.enabled = False
    if args.archive is not None:
        cfg.archive.enabled = True
        cfg.archive.directory = args.archive
    if args.station:
        parts = [p.strip() for p in args.station.split(",")]
        if len(parts) not in (2, 3):
            raise SystemExit("--station braucht BREITE,LAENGE[,HOEHE]")
        cfg.station.lat = float(parts[0])
        cfg.station.lon = float(parts[1])
        if len(parts) == 3:
            cfg.station.alt = float(parts[2])
    if args.adsb is not None:
        cfg.adsb.enabled = True
        if args.adsb:
            cfg.adsb.source = args.adsb
    if args.calibrate or args.calibrate_apply:
        cfg.adsb.calibrate = True
        cfg.adsb.calibrate_apply = args.calibrate_apply
        if not cfg.adsb.enabled:
            raise SystemExit("--calibrate braucht --adsb: die Referenz sind "
                             "die gerechneten Frequenzen bekannter Flugzeuge")
    if args.lo_offset is not None:
        cfg.radio.lo_offset = args.lo_offset
    # Eine halbe Koordinate ist der leiseste Fehler in der ganzen
    # Konfiguration: der Berichtskopf laesst die Zeile einfach weg, und
    # gesagt wird nichts.  Man sucht dann lange an der falschen Stelle.
    lat, lon = cfg.station.lat, cfg.station.lon
    if (lat is None) != (lon is None):
        fehlt, da = ("lon", "lat") if lon is None else ("lat", "lon")
        print(f"[station] {fehlt} fehlt, nur {da} ist gesetzt - eine halbe "
              "Koordinate ist kein Standort und wird verworfen. Der "
              "Berichtskopf zeigt dann keine Koordinaten, und der "
              "Flugzeugabgleich erbt sie nicht.")

    # Der Standort steht einmal unter [station]; ADS-B erbt ihn, wenn dort
    # nichts eigenes eingetragen ist - aber nur vollstaendig.  Sonst wanderte
    # ``rx_lon = None`` weiter und faellt erst tief in der Geometrie auf.
    if cfg.adsb.rx_lat is None and lat is not None and lon is not None:
        cfg.adsb.rx_lat = lat
        cfg.adsb.rx_lon = lon
        cfg.adsb.rx_alt = cfg.station.alt or 0.0


def heading_text(cfg: Config) -> str | None:
    """Richtung zum Sender als Zeile - oder None, wenn der Standort fehlt."""
    if cfg.station.lat is None or cfg.station.lon is None:
        return None
    from .adsb.geometry import Site, heading
    h = heading(Site(cfg.station.lat, cfg.station.lon,
                     cfg.station.alt or 0.0),
                Site(cfg.adsb.tx_lat, cfg.adsb.tx_lon, cfg.adsb.tx_alt))
    return h.text(cfg.station.beacon or "Sender")


def build_pipeline(cfg: Config, source_kind: str,
                   detect: bool = True) -> Pipeline:
    if source_kind == "rtl":
        source = RtlSdrSource(cfg.radio)
        # Ein bekannter Oszillatorfehler wird hier herausgerechnet: das Signal
        # erscheint um diesen Betrag zu tief, also mischen wir entsprechend
        # weniger weit herunter.
        shift = (cfg.radio.signal_freq - cfg.radio.tune_freq
                 - cfg.radio.lo_offset)
    else:
        # Der Simulator liefert schon Basisband, der Traeger liegt auf 0 Hz.
        source = SimulatorSource(cfg.sim)
        shift = 0.0
    pipe = Pipeline(source, cfg.dsp, shift=shift, watchdog=cfg.watchdog)

    # Detektor und Rekorder brauchen die Frequenzachse und die Zeilenrate der
    # fertigen Kette, werden also erst danach angehaengt.
    if detect:
        row_rate = pipe.sample_rate / cfg.dsp.hop
        pipe.detector = Detector(pipe.freqs, row_rate, cfg.detect)
        if cfg.record.enabled:
            pipe.recorder = Recorder(
                cfg.record, pipe.sample_rate, pipe.freqs, row_rate,
                meta={"beacon": cfg.station.beacon,
                      "signal_freq": cfg.radio.signal_freq,
                      "tune_freq": cfg.radio.tune_freq,
                      "source": source_kind,
                      "decim_rate": pipe.sample_rate,
                      "nfft": cfg.dsp.nfft, "hop": cfg.dsp.hop})
    if cfg.adsb.enabled and detect:
        if not cfg.adsb.ready:
            raise SystemExit(
                "ADS-B braucht den eigenen Standort: --station BREITE,LAENGE"
                " (oder rx_lat/rx_lon in der Konfiguration)")
        from .adsb import AdsbSource, AircraftMatcher, Site
        pipe.adsb = AircraftMatcher(
            AdsbSource(cfg.adsb.source, cfg.adsb.interval, cfg.adsb.history),
            tx=Site(cfg.adsb.tx_lat, cfg.adsb.tx_lon, cfg.adsb.tx_alt),
            rx=Site(cfg.adsb.rx_lat, cfg.adsb.rx_lon, cfg.adsb.rx_alt),
            signal_freq=cfg.radio.signal_freq,
            tolerance_hz=cfg.adsb.tolerance_hz,
            max_range_km=cfg.adsb.max_range_km,
            min_elevation_deg=cfg.adsb.min_elevation_deg,
            max_age=cfg.adsb.max_age)
        if cfg.adsb.calibrate:
            from .adsb import Calibrator
            pipe.calibrator = Calibrator(
                cfg.radio.tune_freq,
                min_samples=cfg.adsb.calibrate_min_samples)
            pipe.calibrate_apply = cfg.adsb.calibrate_apply

    if cfg.noise.enabled:
        # Haengt bewusst nicht an cfg.record.enabled: der Noise Floor kostet
        # 110 kB je Tag und ist die einzige Groesse, die sich spaeter nicht
        # mehr rekonstruieren laesst, wenn kein Archiv lief.
        from pathlib import Path

        from .record.noiselog import NoiseLog
        row_rate = pipe.sample_rate / cfg.dsp.hop
        pipe.noise = NoiseLog(Path(cfg.record.directory) / "events.db",
                              pipe.freqs, row_rate, cfg.noise,
                              gain=cfg.radio.gain if source_kind == "rtl"
                              else None)

    if cfg.archive.enabled:
        from .archive.writer import ArchiveWriter
        row_rate = pipe.sample_rate / cfg.dsp.hop
        pipe.archive = ArchiveWriter(
            cfg.archive.directory, pipe.freqs, row_rate,
            meta={"signal_freq": cfg.radio.signal_freq,
                  "tune_freq": cfg.radio.tune_freq, "source": source_kind})
    return pipe


#: Wohin der Simulator schreibt, solange niemand etwas anderes sagt.
SIM_EVENTS = "events-sim"
SIM_ARCHIVE = "archive-sim"


def sim_paths(cfg: Config, args: argparse.Namespace) -> list[str]:
    """Simulator-Laeufe von den echten Daten fernhalten.

    Ohne das landeten kuenstliche Meteore in derselben events.db wie die
    echten - am 12.12.2026 zwei Stueck, mitten in den Geminiden, und der
    Tagesbericht haette sie mitgezaehlt.  Die Datenbank kennt die Quelle
    nicht, nur meta.json im Ereignisordner; hinterher sind sie also kaum
    noch zu finden.  Deshalb gilt die Trennung schon beim Schreiben.

    Nur fuer den Live-Lauf: --daily, --stats und --serve laufen ebenfalls
    mit ``source = "sim"``, sobald die Konfiguration keine Quelle nennt,
    und sollen weiterhin die echten Daten lesen.  Ein ausdrueckliches
    --events oder --archive sticht.
    """
    notes = []
    if args.events is None and cfg.record.enabled:
        cfg.record.directory = SIM_EVENTS
        notes.append(f"Simulator: Ereignisse nach {SIM_EVENTS}/, nicht in "
                     "die echte Datenbank")
    if args.archive is None and cfg.archive.enabled:
        cfg.archive.directory = SIM_ARCHIVE
        notes.append(f"Simulator: Archiv nach {SIM_ARCHIVE}/")
    return notes


def events_db(cfg: Config, given: str) -> str:
    """Die Ereignisdatenbank zu einem Schalter wie ``--daily [DATENBANK]``.

    Ohne Angabe folgt sie ``[record] directory``.  Frueher stand dort fest
    ``events/events.db`` - wer zwei Instanzen mit getrennten Verzeichnissen
    betreibt, bekam damit von beiden denselben Bericht, naemlich den einer
    dritten Datenbank, die vielleicht gar nicht gemeint war.
    """
    from pathlib import Path

    return given or str(Path(cfg.record.directory) / "events.db")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.probe:
        print(probe_devices())
        return 0
    if args.selftest is not None:
        from .selftest import run
        return run(args.selftest)
    cfg = Config.load(args.config)
    apply_args(cfg, args)

    # Diese drei standen frueher vor dem Laden der Konfiguration und
    # konnten ihr darum nicht folgen.  Ohne Konfigurationsdatei liefert
    # ``Config.load(None)`` die Vorgaben, es aendert sich also nichts -
    # ausser dass ``[record] directory`` jetzt gilt.
    if args.stats is not None:
        return run_stats(events_db(cfg, args.stats))
    if args.noise is not None:
        return run_noise(events_db(cfg, args.noise), args.noise_out,
                         args.noise_days)
    if args.report is not None:
        return run_report(events_db(cfg, args.report), args.report_out,
                          args.report_archive)

    if args.make_icon is not None:
        return run_make_icon(cfg, args.make_icon)

    if args.make_app is not None:
        return run_make_app(cfg, args)

    if args.make_web_service is not None:
        return run_make_web_service(cfg, args)

    if args.noise_scan:
        return run_noise_scan(cfg, args.noise_scan)

    if args.plot3d is not None:
        return run_plot3d(cfg, args)

    if args.heading:
        text = heading_text(cfg)
        if text is None:
            print("Kein Standort bekannt - --station BREITE,LAENGE angeben "
                  "oder [station] in der Konfiguration setzen")
            return 1
        print(text)
        return 0

    if args.daily is not None:
        return run_daily(cfg, args)

    if args.serve is not None:
        from pathlib import Path

        from .web import serve
        # Absolut, weil die Berichte in einem Kindprozess entstehen - der
        # soll dieselbe Konfiguration sehen, egal was er fuer ein
        # Arbeitsverzeichnis erbt.
        config = (str(Path(args.config).resolve())
                  if args.config and Path(args.config).is_file() else None)
        return serve(cfg, config, host=args.serve_host,
                     port=args.serve or None)

    if args.replay:
        return run_replay(cfg, args.replay)

    if cfg.source == "sim":
        for line in sim_paths(cfg, args):
            print(line, flush=True)
    pipeline = build_pipeline(cfg, cfg.source, detect=not args.no_detect)

    if args.headless:
        return run_headless(pipeline, heading_text(cfg))

    from pyqtgraph.Qt import QtWidgets
    from .ui.mainwindow import MainWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("meteorscan")
    app.setApplicationDisplayName("Meteor-Scanner")
    app.setWindowIcon(app_icon(cfg.ui.icon))
    window = MainWindow(pipeline, cfg)
    pipeline.start()
    window.show()
    # flush wie im kopflosen Lauf: leitet das Startobjekt die Ausgabe in eine
    # Datei um, bliebe diese Zeile sonst im 8-kB-Puffer stehen - das
    # Protokoll waere die ganze Nacht leer und bei einem harten Abbruch fuer
    # immer verloren.
    print(pipeline.describe(), flush=True)
    heading = heading_text(cfg)
    if heading:
        print(f"Antenne auf {heading}", flush=True)
    return app.exec()


def app_icon(source: str = ""):
    """Fenster- und Dock-Icon als ``QIcon``.

    Qt sucht sich aus den hinterlegten Groessen die passende heraus, statt
    eine einzige zu skalieren - ein hochgerechnetes 32-Pixel-Bild sieht im
    Dock sichtbar weich aus.  512 bleibt aussen vor: das Dock zeigt
    hoechstens 128 Punkte, und die grosse Fassung kostet allein 210 ms.
    """
    from pyqtgraph.Qt import QtGui

    from .ui.icon import pixels

    icon = QtGui.QIcon()
    for size in (32, 64, 128, 256):
        pixmap = QtGui.QPixmap()
        pixmap.loadFromData(pixels(size, source or None), "PNG")
        icon.addPixmap(pixmap)
    return icon


def run_make_icon(cfg: Config, target: str) -> int:
    """Das Programmicon in die drei ueblichen Formate schreiben."""
    from pathlib import Path

    from .ui.icon import write_icns, write_ico, write_png

    folder = Path(target).expanduser()
    source = cfg.ui.icon or None
    if source and not Path(source).is_file():
        print(f"{source} gibt es nicht")
        return 1

    made = [write_png(folder / "icon.png", 512, source),
            write_icns(folder / "icon.icns", source),
            write_ico(folder / "icon.ico", source)]
    print("Gezeichnet" if not source else f"Aus {source}")
    for path in made:
        print(f"  {path}  ({path.stat().st_size / 1024:.0f} kB)")
    return 0


#: Diese Schalter steuern das Bauen selbst und gehoeren nicht ins
#: Startskript.  ``--config`` wird eigens als absoluter Pfad eingetragen.
_BUILD_FLAGS = ("--make-app", "--make-icon", "--config", "--make-app-log")
#: Dieselbe Rolle, aber ohne Wert - hier darf nichts verschluckt werden.
_BUILD_SWITCHES = ("--make-app-awake",)


def _passthrough(argv: list[str]) -> list[str]:
    """Alles ausser den Bau-Schaltern - das kommt ins Startskript.

    So schreibt man den Aufruf genau so hin, wie er spaeter laufen soll,
    und setzt nur ``--make-app`` davor::

        python -m meteorscan --config config.toml --make-app . --source rtl

    Ein Wert wird nur dann mitverschluckt, wenn er nicht selbst wie ein
    Schalter aussieht - ``--make-app --source rtl`` legt das Paket also im
    Arbeitsverzeichnis an und behaelt ``--source rtl``.
    """
    out: list[str] = []
    skip = False
    for i, token in enumerate(argv):
        if skip:
            skip = False
            continue
        if token in _BUILD_SWITCHES:
            continue
        if token in _BUILD_FLAGS:
            nxt = argv[i + 1] if i + 1 < len(argv) else ""
            skip = bool(nxt) and not nxt.startswith("-")
            continue
        if any(token.startswith(flag + "=")
               for flag in _BUILD_FLAGS + _BUILD_SWITCHES):
            continue
        out.append(token)
    return out


def run_make_web_service(cfg: Config, args) -> int:
    """Hintergrunddienst fuer die Weboberflaeche schreiben und erklaeren."""
    from pathlib import Path

    from .bundle import make_web_service

    config = str(Path(args.config).resolve()) if Path(args.config).is_file() \
        else None
    out, label = make_web_service(args.make_web_service or None,
                                  config=config,
                                  url=getattr(cfg.station, "url", "") or "")
    print(f"  {out}")
    if sys.platform == "darwin":
        domain = "gui/$(id -u)"
        print("Einschalten:  launchctl bootstrap " + domain + f" {out}")
        print("Neu starten:  launchctl kickstart -k " + domain + f"/{label}")
        print("Abschalten:   launchctl bootout " + domain + f"/{label}")
    else:
        print("Einschalten:  systemctl --user daemon-reload && "
              f"systemctl --user enable --now {label}")
        print(f"Neu starten:  systemctl --user restart {label}")
        print(f"Abschalten:   systemctl --user disable --now {label}")
        print("Ohne Anmeldung starten:  loginctl enable-linger $USER")
    if config is None:
        print(f"Ohne Konfiguration: {args.config} war nicht zu finden - "
              "der Dienst laeuft dann mit den Vorgabewerten")
    return 0


def run_make_app(cfg: Config, args) -> int:
    """Startobjekt fuer den Schreibtisch anlegen."""
    from pathlib import Path

    from .bundle import make_launcher

    if cfg.ui.icon and not Path(cfg.ui.icon).is_file():
        print(f"{cfg.ui.icon} gibt es nicht")
        return 1

    # Die Konfiguration wird als absoluter Pfad hinterlegt: das Startobjekt
    # laeuft spaeter aus dem Finder, nicht aus diesem Arbeitsverzeichnis.
    config = str(Path(args.config).resolve()) if Path(args.config).is_file() \
        else None
    extra = tuple(_passthrough(sys.argv[1:]))
    bake = " ".join(t for t in (
        cfg.station.beacon,
        f"{cfg.radio.signal_freq / 1e6:.3f}".replace(".", ",") + " MHz") if t)
    out = make_launcher(args.make_app, config=config,
                        comment=f"Meteor-Scatter-Empfang: {bake}"
                                if bake else "Meteor-Scatter-Empfang",
                        url=getattr(cfg.station, "url", "") or "",
                        icon=cfg.ui.icon or None, extra=extra,
                        log=args.make_app_log, awake=args.make_app_awake)
    print(f"  {out}")
    print("Startet:  " + (" ".join(extra) if extra else "ohne weitere Schalter")
          + (f"  (Konfiguration: {config})" if config else ""))
    if args.make_app_log:
        target = Path(args.make_app_log)
        if not target.is_absolute():
            target = Path.cwd() / target
        print(f"Protokoll: {target}  (wird angehaengt, nicht ueberschrieben)")
    if args.make_app_awake:
        if sys.platform == "darwin":
            print("Wachhalter: caffeinate -is, gebunden an den Scannerprozess")
        else:
            print("Wachhalter: systemd-inhibit - ohne systemd wirkungslos")
    if not extra and cfg.source == "sim":
        print("Achtung: ohne [source] in der Konfiguration und ohne "
              "--source rtl laeuft der Simulator, nicht der Stick")
    if sys.platform == "darwin":
        print("Zum Ausprobieren:  open " + str(out))
        print("Fuer den Schreibtisch oder das Programmverzeichnis einfach "
              "dorthin verschieben.")
    if config is None:
        print(f"Ohne Konfiguration: {args.config} war nicht zu finden - "
              "das Startobjekt laeuft dann mit den Vorgabewerten")
    return 0


def run_replay(cfg: Config, targets: list[str]) -> int:
    """Archiv erneut durch den Detektor schicken.

    Damit lassen sich vergangene Naechte mit geaenderten Schwellwerten neu
    auswerten - ohne Empfaenger, ohne Echtzeit.  IQ steckt nicht im Archiv,
    also entstehen dabei PNG und Metadaten, aber kein WAV.
    """
    import collections
    from datetime import datetime, timezone

    from .archive.reader import ArchiveReader, find_archives

    paths: list = []
    for target in targets:
        paths.extend(find_archives(target))
    if not paths:
        print("Keine Archivdateien gefunden")
        return 1

    detector = None
    recorder = None
    geometry = None
    counts: collections.Counter = collections.Counter()
    total_rows = 0
    seconds = 0.0

    for path in paths:
        reader = ArchiveReader(path)
        key = (reader.bins, round(reader.row_rate, 3))
        if key != geometry:
            if recorder is not None:
                recorder.close()
            detector = Detector(reader.freqs, reader.row_rate, cfg.detect)
            recorder = None
            if cfg.record.enabled:
                recorder = Recorder(cfg.record, cfg.dsp.decim_rate,
                                    reader.freqs, reader.row_rate,
                                    meta={**reader.meta, "replay": str(path)})
                recorder.start()
            geometry = key

        found = []
        for frame in reader.frames():
            if recorder is not None:
                recorder.push_frame(frame)
            for event in detector.feed(frame):
                found.append(event)
                if recorder is not None:
                    recorder.submit(event)
            if recorder is not None:
                recorder.tick(frame.timestamp)
        found.extend(detector.flush())
        counts.update(e.kind for e in found)
        total_rows += reader.rows
        seconds += reader.duration
        print(f"{path}  {reader.rows:7d} Zeilen  {reader.duration/60:6.1f} min  "
              f"{len(found):4d} Ereignisse")
    if recorder is not None:
        recorder.close()

    hours = seconds / 3600.0
    print(f"\n{total_rows} Zeilen, {hours:.2f} h ausgewertet")
    for kind, n in counts.most_common():
        print(f"  {kind:<12} {n:5d}   {n/max(hours,1e-9):6.1f}/h")
    return 0


def run_report(db_path: str, out_dir: str,
               archive_dir: str | None = None) -> int:
    """Colorgramm und Stundenraten-Export je Monat schreiben."""
    from pathlib import Path

    from .report import (from_archive, load, monthly_filename, write_colorgram,
                         write_hourly, write_monthly)

    try:
        counts = load(db_path)
    except FileNotFoundError:
        print(f"{db_path} gibt es nicht")
        return 1
    if not counts.days:
        print("Keine Meteorereignisse in der Datenbank")
        return 0

    if archive_dir:
        table = from_archive(archive_dir)
        counts = counts.with_coverage(table)
        hours = sum(table.values())
        print(f"Abdeckung aus dem Archiv: {hours:.2f} h in {len(table)} Stunden")
    else:
        print("Ohne --report-archive gilt jeder Tag mit Ereignissen als "
              "durchgehend beobachtet")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    print(f"{counts.total} Ereignisse an {len(counts.days)} Tagen "
          f"({', '.join(counts.kinds)})")
    for year, month in counts.months():
        part = counts.month_slice(year, month)
        stem = f"{year:04d}-{month:02d}"
        png = write_colorgram(out / f"colorgramm_{stem}.png", part,
                              title=f"Colorgramm {stem} - {part.total} Meteore")
        dat = write_monthly(out / monthly_filename(year, month), part)
        csv = write_hourly(out / f"stundenraten_{stem}.csv", part)
        best = int(part.matrix.max())
        peak_hour = int(part.matrix.sum(axis=0).argmax())
        observed = int(part.observed.sum())
        partial = int(((part.coverage > 0.05) & (part.coverage < 0.9)).sum())
        print(f"  {stem}: {part.total} Meteore, Maximum {best}/h, "
              f"aktivste Stunde {peak_hour:02d} UTC, "
              f"{observed} Stunden beobachtet ({partial} davon nur teilweise)")
        for path in (png, dat, csv):
            print(f"     {path}")
    return 0


def run_plot3d(cfg: Config, args) -> int:
    """Ein einzelnes Ereignis raeumlich darstellen."""
    import sqlite3
    from datetime import datetime, timezone
    from pathlib import Path

    from .report import fit3d, floor3d, render3d, window3d
    from .report.plot3d import PAD as PAD3D
    from .report.plot3d import VIEW as VIEW3D

    db_path = Path(cfg.record.directory) / "events.db"
    archive = args.report_archive or (cfg.archive.directory
                                      if cfg.archive.enabled else "archive")
    if not Path(archive).exists():
        print(f"Kein Archiv unter {archive} - die raeumliche Ansicht braucht "
              "das Spektrogramm-Archiv, im Ereignisordner steht nur die Spur")
        return 1

    spec = args.plot3d
    row = None
    if spec == "best" or spec.isdigit():
        if not db_path.exists():
            print(f"{db_path} gibt es nicht")
            return 1
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        if spec == "best":
            kinds = ",".join("?" * len(METEOR_KINDS))
            row = db.execute(
                f"SELECT * FROM events WHERE kind IN ({kinds})"
                " ORDER BY peak_snr_db DESC LIMIT 1", METEOR_KINDS).fetchone()
        else:
            row = db.execute("SELECT * FROM events WHERE id = ?",
                             (int(spec),)).fetchone()
        db.close()
        if row is None:
            print(f"Kein Ereignis zu '{spec}' gefunden")
            return 1
        centre = row["t_start"] + row["duration"] / 2.0
    else:
        try:
            stamp = datetime.fromisoformat(spec)
        except ValueError:
            print("--plot3d braucht eine Ereignis-ID, einen UTC-Zeitpunkt "
                  "(JJJJ-MM-TTTHH:MM:SS) oder 'best'")
            return 1
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        centre = stamp.timestamp()

    view = VIEW3D
    if args.plot3d_view:
        try:
            a, b = (float(v) for v in args.plot3d_view.split(","))
            view = (a, b)
        except ValueError:
            raise SystemExit("--plot3d-view braucht HOEHE,DREHUNG")

    # Fenster bestimmen.  Zeit und Frequenz getrennt: wer die Zeitspanne von
    # Hand setzt, will deshalb noch lange nicht das ganze Band sehen - und
    # schon gar nicht ein schmales Band um 0 Hz, in dem sein Ereignis bei
    # -94 Hz gar nicht vorkommt.
    #
    # Zugeschnitten wird nur, wenn das Ereignis bekannt ist: bei einem blossen
    # Zeitpunkt gibt es keine Ausdehnung, an die sich etwas anpassen liesse.
    auto = str(args.plot3d_span).strip().lower() == "auto"
    span, f_center, bw = 20.0, 0.0, args.bw
    time_fit = band_fit = False
    if row is not None:
        want_span, f_center, width = fit3d(
            row["duration"], row["f_min"], row["f_max"],
            pad=args.plot3d_pad if args.plot3d_pad is not None else PAD3D)
        if auto:
            span, time_fit = want_span, True
        if not args.plot3d_full and args.bw is None:
            bw, band_fit = width, True
    elif args.plot3d_pad is not None:
        print("--plot3d-pad wirkt nur bei einer Ereignis-ID oder 'best' - "
              "ein blosser Zeitpunkt hat keine Ausdehnung")
    if not auto:
        try:
            span = float(args.plot3d_span)
        except ValueError:
            raise SystemExit("--plot3d-span braucht Sekunden oder 'auto'")

    try:
        times, power, freqs = window3d(archive, centre, span, bw, f_center)
    except LookupError as exc:
        print(exc)
        return 1

    stamp = datetime.fromtimestamp(centre, tz=timezone.utc)
    if row is not None:
        title = (f"{row['utc'][:19].replace('T', ' ')} UTC   {row['kind']}   "
                 f"{row['peak_snr_db']:.1f} dB SNR   "
                 f"{row['duration']*1000:.0f} ms   "
                 f"{row['doppler_slope']:+.0f} Hz/s")
        mark = (row["peak_freq"], 0.0)
        folder = Path(row["path"])
        default = (folder / "spectro3d.png" if folder.is_dir()
                   else Path(args.report_out) /
                   f"3d_{stamp.strftime('%Y-%m-%dT%H%M%S')}.png")
    else:
        title = f"{stamp.strftime('%Y-%m-%d %H:%M:%S')} UTC"
        mark = None
        default = (Path(args.report_out)
                   / f"3d_{stamp.strftime('%Y-%m-%dT%H%M%S')}.png")

    out = Path(args.plot3d_out) if args.plot3d_out else default
    out.parent.mkdir(parents=True, exist_ok=True)
    shown = times[-1] - times[0]
    # Beide Achsen einzeln benennen: "zugeschnitten" ueber einem Bild, das
    # das ganze Band zeigt, waere schlicht falsch.
    cut = {(True, True): "auf das Ereignis zugeschnitten",
           (True, False): "Zeit auf das Ereignis zugeschnitten",
           (False, True): "Band auf das Ereignis zugeschnitten",
           (False, False): "festes Fenster"}[(time_fit, band_fit)]
    if row is not None and not band_fit and bw is not None:
        cut += ", Band von Hand um das Ereignis"
    render3d(out, times, power, freqs, title=title, mark=mark, view=view,
             dark=args.plot3d_dark,
             floor=floor3d(archive, centre, bw, f_center),
             colormap=args.colormap or "inferno",
             t_zero=centre,
             subtitle=f"{shown:.1f} s x {freqs[-1] - freqs[0]:.0f} Hz aus dem "
                      f"Archiv ({cut}), {len(times)} Zeilen x {len(freqs)} "
                      f"Bins; Hoehe ist der Abstand zum Noise Floor")
    print(f"{len(times)} Zeilen x {len(freqs)} Bins ueber {shown:.1f} s "
          f"und {freqs[-1] - freqs[0]:.0f} Hz ({cut})")
    print(f"  {out}")
    return 0


def run_daily(cfg: Config, args) -> int:
    """Tagesbericht als eigenstaendige HTML-Datei."""
    from datetime import date, datetime, timedelta, timezone
    from pathlib import Path

    from .report import collect_daily, newest_day, write_daily
    from .report.theme import resolve

    # Farbschema und Akzent vorab pruefen.  Sie werden erst ganz am Ende
    # gebraucht - ein Tippfehler wuerde sonst nach Minuten Archivarbeit als
    # Ausnahme herausfallen, und die Arbeit waere umsonst gewesen.
    farbe = args.daily_theme or cfg.report.theme
    akzent = args.daily_accent or cfg.report.accent
    try:
        resolve(farbe, akzent)
    except ValueError as fehler:
        raise SystemExit(str(fehler)) from None

    datenbank = events_db(cfg, args.daily)

    day = None
    if args.daily_date:
        key = args.daily_date.strip().lower()
        if key in ("heute", "today"):
            day = datetime.now(timezone.utc).date()
        elif key in ("gestern", "yesterday"):
            day = datetime.now(timezone.utc).date() - timedelta(days=1)
        else:
            try:
                day = date.fromisoformat(args.daily_date)
            except ValueError:
                raise SystemExit("--daily-date braucht JJJJ-MM-TT, "
                                 "heute oder gestern")

    archive = args.report_archive
    if archive is None and cfg.archive.enabled:
        archive = cfg.archive.directory

    # Den Noise Floor dieses Tages aus dem Archiv nachtragen, bevor der
    # Bericht ihn einsammelt.  Ohne das zeigt ein Bericht, der nach einer
    # Nacht ohne laufende Reihe gebaut wird, den Abschnitt gar nicht - und
    # zwar kommentarlos.  Gerechnet wird nur, was fehlt: eine bereits
    # erfasste Stunde wird an ihrer Zeitspanne erkannt und uebersprungen.
    if archive and not args.daily_no_noise and cfg.noise.enabled:
        try:
            report_day = day or newest_day(datenbank)
        except (FileNotFoundError, ValueError):
            report_day = None
        if report_day is not None:
            start = datetime(report_day.year, report_day.month,
                             report_day.day, tzinfo=timezone.utc).timestamp()
            from .report.noise import scan_archive
            added, hours = scan_archive(archive, datenbank, cfg.noise,
                                        t0=start, t1=start + 86400.0)
            if added:
                print(f"Noise Floor: {added} Abschnitte aus "
                      f"{hours/3600:.1f} h Archiv nachgetragen", flush=True)

    try:
        report = collect_daily(datenbank, day, archive)
    except FileNotFoundError:
        print(f"{datenbank} gibt es nicht")
        return 1
    except ValueError as exc:
        print(exc)
        return 1

    if not report.rows:
        print(f"Keine Ereignisse am {report.day.isoformat()}")
        return 0

    if args.daily_out:
        out = Path(args.daily_out)
    else:
        out = Path(args.report_out) / f"tagesbericht_{report.day.isoformat()}.html"

    plot3d_snr = (args.daily_3d_snr if args.daily_3d_snr is not None
                  else cfg.report.plot3d_min_snr)
    plot3d_ms = (args.daily_3d_ms if args.daily_3d_ms is not None
                 else cfg.report.plot3d_min_ms)
    if (plot3d_snr > 0 or plot3d_ms > 0) and report.archive_dir is None:
        print("Ohne Archiv gibt es keine raeumlichen Ansichten im Bericht - "
              "mit --report-archive PFAD kommen sie dazu")
    write_daily(out, report, cfg.station, colormap=cfg.ui.colormap,
                max_shots=args.daily_shots, audio=not args.daily_no_audio,
                plot3d_min_snr=plot3d_snr, plot3d_min_ms=plot3d_ms,
                icon=cfg.ui.icon,
                theme=farbe, accent=akzent,
                beacon=cfg.station.beacon,
                signal_freq=cfg.radio.signal_freq)

    rate = report.rate
    print(f"{report.day.isoformat()}: {len(report.meteors)} Meteore, "
          f"{len(report.rejected)} aussortiert, "
          f"{report.observed_hours:.1f} h Messzeit"
          + (f", {rate:.1f}/h" if rate else ""))
    if archive is None:
        print("Messzeit geschaetzt - mit --report-archive wird sie gemessen")
    missing = sum(1 for r in report.meteors if r.shot is None)
    if missing:
        print(f"{missing} Ereignisse ohne Bild - die Pfade in der Datenbank "
              "sind relativ zum damaligen Arbeitsverzeichnis")
    print(f"  {out}  ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


def run_stats(db_path: str) -> int:
    """Stundenraten aus der Ereignisdatenbank."""
    import sqlite3
    from pathlib import Path

    if not Path(db_path).exists():
        print(f"{db_path} gibt es nicht")
        return 1
    db = sqlite3.connect(db_path)
    rows = db.execute(
        "SELECT substr(utc, 1, 13) AS h, kind, COUNT(*) FROM events"
        " GROUP BY h, kind ORDER BY h").fetchall()
    if not rows:
        print("Keine Ereignisse in der Datenbank")
        return 0

    kinds = sorted({k for _, k, _ in rows})
    per_hour: dict[str, dict[str, int]] = {}
    for hour, kind, n in rows:
        per_hour.setdefault(hour, {})[kind] = n

    head = "Stunde (UTC)   " + "".join(f"{k:>12}" for k in kinds) + "   Summe"
    print(head)
    print("-" * len(head))
    totals = {k: 0 for k in kinds}
    for hour, counts in per_hour.items():
        line = f"{hour.replace('T', ' '):<15}"
        total = 0
        for kind in kinds:
            n = counts.get(kind, 0)
            totals[kind] += n
            total += n
            line += f"{n:>12}"
        # Meteore ohne Stoerungen und Flugzeuge als Balken
        meteors = sum(counts.get(k, 0) for k in
                      ("underdense", "overdense", "head_echo"))
        print(f"{line}{total:>8}   {'#' * min(meteors, 60)}")
    print("-" * len(head))
    summary = f"{'Summe':<15}" + "".join(f"{totals[k]:>12}" for k in kinds)
    print(f"{summary}{sum(totals.values()):>8}")
    db.close()
    return 0


def run_noise(db_path: str, out_path: str, days: float | None) -> int:
    """Noise-Floor-Langzeitreihe zeichnen und die Kennzahlen ausgeben."""
    from pathlib import Path

    from .report import noise as noisereport

    if not Path(db_path).exists():
        print(f"{db_path} gibt es nicht")
        return 1
    series = noisereport.load(db_path)
    if series.empty:
        print("Keine Noise-Floor-Daten in der Datenbank.\n"
              "Der Scanner schreibt sie im Betrieb mit; aus einem "
              "vorhandenen Archiv holt sie --noise-scan ARCHIV.")
        return 1
    if days:
        series = series.last_days(days)
        if series.empty:
            print(f"In den letzten {days:g} Tagen wurde nichts gemessen")
            return 1

    start, end = series.span
    print(f"{start:%Y-%m-%d %H:%M} bis {end:%Y-%m-%d %H:%M} UTC   "
          f"{len(series)} Abschnitte, {series.hours:.1f} h gemessen")
    quiet, quiet_at = series.quietest
    loud, loud_at = series.loudest
    print(f"  Median          {series.median_db:8.2f} dBFS")
    print(f"  ruhigste Minute {quiet:8.2f} dBFS  ({quiet_at:%d.%m. %H:%M} UTC)")
    print(f"  lauteste Minute {loud:8.2f} dBFS  ({loud_at:%d.%m. %H:%M} UTC)")
    print(f"  Spanne          {loud - quiet:8.2f} dB")
    print(f"  Impulse         {series.impulses.mean():8.2f} je Minute "
          f"im Mittel")
    hot = series.hot_bins()
    if hot:
        print("  Stoerlinien (immer im selben Bin):")
        for freq, count, level in hot:
            print(f"    {freq:+8.1f} Hz  in {count} von {len(series)} "
                  f"Abschnitten, im Mittel {level:.1f} dB ueber dem "
                  f"Noise Floor")
    else:
        print("  Stoerlinien       keine - das Maximum wandert, wie es bei "
              "reinem Rauschen soll")
    # Die Steigung ueber weniger als drei Tage sagt nichts: ein einziger
    # verregneter Nachmittag kippt sie um mehrere dB je Tag.
    if series.hours >= 72.0:
        drift = series.drift_db_per_day()
        print(f"  Drift           {drift:+8.3f} dB je Tag  "
              f"({drift * 30:+.1f} dB im Monat)")
    else:
        print("  Drift             (braucht mindestens drei Tage Messzeit)")
    for stamp, before, after in series.gain_changes():
        print(f"  Achtung: Verstaerkung {before:.1f} -> {after:.1f} dB am "
              f"{stamp:%d.%m. %H:%M} - Werte davor und danach sind nicht "
              f"vergleichbar")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    noisereport.write(out, series,
                      f"Noise Floor {start:%d.%m.%Y} bis {end:%d.%m.%Y}")
    print(f"\n  {out}  ({out.stat().st_size / 1024:.0f} kB)")
    return 0


def run_noise_scan(cfg: Config, targets: list[str]) -> int:
    """Noise Floor nachtraeglich aus dem Spektrogramm-Archiv nachtragen.

    Der Lauf ist wiederholbar: das Zeitraster ist fest, ein zweiter Durchgang
    ueberschreibt dieselben Abschnitte mit denselben Werten.
    """
    import time
    from pathlib import Path

    from .report.noise import scan_archive

    from .archive.reader import find_archives

    db_path = Path(cfg.record.directory) / "events.db"
    found = [path for target in targets for path in find_archives(target)]
    if not found:
        print("Kein Archiv unter " + ", ".join(targets))
        return 1

    print(f"Noise Floor nach {db_path}  ({len(found)} Archivdatei"
          f"{'en' if len(found) != 1 else ''})")
    t0 = time.perf_counter()
    total = 0
    for target in targets:
        written, _ = scan_archive(
            target, db_path, cfg.noise,
            progress=lambda p, rows, n, floor:
                print(f"  {p}  {rows:7d} Zeilen -> {n:4d} Abschnitte, "
                      f"zuletzt {floor:7.2f} dBFS", flush=True))
        total += written
    dt = time.perf_counter() - t0
    if not total:
        # Nicht dasselbe wie "kein Archiv": hier lag schon alles vor.  Die
        # frueher gemeinsame Meldung schickte einen auf die Suche nach einem
        # Pfadfehler, den es gar nicht gab.
        print(f"Nichts nachzutragen - die Reihe deckt diese "
              f"{len(found)} Archivdateien bereits ab ({dt:.1f} s)")
    else:
        print(f"\n{total} Abschnitte in {dt:.1f} s")
    print(f"Zeichnen mit:  python -m meteorscan --noise {db_path}")
    return 0


def run_headless(pipeline: Pipeline, heading: str | None = None) -> int:
    """Ohne GUI: laufen lassen und Ereignisse melden (fuer den Raspberry Pi)."""
    import time
    from datetime import datetime, timezone

    # Ohne flush landet die Ausgabe im 8-kB-Puffer, sobald sie nicht auf ein
    # Terminal, sondern in eine Datei oder Pipe geht - bei einem Nachtlauf mit
    # "> nacht.log" bliebe die Datei stundenlang leer, und bei einem harten
    # Abbruch waere der Puffer verloren.
    print(pipeline.describe(), flush=True)
    if heading:
        print(f"Antenne auf {heading}", flush=True)
    if pipeline.recorder is not None:
        print(f"Ereignisse -> {pipeline.recorder.root}/", flush=True)
    print("Abbruch mit Strg-C", flush=True)
    pipeline.start()
    seen = 0
    floor = 0.0
    try:
        while True:
            pipeline.drain()          # Anzeigequeue leerhalten
            # Ein neuer Minutenwert wird gemeldet, sobald er sich merklich
            # bewegt hat.  In einer ruhigen Nacht steht dadurch alle paar
            # Stunden eine Zeile im Protokoll - genug, um am Morgen zu sehen,
            # ob der Empfaenger die ganze Zeit dasselbe gehoert hat.
            current = pipeline.get_stats().noise_floor_db
            if current and abs(current - floor) > 0.5:
                stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
                arrow = "" if not floor else f"  ({current - floor:+.1f} dB)"
                print(f"{stamp}  Noise Floor {current:7.2f} dBFS{arrow}",
                      flush=True)
                floor = current
            events = list(pipeline.events)[seen:]
            seen += len(events)
            for ev in events:
                stamp = datetime.fromtimestamp(ev.t_start, tz=timezone.utc)
                print(f"{stamp.strftime('%H:%M:%S.%f')[:-3]}  {ev.kind:<10} "
                      f"{ev.peak_snr_db:5.1f} dB  {ev.duration*1000:6.0f} ms  "
                      f"{ev.peak_freq:+7.1f} Hz  {ev.doppler_slope:+7.1f} Hz/s"
                      + (f"  [{ev.aircraft}]" if ev.aircraft else ""),
                      flush=True)
            time.sleep(0.25)
    except KeyboardInterrupt:
        print()
    finally:
        pipeline.stop()
        st = pipeline.get_stats()
        print(f"{st.events_total} Ereignisse, {st.events_written} aufgezeichnet, "
              f"{st.blocks_in} Bloecke ({st.blocks_dropped} verworfen), "
              f"{st.frames_out} Zeilen", flush=True)
        if st.restarts:
            print(f"Quelle {st.restarts}x neu gestartet")
        if pipeline.adsb is not None:
            src = pipeline.adsb.source
            print(f"ADS-B: {st.aircraft_matched} Ereignisse zugeordnet, "
                  f"{src.updates} Abfragen, {src.errors} Fehler"
                  + (f" ({src.last_error})" if src.last_error else ""))
        if pipeline.calibrator is not None:
            print(pipeline.calibrator.describe())
            offset = pipeline.calibrator.offset_hz
            if offset is not None and not pipeline.calibrate_apply:
                print(f"  -> kuenftig mit --lo-offset {offset:.1f} starten")
        archive = pipeline.archive
        if archive is not None:
            notes = []
            if archive.clipped_high:
                notes.append(f"{archive.clipped_high} Werte oben abgeschnitten")
            if archive.dropped:
                notes.append(f"{archive.dropped} Zeilen NICHT geschrieben")
            if archive.errors:
                notes.append(f"{archive.errors} Schreibfehler ({archive.last_error})")
            if archive.disabled:
                notes.append("ARCHIV ABGESCHALTET")
            note = (", " + ", ".join(notes)) if notes else ""
            print(f"Archiv: {archive.rows} Zeilen, {archive.bytes/1e6:.1f} MB"
                  f"{note}")
        noise = pipeline.noise
        if noise is not None and noise.written and noise.last is not None:
            last = noise.last
            print(f"Noise Floor: {noise.written} Abschnitte, zuletzt "
                  f"{last.floor_db:.2f} dBFS ({last.spread_db:.2f} dB "
                  f"Spanne, {last.impulses:.1f} Impulse/min) -> "
                  f"{noise.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

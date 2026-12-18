"""Konfiguration des Scanners.

Alle Frequenzen in Hz, alle Zeiten in Sekunden.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

# GRAVES-Radar (Dijon, F): Dauerstrich-Traeger
GRAVES_HZ = 143_050_000.0


@dataclass
class RadioConfig:
    #: Frequenz, auf die der Empfaenger abgestimmt wird.  Bewusst neben dem
    #: Nutzsignal, damit der DC-Spike des RTL-SDR nicht auf dem Traeger liegt.
    tune_freq: float = GRAVES_HZ - 2_000.0
    #: Frequenz des erwarteten Signals; landet nach dem DDC auf 0 Hz.
    signal_freq: float = GRAVES_HZ
    sample_rate: float = 2_400_000.0
    #: None = AGC des Sticks, sonst Verstaerkung in dB.
    #: 40 dB stammt aus einer Messung ueber alle 29 Stufen des R828D an der
    #: LogPer: unterhalb von rund 25 dB bestimmt das Eigenrauschen des
    #: Empfaengers (-104 dBFS) die Empfindlichkeit, oberhalb von rund 34 dB
    #: steigt der Noise Floor 1:1 mit der Verstaerkung, kommt also aus der
    #: Antenne.  Bei 40.2 dB liegt der SNR-Verlust noch bei 0.12 dB, dafuer
    #: bleiben 29 dB Aussteuerungsreserve - der Vollausschlag brachte 0.11 dB
    #: mehr und kostete 10 dB davon.
    gain: float | None = 40.0
    #: Frequenzfehler des Oszillators. Bei 143 MHz sind 1 ppm ~ 143 Hz!
    ppm: int = 0
    #: Bekannter Restversatz des Oszillators in Hz, im DDC herausgerechnet.
    #: Anders als ``ppm`` (das der Stick auswertet) wirkt dieser Wert rein
    #: rechnerisch - Vorzeichen und Wirkung sind damit eindeutig.  Ermitteln
    #: laesst er sich mit --adsb --calibrate aus Flugzeugechos.
    lo_offset: float = 0.0
    device_index: int = 0
    bias_tee: bool = False
    #: Einschwingzeit des Empfaengers.  Die ersten Samples nach dem Start sind
    #: unbrauchbar - gemessen lag die Leistung dort 14 dB zu tief.  Landen sie
    #: in der Rauschstatistik, startet der Detektor mit einem verdorbenen
    #: Noise Floor.
    settle: float = 1.0


@dataclass
class DspConfig:
    #: Zielrate nach der Dezimation (komplex).
    decim_rate: float = 12_000.0
    #: Laenge des Dezimationsfilters = taps_per_phase * Dezimationsfaktor + 1.
    taps_per_phase: int = 8
    #: FFT-Laenge. 8192 @ 12 kHz -> 1.46 Hz/Bin, 0.68 s Fensterlaenge.
    nfft: int = 8192
    #: Vorschub zwischen zwei Wasserfallzeilen. 1024 -> ~11.7 Zeilen/s.
    hop: int = 1024
    #: Angezeigte Bandbreite um signal_freq herum (+/- der Haelfte).
    display_bw: float = 1_200.0

    @property
    def bin_width(self) -> float:
        return self.decim_rate / self.nfft

    @property
    def row_rate(self) -> float:
        return self.decim_rate / self.hop


@dataclass
class UiConfig:
    #: Zeittiefe des Wasserfalls in Sekunden.
    history: float = 120.0
    colormap: str = "viridis"
    #: Pegelbereich in dB relativ zum geschaetzten Noise Floor.
    level_low: float = -3.0
    level_high: float = 35.0
    auto_levels: bool = True
    #: Hinweiston bei einem Ereignis.  Aus, weil ein Scanner ueber Nacht
    #: laeuft und eine Nacht mit hundertvierzig Meteoren sonst
    #: hundertvierzigmal klingelt.  In der Oberflaeche schaltet die Glocke
    #: in der Leiste ihn um; der kopflose Lauf hat keine Oberflaeche und
    #: damit auch keinen Ton.
    alarm: bool = False

    #: Eigenes Programmicon (PNG).  Leer heisst: der Meteor wird gezeichnet.
    #: Das Bild wird eingepasst, nicht verzerrt; ein quadratisches mit
    #: durchsichtigem Grund sitzt am besten.
    icon: str = ""

    #: Language of web pages, daily report, charts and window: "en" or "de".
    #: Console output and --help are always English.
    language: str = "en"


@dataclass
class DetectConfig:
    """Schwellwerte des Detektors. Alle SNR-Angaben in dB ueber Noise Floor."""
    # Die folgenden vier Werte stammen aus einem Messlauf gegen den Simulator
    # (20 min, bekannte Sollereignisse): 98 % Trefferquote ueber 30 dB, 90 %
    # zwischen 20 und 30 dB, null Fehlalarme.  Entscheidend ist dabei nicht
    # threshold_on, sondern threshold_off - eine zu tiefe Halteschwelle laesst
    # Spuren von Rauschspitze zu Rauschspitze wandern und nie sterben.
    #: Ab hier beginnt ein Ereignis.
    threshold_on: float = 13.0
    #: Bis hierhin wird ein laufendes Ereignis weiterverfolgt (Hysterese).
    threshold_off: float = 10.0
    #: Kuerzere Ereignisse gelten als Rauschspitze.
    min_duration: float = 0.10
    #: So viele Zeilen ohne Treffer beenden eine Spur.  Kurzes Fading faengt
    #: danach das Zusammenfassen ab (siehe merge_window).
    gap_frames: int = 5
    #: Wie weit eine Spur je Zeile in der Frequenz springen darf.
    track_tol_hz: float = 8.0
    #: Harte Obergrenze dafuer.  Ohne sie sammelt eine Spur in einem unruhigen
    #: Band beliebige Segmente ein und stirbt nie.
    max_jump_hz: float = 30.0
    #: Zeitfenster fuer die Noise-Floor-Schaetzung.
    noise_window: float = 30.0
    #: Neuberechnung des Noise Floor alle n Zeilen.
    noise_update: int = 12
    #: Luecken bis zu so vielen Bins werden vor der Spurbildung geschlossen.
    #: Ohne das zerfaellt ein starkes Signal an Einbruechen in mehrere Spuren.
    merge_gap_bins: int = 3
    #: Quantil der Rauschschaetzung; 0.25 vertraegt auch stark belegte Bins.
    noise_quantile: float = 0.25
    max_tracks: int = 64
    # Zusammenfassen zerfallener Ereignisse.  Ein Echo, das kurz unter die
    # Halteschwelle sackt, wird sonst als mehrere Meteore gezaehlt.
    #: So lange werden abgeschlossene Ereignisse zurueckgehalten, damit ein
    #: Nachfolger sich noch anschliessen kann.
    merge_window: float = 2.0
    #: Groesste Luecke zwischen zwei Teilen desselben Ereignisses.
    merge_gap_s: float = 1.0
    #: Frequenzabstand, bis zu dem zwei Teile als zusammengehoerig gelten.
    merge_tol_hz: float = 15.0
    # Wiederholtaeter-Filter.  Eine ortsfeste Stoerlinie flackert staendig ueber
    # die Schwelle und wuerde sonst als Dutzende Einzelmeteore gezaehlt - am
    # echten Stick gemessen: 65 vermeintliche Meteore in drei Minuten, alle auf
    # derselben Frequenz.  Meteore streuen ueber hunderte Hz, eine Stoerlinie
    # nicht.
    #: Zeitfenster, in dem Wiederholungen gezaehlt werden.
    #: Sicherung gegen einen einrastenden Noise Floor.  Die Schaetzung
    #: ersetzt belegte Bins durch einen Ersatzwert; geraet der Noise Floor
    #: eines Bins einmal zu tief, gilt dort staendig etwas als belegt, der
    #: Ersatzwert haelt die Schaetzung unten und der Bin meldet endlos
    #: Ereignisse.  Gemessen an echten Daten weicht ein Bin hoechstens 0.5 dB
    #: vom Median seiner Nachbarn ab - 3 dB Spielraum trifft also nie einen
    #: gesunden Bin, faengt aber das Einrasten (dort 8 bis 10 dB) sofort ab.
    noise_guard_db: float = 3.0
    #: Breite des Nachbarschaftsfensters fuer diese Sicherung.
    noise_guard_bins: int = 61
    #: Breitbandimpulse (Schaltvorgaenge, Zuendfunken, Netzteile) heben das
    #: *ganze* Band fuer eine Zeile an.  Ein Meteor hebt 1 bis 3 von ueber 800
    #: Bins - der Median ueber alle Bins bleibt bei ihm unberuehrt.  Genau das
    #: trennt beides, unabhaengig von der Staerke der Stoerung.  Gemessen an
    #: einer ganzen Nacht: ruhige Zeilen streuen rund 1.4 dB um ihre eigene
    #: Grundlinie, Impulszeilen liegen 2.5 bis 4 dB darueber.
    broadband_db: float = 2.0
    #: Fenster fuer die gleitende Grundlinie des Bandmedians.
    broadband_window: float = 30.0
    repeat_window: float = 300.0
    #: Frequenzabstand, bis zu dem zwei Ereignisse als gleich gelten.  Nur
    #: ein Bin - eine Stoerlinie steht auf 0.1 Hz genau immer gleich, Meteore
    #: streuen auch bei aehnlichem Doppler ueber mehrere Hz.  Mit den zuerst
    #: gewaehlten 6 Hz verschluckte der Filter bei 10 Meteoren/min bereits
    #: 26 Prozent der echten Ereignisse - also genau in einer Schauernacht.
    repeat_tol_hz: float = 1.5
    #: Ab so vielen Treffern im Fenster gilt die Frequenz als Stoerung.
    repeat_min: int = 6


@dataclass
class RecordConfig:
    enabled: bool = True
    directory: str = "events"
    #: Aufzeichnung beginnt so viele Sekunden vor dem Trigger.
    pre_roll: float = 3.0
    post_roll: float = 5.0
    #: Nur Ereignisse ab dieser Staerke werden geschrieben.
    min_snr: float = 13.0
    #: Flugzeugechos fuellen sonst die Platte.
    skip_kinds: tuple[str, ...] = ("aircraft", "carrier", "noise")
    #: Was hier aussortiert wird, trotzdem als Kennzahlen in die Tabelle
    #: ``rejected`` schreiben - ohne Bild, Ton und IQ, also ein paar
    #: hundert Byte je Ereignis.  Ohne das weiss niemand, wie viel der
    #: Klassifikator wegwirft und wann.
    log_skipped: bool = True
    save_png: bool = True
    save_wav: bool = True
    save_iq: bool = True
    #: Tonhoehe, auf die der Traeger im WAV gelegt wird.
    audio_tone: float = 800.0
    #: Groesse des IQ-Ringpuffers in Sekunden.
    iq_ring: float = 60.0


@dataclass
class AdsbConfig:
    """Flugzeugabgleich ueber ADS-B (dump1090/readsb).

    Standardmaessig aus.  Eingeschaltet rechnet der Scanner fuer jedes
    bekannte Flugzeug aus, welche Frequenzverschiebung es an diesem Ort
    erzeugen muesste, und vergleicht sie mit dem Ereignis.  Damit wird aus der
    Heuristik "lang und glatt, also wohl ein Flugzeug" eine Entscheidung.

    Ohne den eigenen Standort geht das nicht - ``rx_lat`` und ``rx_lon``
    muessen gesetzt sein.
    """
    enabled: bool = False
    #: ``aircraft.json`` - URL eines laufenden dump1090 oder ein Dateipfad.
    source: str = "http://localhost:8080/data/aircraft.json"
    interval: float = 1.0
    history: float = 300.0
    #: Zulaessige Abweichung zwischen gerechnetem und gemessenem Doppler.
    tolerance_hz: float = 25.0
    max_range_km: float = 1200.0
    #: Aelter darf eine Position nicht sein, um fortgeschrieben zu werden.
    max_age: float = 60.0
    #: Unter diesem Hoehenwinkel gilt das Flugzeug als unsichtbar.  Der Wert
    #: ist negativ, weil die Funksicht durch Refraktion in der Atmosphaere
    #: weiter reicht als die geometrische: statt des Erdradius rechnet man
    #: ueblich mit dem 4/3-fachen, was den Horizont um rund 15 Prozent
    #: hinausschiebt.  Fuer ein Verkehrsflugzeug in 10 km Hoehe entspricht das
    #: etwa -0.5 Grad.  Mit 0.0 wuerden Flugzeuge knapp jenseits des
    #: geometrischen Horizonts faelschlich verworfen - und ihre Echos dann als
    #: Meteore gezaehlt.
    min_elevation_deg: float = -0.5
    #: Eigener Standort.
    rx_lat: float | None = None
    rx_lon: float | None = None
    rx_alt: float = 0.0
    #: Oszillatorfehler aus Flugzeugechos schaetzen.
    calibrate: bool = False
    #: Geschaetzten Fehler automatisch anwenden, sobald er belastbar ist.
    calibrate_apply: bool = False
    calibrate_min_samples: int = 15
    #: GRAVES-Sender bei Broye-les-Pesmes.
    tx_lat: float = 47.3480
    tx_lon: float = 5.5151
    tx_alt: float = 220.0

    @property
    def ready(self) -> bool:
        return self.rx_lat is not None and self.rx_lon is not None


@dataclass
class WatchdogConfig:
    """Ueberwachung des Datenstroms.

    Ein RTL-SDR kann mitten im Betrieb aufhoeren zu liefern, ohne dass der
    Lesevorgang einen Fehler meldet: der Prozess lebt, die USB-Transfers
    stehen.  Ohne Ueberwachung laeuft der Scanner dann stundenlang weiter und
    zeichnet nichts auf - in einem Messlauf 12.5 von 20 Minuten.  Der
    Watchdog schlaegt Alarm und versucht die Quelle neu zu starten.
    """
    enabled: bool = True
    #: So lange darf kein Block kommen, bevor Alarm ausgeloest wird.
    stall_timeout: float = 5.0
    auto_restart: bool = True
    #: Wartezeit vor dem ersten Neustartversuch, danach verdoppelt.
    restart_delay: float = 5.0
    max_restart_delay: float = 120.0


@dataclass
class ArchiveConfig:
    """Fortlaufendes Spektrogramm-Archiv.

    Kostet rund 840 MB je Tag Dauerbetrieb und ist die Voraussetzung dafuer,
    eine Nacht spaeter mit besseren Detektorparametern neu auszuwerten.
    Deshalb standardmaessig aus - aber wer ernsthaft beobachtet, schaltet es
    ein, bevor die erste gute Nacht vorbei ist.
    """
    enabled: bool = False
    directory: str = "archive"


@dataclass
class ReportConfig:
    """Einstellungen des Tagesberichts."""
    #: Ab diesem Stoerabstand bekommt ein Ereignis im Bericht zusaetzlich
    #: eine raeumliche Ansicht zum Herunterladen.  Sie wird nicht angezeigt,
    #: nur mitgegeben - als PNG rund 125 kB, im Bericht als Base64 rund 180 kB
    #: je Ereignis; bei jedem Meteor waere er damit unbrauchbar gross.
    #: Sinnvoll
    #: ist sie ohnehin nur oberhalb der Grenze, ab der ein Echo als Gebirge
    #: erkennbar wird; darunter bleibt es eine Beule im Teppich.
    #:
    #: Verglichen wird der Wert, wie er auf der Karte steht - also auf eine
    #: Nachkommastelle gerundet.  Sonst bekaeme ein Ereignis mit 15.9712 dB,
    #: das der Bericht als "16.0 dB" ausweist, bei einer Schwelle von 16.0
    #: nichts, und niemand koennte sich erklaeren, warum.
    #:
    #: 0 schaltet die raeumlichen Ansichten ab.  Ohne Spektrogramm-Archiv
    #: entstehen sie gar nicht erst - die Daten dafuer stehen nur dort.
    plot3d_min_snr: float = 16.0

    #: Zweiter Ausloeser: Mindestdauer in Millisekunden.  Er gilt *neben*
    #: dem SNR, nicht zusammen mit ihm - ein Ereignis bekommt die Ansicht,
    #: sobald *eine* der beiden Schwellen erreicht ist.
    #:
    #: Die Begruendung ist eine andere als beim SNR.  Ein langes Echo ist
    #: raeumlich auch dann interessant, wenn es schwach bleibt: erst ueber
    #: der Sekunde faechert sich der Doppler sichtbar auf, und genau das
    #: zeigt die dritte Achse.  Ein kurzes starkes Echo ist ein Grat, ein
    #: langes schwaches ein Grat mit Verlauf - beide gehen sonst verloren.
    #:
    #: Verglichen wird auch hier der ausgewiesene Wert, auf zwei
    #: Nachkommastellen gerundet, wie er auf der Karte steht.
    #:
    #: 0 schaltet diesen Ausloeser ab; dann zaehlt nur der SNR.
    plot3d_min_ms: float = 1000.0

    #: Farbschema des Berichts: ``dark``, ``light`` oder ``auto``.
    #:
    #: ``auto`` legt beide Paletten als CSS-Variablen an und laesst
    #: ``prefers-color-scheme`` entscheiden.  Die Diagramme sind
    #: Rasterbilder und koennen dem nicht folgen - sie stecken dann doppelt
    #: im Bericht.  Gemessen sind alle Diagramme zusammen 0,84 Prozent
    #: seiner Groesse, der Doppelsatz faellt neben den Aufnahmen also nicht
    #: ins Gewicht.
    #:
    #: Vorgabe bleibt ``dark``, damit ein vorhandener Bericht beim
    #: Neuerzeugen aussieht wie vorher.
    theme: str = "dark"

    #: Kontrastfarbe des Berichts: ``orange`` (Vorgabe), ``blau``, ``gruen``,
    #: ``rot``, ``magenta``, ``cyan``, ``violett`` oder ``grau``.  Englische
    #: Schreibweisen werden ebenfalls angenommen.
    #:
    #: Je Ton gibt es zwei Fassungen, eine fuer jedes Farbschema - dieselbe
    #: Farbe kann nicht auf Schwarz *und* auf Weiss lesbar sein.  Beide sind
    #: so gewaehlt, dass sie denselben Kontrast tragen wie das bisherige
    #: Orange; keine faellt unter 4,5:1.
    accent: str = "orange"


@dataclass
class NoiseConfig:
    """Langzeitaufzeichnung des Noise Floor.

    Kostet je Tag rund 180 kB in derselben Datenbank, in der auch die
    Ereignisse stehen - gegen 840 MB Archiv am Tag ist das nichts, und
    gerechnet wird dafuer 0.015 Prozent der Zeit (gemessen: 12 us je
    Wasserfallzeile).  Deshalb
    standardmaessig an: der Wert laesst sich nicht nachtraeglich gewinnen,
    wenn das Archiv aus war, und ohne ihn bleibt eine schleichend steigende
    Stoerlage unsichtbar.
    """
    enabled: bool = True
    #: Laenge eines Abschnitts in Sekunden.  Eine Minute mittelt ueber rund
    #: siebenhundert Zeilen; das loest 0.02 dB auf, feiner als jede reale
    #: Drift.
    interval: float = 60.0
    #: So viele Sekunden muss ein Abschnitt mindestens enthalten, sonst wird
    #: er verworfen - angebrochene Abschnitte am Start und am Ende wackeln.
    min_rows: float = 20.0
    #: Ab wie viel dB ueber dem Noise Floor eine Zeile als Breitbandimpuls
    #: zaehlt.  Derselbe Wert wie detect.broadband_db, aber getrennt: hier wird
    #: gezaehlt, dort verworfen.
    impulse_db: float = 2.0


@dataclass
class StationConfig:
    """Wer beobachtet, und wo.  Erscheint im Kopf des Tagesberichts.

    Der Standort steht hier und nicht nur unter ``adsb``, weil er auch ohne
    Flugzeugabgleich gebraucht wird.  Ist ``adsb.rx_lat`` leer, uebernimmt der
    Scanner die Koordinaten von hier.
    """
    name: str = ""
    #: Name der Bake, auf die gehoert wird.  Nur eine Beschriftung - was
    #: wirklich empfangen wird, steht in ``[radio] signal_freq``, und die
    #: Richtung folgt aus ``[adsb] tx_lat``/``tx_lon``.  Beides zusammen
    #: ergibt erst den Sinn: mit ``beacon = "BRAMS"``, 49,97 MHz und den
    #: Koordinaten von Dourbes rechnet der Scanner richtig *und*
    #: beschriftet richtig.
    #:
    #: Leer laesst die Angabe ueberall weg, statt einen Namen zu erfinden.
    beacon: str = "GRAVES"

    #: Maidenhead-Locator, z. B. "JO40IC".
    locator: str = ""
    #: Ortsname im Klartext.
    qth: str = ""
    lat: float | None = None
    lon: float | None = None
    #: Hoehe ueber NN in Metern.  ``None`` und nicht ``0.0``, damit sich
    #: "nicht eingetragen" von "auf Meereshoehe" unterscheiden laesst - der
    #: Berichtskopf zeigt die Angabe nur, wenn sie wirklich dasteht, und ein
    #: Standort an der Nordseekueste soll seine Null behalten duerfen.
    #: Gerechnet wird ersatzweise mit 0.0; auf die Streugeometrie in 100 km
    #: Hoehe wirken sich ein paar Dutzend Meter ohnehin nicht messbar aus.
    alt: float | None = None
    #: Logo fuer den Berichtskopf (PNG, JPEG oder SVG).  Wird eingebettet,
    #: der Bericht bleibt also eine einzelne Datei.
    logo: str = ""
    url: str = ""


@dataclass
class WebConfig:
    """Kleine Weboberflaeche fuers Heimnetz (``--serve``).

    Ein eigener Prozess neben dem Scanner, der nur liest.  Er laesst sich
    darum jederzeit starten und beenden, ohne den Empfang anzufassen.
    """
    #: Leer oder "0.0.0.0" = auf allen Adressen des Rechners.  Wer nur von
    #: diesem Rechner aus schauen will, nimmt "127.0.0.1".
    host: str = "0.0.0.0"
    #: 8143 in Anlehnung an 143 MHz - und weit weg von den ueblichen
    #: Entwicklungsports, die auf einem Mac gern schon belegt sind.
    port: int = 8143
    #: Nur Absender aus privaten Netzen beantworten.  Schuetzt vor einem
    #: versehentlich weitergeleiteten Port am Router, ersetzt aber kein
    #: Passwort: im Heimnetz sieht jeder alles.
    lan_only: bool = True
    #: Protokoll des Startobjekts, relativ zum Projektverzeichnis.
    log: str = "scanner.log"
    #: Hierher schreibt und hieraus liest die Oberflaeche Tagesberichte.
    reports: str = "report"
    #: So viele Ereignisse zeigt die Statusseite.
    recent: int = 30
    #: Ab dieser UTC-Uhrzeit wird der Bericht des Vortags geschrieben; leer
    #: schaltet das ab.  Eine Viertelstunde nach Mitternacht, damit die
    #: letzte Stunde im Archiv sicher geschlossen ist.
    daily_at: str = "00:15"
    #: Bericht fuer den laufenden Tag alle N Minuten; 0 = aus.  Er wird
    #: jedes Mal komplett neu gerechnet - die Liveansicht der Statusseite
    #: kostet dagegen nichts.
    report_every: float = 0.0


@dataclass
class SimConfig:
    """Parameter des Signalgenerators (Betrieb ohne Hardware)."""
    sample_rate: float = 48_000.0
    noise_floor_db: float = -60.0
    #: Meteore pro Minute (Poisson-verteilt).
    meteor_rate: float = 12.0
    #: Wahrscheinlichkeit, dass gerade ein Flugzeug-Echo laeuft.
    aircraft_rate: float = 1.0
    #: Dauerstrich-Referenz bei 0 Hz; None = aus.
    carrier_snr_db: float | None = None
    seed: int | None = None


@dataclass
class Config:
    #: Signalquelle: "sim" (Generator, ohne Hardware) oder "rtl" (Stick).
    #: Steht bewusst hier und nicht unter [radio]: sie entscheidet, ob
    #: [radio] ueberhaupt gebraucht wird.  --source sticht diesen Wert.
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
        # Relative Pfade auf Bilder sind relativ zur Konfigurationsdatei
        # gemeint, nicht zum Arbeitsverzeichnis - sonst haengt der
        # Berichtskopf davon ab, aus welchem Ordner er erzeugt wurde.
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

# Meteor-Scanner

Live-Wasserfall fuer Meteorscatter am GRAVES-Radar (143.050 MHz) mit RTL-SDR.

Stand: Signalkette, Anzeige, Detektor, automatische Ereignisaufzeichnung,
fortlaufendes Archiv mit Neuauswertung, Langzeitreihe des Noise Floor,
Stromueberwachung und Auswertung mit Colorgramm. Am RTL-SDR Blog V4 gemessen.

**Handbuch fuer Anwender (PDF):**
[English](docs/meteorscan-manual-en.pdf) |
[Deutsch](docs/meteorscan-handbuch-de.pdf). Quellen und Bauskript liegen in
`docs/manual/`.

## Installation

```bash
brew install rtl-sdr python@3.12
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Das ist der macOS-Weg. Was unter Linux und Windows anders ist, steht unter
[Unterschiede zwischen macOS, Linux und Windows](#unterschiede-zwischen-macos-linux-und-windows).

## Starten

Ohne Hardware, mit eingebautem Signalgenerator:

```bash
.venv/bin/python -m meteorscan
```

Mit echtem Stick:

```bash
.venv/bin/python -m meteorscan --source rtl
```

Damit man das nicht jedes Mal tippt, steht die Quelle auch in der
Konfiguration - `source = "rtl"` ganz oben, vor der ersten `[Gruppe]`.
`--source` sticht sie, die Vorgabe bleibt `sim`.

Weitere Aufrufe:

| Kommando | Zweck |
| --- | --- |
| `--headless` | ohne GUI, Ereignisse auf die Konsole (Raspberry Pi) |
| `--gain 33` | Tunerverstaerkung; Vorgabe 40 dB, siehe unten |
| `--agc` | Verstaerkung dem Stick ueberlassen |
| `--threshold 15` | Ansprechschwelle des Detektors in dB ueber Rauschen |
| `--no-record` | nur erkennen, nichts schreiben |
| `--events PFAD` | Zielverzeichnis der Ereignisse |
| `--adsb` | Flugzeuge ueber ADS-B abgleichen (braucht `--station`) |
| `--station 50.1,8.5,150` | eigener Standort |
| `--heading` | Richtung zum Sender anzeigen und beenden |
| `--plot3d 42` | Ereignis raeumlich darstellen (auch `best` oder ein UTC-Zeitpunkt) |
| `--plot3d-span 20` | Zeitfenster von Hand statt automatisch zugeschnitten |
| `--plot3d-full` | dabei das ganze Band zeigen |
| `--calibrate` | Oszillatorfehler aus Flugzeugechos schaetzen |
| `--lo-offset 137` | bekannten Oszillatorfehler herausrechnen |
| `--archive PFAD` | fortlaufendes Spektrogramm-Archiv einschalten |
| `--replay PFAD` | Archiv erneut auswerten, ohne Empfaenger |
| `--stats` | Stundenraten aus der Ereignisdatenbank |
| `--report` | Colorgramm und Stundenraten-Export je Monat |
| `--daily` | Tagesbericht als eigenstaendige HTML-Datei |
| `--daily-no-audio` | Tagesbericht ohne eingebettete Toene |
| `--daily-no-noise` | Tagesbericht ohne Nachtrag aus dem Archiv |
| `--daily-3d-snr 16` | ab diesem SNR eine raeumliche Ansicht zum Herunterladen |
| `--daily-3d-ms 1000` | ... oder ab dieser Dauer, unabhaengig vom SNR |
| `--daily-theme auto` | Farbschema: `dark`, `light` oder `auto` |
| `--daily-accent blau` | Kontrastfarbe des Berichts |
| `--noise` | Noise Floor ueber die Zeit auswerten und zeichnen |
| `--noise-days 30` | dabei nur die letzten N Tage zeigen |
| `--noise-scan archive` | Noise Floor nachtraeglich aus dem Archiv nachtragen |
| `--serve` | Weboberflaeche fuers Heimnetz (Port aus `[web]`, Vorgabe 8143) |
| `--probe` | angeschlossene Sticks pruefen (`rtl_test`) |
| `--selftest` | Signalkette numerisch pruefen, ohne GUI |
| `--make-app` | anklickbares Startobjekt mit Icon anlegen |
| `--make-app-log DATEI` | Ausgabe des Startobjekts mitschreiben |
| `--make-app-awake` | Startobjekt haelt den Rechner wach |
| `--make-web-service` | Weboberflaeche als Hintergrunddienst anlegen (LaunchAgent / systemd) |
| `--make-icon` | Programmicon als PNG, ICNS und ICO schreiben |
| `--nfft 16384 --hop 2048` | feinere Frequenzaufloesung, weniger Zeilen/s |
| `--bw 2000` | breiteres Band anzeigen (Head-Echoes) |
| `--config config.toml` | Einstellungen aus Datei |

## Aufbau

```
Quelle ---queue---> DSP-Thread ---queue---> GUI (25 Hz)
 rtl_sdr | Simulator   DDC -> Dezimation -> FFT
```

Zwischen den Stufen sitzen begrenzte Queues. Laeuft eine voll, werden die
aeltesten Daten verworfen und in der Statuszeile gezaehlt - der Empfaenger
wird nie ausgebremst.

| Modul | Inhalt |
| --- | --- |
| `meteorscan/config.py` | alle Parameter als Dataclasses, optional aus TOML |
| `meteorscan/sources/` | `rtl.py` (Subprozess `rtl_sdr`), `simulator.py` |
| `meteorscan/dsp/decimator.py` | phasenkontinuierlicher Mischer + Polyphasen-Dezimator |
| `meteorscan/dsp/spectrogram.py` | ueberlappende FFT, Zeitstempel je Zeile |
| `meteorscan/dsp/pipeline.py` | Verkettung, Queues, Statistik |
| `meteorscan/detect/detector.py` | Noise Floor je Bin, Hysterese, Spurverfolgung |
| `meteorscan/record/` | Ringpuffer und Ereignisaufzeichnung |
| `meteorscan/archive/` | Spektrogramm-Archiv: Format, Schreiber, Leser |
| `meteorscan/report/` | Stundenraten, Colorgramm, RMOB-Export, HTML-Tagesbericht |
| `meteorscan/adsb/` | Flugzeugabgleich: Geometrie, Datenquelle, Zuordnung |
| `meteorscan/dsp/pipeline.py` (Watchdog) | Ueberwachung des Datenstroms |
| `meteorscan/ui/` | Wasserfall, Bedienleiste, Statuszeile |
| `meteorscan/web/` | Weboberflaeche fuers Heimnetz: Status, Ereignisse, Statistik, Berichte |
| `meteorscan/selftest.py` | numerische Tests der Kette |

Vorgabe-Kette: 2.4 MS/s -> DDC -> 12 kS/s -> FFT 8192 (1.46 Hz/Bin) ->
11.7 Zeilen/s, angezeigt +/- 600 Hz um den Traeger. Rechenlast dabei rund 3 %
eines Kerns.

## Am echten Stick gemessen

RTL-SDR Blog V4 (R828D), macOS, 2.4 MS/s:

| Groesse | Ergebnis |
| --- | --- |
| Datenrate | 2.393 MS/s = 100 % der Sollrate |
| Dauerlauf 130 s | 1293 Bloecke, 1508 Zeilen, **0 verworfen** |
| Rechenlast | 8-9 % eines Kerns |
| Anlaufzeit | ~0.65 s bis zu den ersten Samples |
| Noise Floor bei 143.05 MHz | -91 dB, im +/- 600-Hz-Fenster glatt, keine Birdies |

Zwei Kontrollen belegen, dass die Kette wirklich stimmt:

- **Frequenzachse:** Der DC-Spike des Empfaengers liegt bei einer Abstimmablage
  von 2000 Hz gemessen bei -1999.5 Hz - also auf einen FFT-Bin genau dort, wo
  er hingehoert. Das prueft Mischer, Dezimation und Achsenbeschriftung in einem
  Zug.
- **Echte HF:** Auf einem starken UKW-Sender liegt der Pegel im +/- 3-kHz-Fenster
  19.4 dB hoeher als auf einer leeren VHF-Frequenz. Das Signal kommt also
  tatsaechlich durch die ganze Schmalbandkette und ist nicht bloss Rauschen.

### Warum die Vorgabe 40 dB ist

Alle 29 Verstaerkungsstufen des R828D wurden an der angeschlossenen LogPer
durchgemessen (je 7 s, bestaetigt mit je 45 s). Der Noise Floor zerfaellt in
zwei Bereiche:

| Gain | Noise Floor | Aussteuerung | SNR-Verlust |
| --- | --- | --- | --- |
| 0.9 dB | -103.9 dB | -44.0 dBFS | 23.9 dB |
| 16.6 dB | -103.2 dB | -43.3 dBFS | 8.8 dB |
| 25.4 dB | -101.3 dB | -41.5 dBFS | 2.7 dB |
| 33.8 dB | -95.9 dB | -36.3 dBFS | 0.5 dB |
| **40.2 dB** | **-88.5 dB** | **-28.8 dBFS** | **0.12 dB** |
| 49.6 dB | -78.0 dB | -18.6 dBFS | 0.01 dB |

Unterhalb von rund 25 dB steht der Noise Floor still: dort bestimmt das Eigenrauschen
des Empfaengers die Empfindlichkeit, und jedes fehlende dB Verstaerkung kostet
unmittelbar SNR. Oberhalb von rund 34 dB steigt der Noise Floor 1:1 mit der
Verstaerkung - das Rauschen kommt dann aus der Antenne, mehr Verstaerkung
bringt nichts mehr.

Ein Fit ueber alle 28 gueltigen Punkte (Residuum 0.84 dB) ergibt das
Eigenrauschen zu **-104.0 dBFS** und den Kreuzungspunkt beider Anteile bei
**24.7 dB**. Daraus die Schwellen: ab 30.6 dB bleibt der Verlust unter 1 dB,
ab 33.9 dB unter 0.5 dB, ab 38.0 dB unter 0.2 dB. **40 dB** liegt 0.12 dB vom
Optimum entfernt und behaelt 29 dB Aussteuerungsreserve; der Vollausschlag
braechte 0.11 dB mehr und kostete 10 dB davon.

Kein Uebersteuern durch die Breitbandigkeit der LogPer: kein einziges Sample
am Anschlag ueber den ganzen Bereich, und der Noise Floor steigt bis 49.6 dB
unveraendert 1:1 - bei Kompression wuerde die Kurve oben abflachen. Der
Abstand zwischen Gesamtleistung und Noise Floor bleibt konstant bei 59.7 dB, im
ganzen 2.4-MHz-Fenster steht also nur Rauschen und kein dominanter Traeger.

`--gain 0` ist unbrauchbar: librtlsdr behandelt die Null gesondert, gemessen
wurden -72.6 dB Noise Floor bei -13.1 dBFS. Wer die Regelung abgeben will, nimmt
`--agc`.

Noch offen: eine echte Meteorbeobachtung und die Kalibrierung des
Oszillatorfehlers gegen eine bekannte Referenz.

### Hinweiston bei einem Ereignis

Rechts in der Bedienleiste sitzt eine **Glocke**. Eingeschaltet erklingt bei
jedem erkannten Ereignis ein Ping. **Voreingestellt ist sie aus** - ein
Scanner laeuft ueber Nacht, und eine Nacht mit hundertvierzig Meteoren wuerde
sonst hundertvierzigmal klingeln. Dauerhaft an geht ueber `[ui] alarm = true`.

Der Ton wird **erzeugt, nicht mitgeliefert**, wie das Programmicon: Grundton
988 Hz plus Oktave bei -14 dB, 4 ms Einschwingen, 80 ms Abklingzeitkonstante,
320 ms lang. Anfang und Ende liegen exakt auf null - ein Sprung dort *ist*
das Knacken. Gemessen ist der groesste Schritt in der Kurve 0,0922 gegen
0,1830, die der schnellsten Teilschwingung rechnerisch zustuenden.

Gespielt wird ueber `QSoundEffect`, das eine Datei braucht: der Ping landet
einmal als 28 kB grosses WAV im Temporaerverzeichnis.

Zwei Dinge, die im Betrieb auffallen wuerden:

- **Der Ton kommt bis zu einer halben Sekunde spaeter** als der Zaehler in
  der Statuszeile. Ausgeloest wird er dort, wo dieser gelesen wird - im
  Halbsekundentakt. Das faengt zugleich einen Schauer ab: mehrere Ereignisse
  in derselben halben Sekunde ergeben *einen* Ton, kein Rattern.
- **Beim Einschalten schlaegt er einmal an.** Sonst wuesste man erst beim
  naechsten Meteor, ob ueberhaupt etwas herauskommt, und der kann eine Stunde
  auf sich warten lassen.

Gezaehlt wird dasselbe wie in der Statuszeile unter "Ereignisse" - also auch
Flugzeuge und Stoertraeger, nicht nur Meteore.

**Im kopflosen Lauf gibt es ihn nicht.** Das ist keine Abfrage: `--headless`
baut keine Bedienleiste, also entsteht auch kein Alarm. Der Selbsttest prueft
nach, dass nach `import meteorscan.app` weder das Ton- noch ein
Multimedia-Modul geladen ist.

Faellt das Anlegen aus - kein Audiogeraet, kein Multimedia-Backend -, bleibt
die Glocke sichtbar abgeschaltet und nennt den Grund im Tooltip, statt den
Scanner mitzureissen. Ein fehlender Lautsprecher ist kein Grund, keine
Meteore mehr zu zaehlen.

## Detektor

Drei Stufen: Noise Floor je Bin (unteres Quantil ueber ein gleitendes 30-s-Fenster,
belegte Bins werden dabei ausgeblendet), Hysterese, Spurverfolgung mit linearer
Vorhersage.  Erkannte Ereignisse werden nach Dauer, Dopplerhub und Doppler-Rate
eingeordnet: `underdense`, `overdense`, `head_echo`, `aircraft`, `carrier`.

Die Schwellwerte sind gemessen, nicht geraten.  Messlauf gegen den Simulator,
20 Minuten mit bekannten Sollereignissen:

| Konfiguration | >30 dB | 20-30 dB | 15-20 dB | Fehlalarme/h |
| --- | --- | --- | --- | --- |
| off=7  | 98 % | 95 % | 76 % | 1977 |
| off=9  | 97 % | 93 % | 64 % | 81 |
| **off=10 (Vorgabe)** | **98 %** | **90 %** | **56 %** | **0** |
| off=11 | 96 % | 87 % | 53 % | 0 |

Der entscheidende Wert ist die **Halteschwelle**, nicht die Ansprechschwelle:
liegt sie zu tief, findet eine einmal gestartete Spur in jeder Zeile
irgendeine Rauschspitze in Reichweite und stirbt nie.  Bei 7 dB liegen im
819-Bin-Band im Schnitt fuenf Bins je Zeile darueber - das reicht fuer einen
endlosen Zufallsweg.

Ein Echo, das kurz unter die Halteschwelle sackt, wuerde als mehrere Meteore
gezaehlt. Abgeschlossene Ereignisse werden deshalb zwei Sekunden
zurueckgehalten und mit Nachzueglern zusammengefasst, die zeitlich und in der
Frequenz anschliessen. Gemessen an Sollereignissen, die sich mit keinem
anderen ueberschneiden: **genau 1.00 Detektionen je Ereignis**.

### Warum das Band +/- 600 Hz breit ist

`display_bw = 1200` spannt 819 Bins um 143.050 MHz. Das ist reichlich, und
zwar mit Absicht messbar reichlich.

Die Basislinie Broye-les-Pesmes -> Duesseldorf ist 441 km lang; am
Spiegelpunkt in 100 km Hoehe steht der bistatische Winkel je nach Lage bei
107-130 Grad, also `cos(beta/2) = 0,43...0,60`. Dieser Faktor **daempft** den
Doppler - bei Vorwaertsstreuung unter so stumpfem Winkel bleibt von der
Radialgeschwindigkeit weniger als die Haelfte uebrig:

| Was sich bewegt | Doppler bei 2,096 m Wellenlaenge |
| --- | --- |
| Hoehenwind 100 m/s (Trail-Drift) | 41-57 Hz |
| Boe 150 m/s | 61-85 Hz |
| Verkehrsflugzeug 250 m/s | 102-142 Hz |
| Meteor-Kopfecho 11-72 km/s | 4,5-29 kHz |

Die ersten drei Zeilen passen mit Faktor 4-15 hinein. Die vierte passt nicht -
dafuer braeuchte es rund 60 kHz Band. Kopfechos erwischt man so oder so nur
als Chirp, der durchs Fenster wischt.

**An 273 echten Ereignissen nachgemessen:** der groesste Frequenzhub eines
einzelnen Echos liegt bei 79 Hz (das staerkste mit 22,1 dB ueber 2,3 s),
das zweitgroesste bei 70 Hz. Nach Staerke aufgeschluesselt:

| SNR | 0-100 Hz | 100-300 | 300-500 | 500-600 |
| --- | --- | --- | --- | --- |
| ab 13 dB (alle 273) | 89 | 77 | 66 | 41 |
| ab 16 dB (30) | 25 | 3 | 2 | **0** |
| ab 20 dB (16) | 14 | 2 | **0** | **0** |

Die flache Verteilung bis zur Bandkante sieht nach einer abgeschnittenen
Population aus, ist aber ein **Fehlalarmteppich**: die 41 Ereignisse jenseits
500 Hz liegen alle bei 13-16 dB, also unmittelbar ueber `threshold_on`, und
sind im Mittel 1,8 Hz breit - gut ein Bin. Zwei stehen mit
`f_min = f_max = 596,2 Hz` und `drift = 0,0` exakt auf der Bandkante,
unbeweglich. Dazu eine Haeufung um 20-21 h UTC, die die Gruppe nahe null Hz
nicht teilt: abendliche Stoerlage, kein Meteorstrom.

Das Band ist also nicht zu eng, eher ist die Schwelle zu niedrig. Enger als
+/- 300 Hz sollte es trotzdem nicht werden - dieselben Bins tragen die
Noise-Floor-Schaetzung (Zeilenmedian ueber 819 Bins) und den Poisson-Test auf
Stoerlinien, und beide werden mit weniger Bins unsicherer.

### Die Sicherung des Noise Floor

Die Schaetzung ersetzt belegte Bins durch einen Ersatzwert, damit ein
stehendes Signal nicht seinen eigenen Noise Floor anhebt. Dieses Verfahren hat
einen **stabilen falschen Zustand**: liegt der Noise Floor eines Bins erst einmal zu
tief, gilt dort staendig etwas als belegt, der niedrige Ersatzwert fuellt die
Statistik und haelt den Noise Floor unten. Der Bin rastet ein und meldet endlos
Ereignisse.

In einer echten Nacht ist genau das passiert. Ausloeser war eine einzige
Sekunde: beim Start ist der Tuner noch nicht eingeschwungen, dort lag die
Leistung 14 dB zu tief, und diese Sekunde landete in der ersten Schaetzung.
Ein Bin bei -479 Hz stand danach die ganze Nacht auf -100.6 dB statt -90.6 dB.

| dieselbe Archivstunde | Ereignisse | davon bei -479 Hz |
| --- | --- | --- |
| ohne Sicherung | 193 | 188 |
| mit Sicherung | 3 | 0 |

Ein einziger Bin von 819 erzeugte 97 % aller Ereignisse der Stunde; ueber die
ganze Nacht waren es 1886 falsche `carrier`-Meldungen von insgesamt 2067
Ereignissen.

Dagegen stehen zwei Massnahmen:

- **Untere Schranke aus der Nachbarschaft.** Der Noise Floor ist ueber die
  Frequenz glatt - an echten Daten gemessen weicht ein Bin hoechstens 0.5 dB
  vom Median seiner 61 Nachbarn ab. Kein Bin darf mehr als `noise_guard_db`
  (3 dB) darunter rutschen. Diese Schranke trifft nie einen gesunden Bin,
  bricht das Einrasten (dort 8 bis 10 dB) aber sofort auf.
- **Einschwingzeit verwerfen.** Die erste Sekunde nach dem Start des
  Empfaengers geht gar nicht erst in die Kette (`radio.settle`).

### Der Breitband-Filter

Schaltvorgaenge, Zuendfunken und Netzteile heben das *ganze* Band fuer eine
Zeile an. Der Spurverfolger merkt davon nichts: er verfolgt einen Bin und
misst dessen Umgebung, und weil eine Impulsstoerung keine breite
*zusammenhaengende* Spur bildet, notiert er brav 1.5 Hz Bandbreite. In einer
gemessenen Nacht kamen so 67 Fehlereignisse zustande, die im Wasserfallbild
sofort als waagerechter Streifen ueber alle 819 Bins zu erkennen sind.

Das Unterscheidungsmerkmal ist der **Median ueber alle Bins**. Ein Meteor hebt
1 bis 3 von 819 - der Median bleibt unberuehrt. Ein Impuls hebt jede Zelle
zugleich - der Median steigt mit. Verglichen wird gegen die eigene Grundlinie
der letzten 30 s, damit ein wandernder Noise Floor nicht faelschlich als Impuls
gilt.

Gemessen an zwoelf Stunden Archiv (819 Bins, 506000 Zeilen):

| Schwelle | markierte Zeilen | erfasste Ereignisse |
| --- | --- | --- |
| 1.5 dB | 0.44 % | 61 von 124 |
| **2.0 dB** | **0.28 %** | **53 von 124** |
| 2.5 dB | 0.15 % | 42 von 124 |
| 3.0 dB | 0.03 % | 16 von 124 |

Ruhige Zeilen streuen rund 1.4 dB um ihre eigene Grundlinie, Impulszeilen
liegen 2.5 bis 4 dB darueber; 2.0 dB liegt dazwischen. In der stoerungsfreien
Haelfte der Nacht markierte die Regel 0.00 bis 0.11 % der Zeilen, in der
gestoerten 0.61 bis 0.78 % - die Trennung ist sauber.

Die Klasse heisst `noise`, steht in `skip_kinds` und zaehlt nicht als Meteor.
Was `skip_kinds` aussortiert (und was unter `min_snr` bleibt), schreibt der
Recorder mit `log_skipped = true` (Vorgabe) trotzdem als Kennzahlen in die
Tabelle `rejected` derselben Datenbank: Zeit, Klasse, SNR, Dauer, Frequenz,
Drift, Bandbreite, Grund (`klasse` oder `snr`), ohne Bild, Ton und IQ. Das
kostet ein paar hundert Byte je Ereignis. Geschrieben wird gesammelt im
Schreib-Thread aus einem eigenen, auf 5000 Eintraege begrenzten Puffer - eine
Flut von Stoertraegern nimmt damit keinem Meteor den Platz in der
Warteschlange. Die Tabelle entsteht beim ersten Start mit diesem Stand; was
davor verworfen wurde, ist nirgends festgehalten.
Die Grundlinie ist schon nach 2 s brauchbar, nicht erst nach 30 - sonst waere
nach jedem Start und im Replay nach jeder Archivdatei eine halbe Minute
ungeschuetzt.

### Der Stoerlinien-Filter

Am echten Stick kam ein Problem dazu, das im Simulator nicht vorkommt: eine
ortsfeste Stoerlinie auf -435 Hz flackerte staendig ueber die Schwelle und
erzeugte in drei Minuten 65 vermeintliche Meteore. Dagegen laeuft ein
Wiederholtaeter-Filter: faellt im 5-Minuten-Fenster mehr als fuenf Mal etwas
auf derselben Frequenz an, gilt es als `carrier`.

Der erste Entwurf mit +/- 6 Hz Toleranz war ein Fehlgriff und haette in der
interessantesten Nacht das meiste weggeworfen - Meteordoppler haeuft sich
naemlich nahe null, streut also nicht ueber das ganze Band:

| Meteorrate | Toleranz +/- 6 Hz, ab 4 | Toleranz +/- 1.5 Hz, ab 6 |
| --- | --- | --- |
| 10/min | **26 % der echten Meteore verworfen** | 0 % |
| 20/min | **61 % verworfen** | 1.5 % |

Die schaerfere Einstellung erkennt die echte Stoerung trotzdem sicher. Am
Stick gemessen, 20 Minuten mit vier gleichzeitigen Stoerlinien im Band:

| Frequenz | vor dem Filter gemeldet | danach als `carrier` |
| --- | --- | --- |
| -328.1 Hz | 6 | 112 |
| -584.5 Hz | 6 | 96 |
| -54.2 Hz | 6 | 10 |
| -498.0 Hz | 6 | 3 |

Jede Linie wird nach genau sechs Meldungen erkannt und ab dann unterdrueckt -
von 251 Ereignissen blieben 29 uebrig. Eine Stoerlinie steht still, Meteore
nicht.

## Ereignisaufzeichnung

Der Trigger faellt erst, wenn ein Ping schon vorbei ist. Deshalb laufen
Ringpuffer fuer Spektrogramm und Basisband-IQ mit; geschrieben wird ab
`pre_roll` Sekunden **vor** dem Trigger. Ohne das fehlt genau die steile
Anfangsflanke, an der underdense und overdense zu unterscheiden sind.

Je Ereignis entsteht `events/JJJJ-MM-TT/HHMMSS_mmm/`:

| Datei | Inhalt |
| --- | --- |
| `spectro.png` | Wasserfallausschnitt plus Zeit- und Frequenzschnitt |
| `audio.wav` | Basisband auf 800 Hz gemischt - zum Anhoeren |
| `iq.npz` | dezimiertes IQ zur Nachanalyse |
| `trace.npz` | Spitzenfrequenz und SNR je Zeile |
| `meta.json` | alle Kennwerte plus Empfaengereinstellungen |

Dazu eine Zeile in `events/events.db` (SQLite) fuer die spaetere Statistik.
Geschrieben wird in einem eigenen Thread - ein PNG kostet ueber hundert
Millisekunden, im DSP-Thread erledigt reisst das Loecher in den Datenstrom
(gemessen: 124 verworfene Bloecke in 45 s, bevor das getrennt wurde).

**Der Screenshot zeigt das Ereignis dreifach.** Der Wasserfallausschnitt
allein taeuscht bei schwachen Ereignissen: 13 dB ueber dem Rauschen sind nur
wenige dB ueber dem staerksten Rauschausreisser derselben Zeile, und keine
Farbskala macht daraus einen sichtbaren Fleck. Daneben stehen daher ein
Schnitt in der Zeit (der Spitzenbin ueber den ganzen Ausschnitt) und einer in
der Frequenz (das ganze Band im Augenblick der Spitze), in dem der staerkste
Rauschausreisser als Vergleichslinie eingezeichnet ist. Liegt die Markierung
darunter, war nichts da - und das soll man sehen koennen, ohne ins Archiv zu
greifen.

## Archiv und Neuauswertung

Mit `--archive PFAD` laeuft ein fortlaufendes Spektrogramm-Archiv mit: je
Stunde eine Datei, je Zeile ein float64-Zeitstempel und ein uint8 je Bin
(0.5 dB je Stufe). Das kostet **837 MB je Tag** statt 3.4 GB in float32.

```bash
.venv/bin/python -m meteorscan --source rtl --archive archive --headless
.venv/bin/python -m meteorscan --replay archive/2026-08-21 --threshold 16
.venv/bin/python -m meteorscan --stats
```

Warum das frueh wichtig ist: Detektorparameter aendern sich, gute Naechte
nicht. Mit dem Archiv laesst sich jede vergangene Nacht ohne Empfaenger neu
durch den Detektor schicken - im Test lieferte die Neuauswertung 40 Ereignisse
gegenueber 39 im Live-Lauf, der Unterschied liegt allein in der Warmlaufphase
am Dateianfang.

Drei Entwurfsentscheidungen, die sich bewaehrt haben:

- **Fester Bezugspegel** (-160 dB, 0.5 dB je Stufe) statt einer Schaetzung aus
  den ersten Zeilen. Der erste Entwurf leitete ihn aus der ersten Zeile ab -
  ausgerechnet der unzuverlaessigsten, denn direkt nach dem Tunen liefert ein
  RTL-SDR erst einmal Unsinn. In einem Messlauf landete der Bezug dadurch
  120 dB zu tief und 0.73 Prozent der Werte liefen oben in die Begrenzung,
  wurden also zerstoert. Nebenbei sind Archive mit festem Bezug ueber
  Sitzungen hinweg direkt vergleichbar.

- **Zeitstempel je Zeile** statt Startzeit plus Zeilenrate. Kostet ein Prozent
  Platz und macht das Archiv immun gegen Luecken - sonst verschiebt ein
  einziger verworfener Block die gesamte spaetere Zeitachse.
- **Zeilenzahl aus der Dateigroesse** statt aus den Metadaten. Damit ist auch
  eine hart abgebrochene Aufzeichnung vollstaendig lesbar.

Im Archiv steckt kein IQ - eine Neuauswertung erzeugt also PNG und Metadaten,
aber kein WAV.

## Langzeitueberwachung des Noise Floor

Der Detektor arbeitet relativ: er meldet, wie weit ein Ereignis ueber dem
Rauschen liegt. Damit ist er gegen einen driftenden Noise Floor unempfindlich -
und blind dafuer. Steigt der Noise Floor ueber Wochen um 6 dB, faellt die Haelfte der
schwaechsten Meteore unter die Schwelle, ohne dass im Betrieb irgendetwas
darauf hinweist. Die Zaehlrate sinkt, und man haelt es fuer den Himmel.

Deshalb laeuft eine eigene Reihe mit: **eine Zeile je Minute** in derselben
Datenbank, in der auch die Ereignisse stehen. Sie ist standardmaessig
eingeschaltet, denn sie kostet gemessen 129 Byte je Abschnitt - 180 kB am Tag,
66 MB im Jahr - und 12 Mikrosekunden je Wasserfallzeile, also 0.015 Prozent
Rechenzeit. Anders als das Archiv laesst sie sich nie nachtraeglich gewinnen,
wenn sie einmal aus war.

```bash
# Auswertung und Diagramm (Vorgabe: events/events.db -> noise.png)
.venv/bin/python -m meteorscan --noise
.venv/bin/python -m meteorscan --noise --noise-days 30 --noise-out monat.png

# Reihe nachtraeglich aus einem vorhandenen Archiv nachtragen
.venv/bin/python -m meteorscan --noise-scan archive
```

Der Nachtrag aus dem Archiv laeuft mit rund **5800-facher Echtzeit** (eine
Stunde Material in 0.6 Sekunden) und ist beliebig wiederholbar: das Zeitraster
liegt fest, ein zweiter Durchgang trifft dieselben Abschnitte und
ueberschreibt sie mit denselben Werten.

### Was gemessen wird - und warum so

**Je Zeile der Median ueber alle Frequenzbins.** Ein Meteor belegt ein bis
drei von ueber achthundert Bins; der Median bleibt von ihm unberuehrt -
gemessen verschiebt ein 40 dB starkes Echo ueber drei Bins den Noise Floor um
0.001 dB. Ein Breitbandimpuls hebt dagegen das ganze Band und wird als solcher
gezaehlt, statt den Noise Floor zu verfaelschen.

**Je Minute ein getrimmtes Mittel, kein Median.** Das Archiv speichert in
Schritten von 0.5 dB, und der Bandmedian einer Zeile nahm in einer ruhigen
Nacht ganze zehn verschiedene Werte an. Ein Median darueber laege selbst auf
dem groben Raster und zeigte Treppen statt Drift. Das Mittel ueber
siebenhundert Zeilen loest dagegen 0.02 dB auf - das Rauschen verteilt die
Werte ueber die Stufen und wirkt wie ein Dither. Getrimmt wird es auf das
mittlere Achtzigstel, damit einzelne Impulszeilen nicht doch hineinregieren.

**Die Spanne zwischen der ruhigsten und der lautesten Zeile** steht daneben.
Sie ist das aussagekraeftigste Nebenprodukt: ein breites Band heisst unruhiges
Umfeld, ein schmales heisst, dass der Empfaenger im Wesentlichen sich selbst
hoert.

**Die Verstaerkung wird mitgeschrieben.** Aendert sie sich, ist ein Sprung im
Noise Floor ein Geraetewechsel und keine Aussage ueber die Stoerlage - der Bericht
markiert die Stelle und warnt, statt eine Drift zu melden.

### Stoerlinien: warum nicht ueber die Hoehe

Nahe liegt, die staerkste Ueberhoehung eines einzelnen Bins als
Stoerungsanzeige zu nehmen. Das taeuscht: ueber das eigene Archiv gemessen
liegt das Maximum ueber 819 Bins auch bei **reinem Rauschen rund 3 dB** ueber
dem Noise Floor, und seine Verteilung ist eine glatte Glocke genau dort. Eine feste
dB-Schwelle haette also Rauschen als Stoerlinie gemeldet.

Was eine Stoerlinie von Rauschen trennt, ist nicht die Hoehe, sondern die
Ortstreue: sie steht immer im selben Bin. Ueber viele Abschnitte gezaehlt ist
das Maximum eines rauschenden Bandes gleichverteilt, also poissonverteilt mit
`lambda = Abschnitte / Bins`. Am eigenen Archiv (1344 Abschnitte, 819 Bins,
`lambda` = 1.6) kam der haeufigste Bin auf 7 Treffer bei einer Schwelle von
9.7 - richtig erkanntes Nichts. Der Selbsttest prueft beide Richtungen: eine
eingebaute Linie wird in 480 von 480 Abschnitten gefunden, reines Rauschen
meldet nichts.

### Was der Wert nicht ist

Ein Pegel in dBm. Ohne Kalibrierung gegen eine bekannte Quelle ist die Angabe
in dBFS und nur mit sich selbst vergleichbar - also genau so lange, wie
Verstaerkung, FFT-Laenge und Antenne gleich bleiben. Fuer die Frage, um die es
hier geht ("ist es heute lauter als vorige Woche?"), reicht das vollstaendig.

### Was dabei herauskam

Der erste Lauf ueber die vorhandenen 22 Stunden Archiv zeigte etwas, das in
der Ereignisliste nicht zu sehen war:

```
2026-08-21 20:48 bis 2026-08-22 22:33 UTC   1344 Abschnitte, 22.4 h gemessen
  Median            -91.58 dBFS
  ruhigste Minute   -96.26 dBFS  (22.08. 08:47 UTC)
  lauteste Minute   -87.74 dBFS  (22.08. 19:50 UTC)
  Spanne              8.52 dB
```

Um **04:12 UTC faellt der Noise Floor innerhalb einer Minute um 3.5 dB** und bleibt
danach sieben Stunden lang dort. Gleichzeitig schrumpft die Schwankung des
Minutenwerts von 1 bis 2 dB auf 0.04 dB - das ist die statistische
Untergrenze, also ein rein thermisches Rauschen ohne jeden aeusseren Beitrag.
Ab 04:12 hoerte der Empfaenger im Wesentlichen sich selbst.

Die Ereignisliste haette das nicht verraten: in genau diesen Stunden lag die
Zaehlung am hoechsten (21 in der Stunde 06), was ohne die Reihe wie ein
schoenes Morgenmaximum aussieht. Beides ist miteinander vertraeglich - ein um
4 dB tieferer Noise Floor laesst schwaechere Echos ueber die Schwelle -, aber welche
Nacht wie zaehlt, laesst sich erst mit der Reihe daneben beurteilen.

Der Tagesgang ueber die uebrigen Stunden ist der erwartete: ruhig zwischen 21
und 03 UTC, ein Anstieg von rund 3 dB ueber den Nachmittag mit dem Maximum
gegen 16 bis 19 UTC.

### Im Tagesbericht

Der HTML-Bericht bekommt einen eigenen Abschnitt mit dem Verlauf der Nacht und
eine Kachel mit Median und Spanne.

Steht ein Archiv zur Verfuegung, **traegt der Bericht die Reihe fuer seinen Tag
vorher selbst nach**. Ohne das faehrt man mit einem Bericht heim, der den
Abschnitt kommentarlos weglaesst - naemlich immer dann, wenn in der fraglichen
Nacht keine Reihe mitlief.

Der Nachtrag betrifft nur diesen einen Tag, und gerechnet wird nur, was fehlt.
Gemessen an derselben Nacht:

| Lauf | Dauer |
| --- | --- |
| erster Bericht, Datenbank ganz ohne Reihe | 14.1 s (1239 Abschnitte aus 20.6 h) |
| zweiter Bericht, Reihe steht | 1.7 s |
| Bericht mit `--daily-no-noise` | 1.6 s |

Die Pruefung kostet also 0.1 Sekunden - danach lohnt es nicht mehr, sie
abzuschalten.

```bash
# Bericht mit Nachtrag (Vorgabe, sobald ein Archiv da ist)
.venv/bin/python -m meteorscan --daily --report-archive archive

# ... ohne Nachtrag - fuer den Fall, dass das Archiv auf einer langsamen
# Platte liegt oder man den Bericht bewusst so haben will, wie er war
.venv/bin/python -m meteorscan --daily --report-archive archive --daily-no-noise
```

Erkannt wird eine erfasste Stunde daran, welche Abschnitte sie ueberhaupt
liefern *wird*: dafuer wird nur die Zeitstempelspalte der Archivdatei gelesen,
nicht die Leistungswerte - 8 statt 18 Millisekunden je Stunde -, und darauf
dieselbe Regel angewandt wie beim Schreiben (ein Abschnitt zaehlt, wenn er
genug Zeilen hat).

Der erste Entwurf schaetzte stattdessen aus Anfang und Ende, wie viele
Abschnitte zu erwarten seien, und liess 2 Prozent Fehlbetrag durchgehen. Das
ging an echten Aussetzern vorbei: zwei Stunden mit Luecken galten nie als
erfasst und wurden bei jedem Bericht neu gerechnet - 94 Abschnitte, jedes Mal.
Mit derselben Regel auf beiden Seiten faellt das weg: der zweite Lauf ueber ein
vollstaendig erfasstes Archiv braucht 0.10 s und rechnet nichts.

## Raeumliche Ansicht einzelner Ereignisse

```bash
.venv/bin/python -m meteorscan --config config.toml --plot3d best \
    --report-archive archive
```

Zeichnet ein Ereignis als Flaeche ueber Frequenz und Zeit. Auswaehlen laesst
es sich auf drei Arten: `--plot3d 42` nimmt die Ereignis-ID aus
`events.db`, `--plot3d 2026-08-22T04:24:27` einen UTC-Zeitpunkt, und
`--plot3d best` das staerkste Meteorereignis der Datenbank.
`--plot3d-view HOEHE,DREHUNG` setzt den Blickwinkel (Vorgabe 55,-62 - steil
genug, dass die Struktur eines Echos in der Zeit-Frequenz-Ebene lesbar wird,
flach genug, dass sich die Hoehe noch bequem ablesen laesst; aus flacher Sicht
verschwindet eine Dopplerdrift hinter dem eigenen Kamm, aus sehr steiler die
Hoeheninformation), `--plot3d-dark` stellt auf
schwarzen Grund mit weisser Schrift um - das untere Ende von `inferno` ist
selbst fast schwarz, der Rauschteppich verliert sich darin und der Gipfel
steht frei. Gehoert die ID zu einem
aufgezeichneten Ereignis, landet das Bild als `spectro3d.png` in dessen
Ordner, sonst unter `--report-out`.

### Das Fenster richtet sich nach dem Ereignis

Ein festes Fenster von 20 s und 1200 Hz zeigt ein typisches Echo als Nadel.
Gemessen an den eigenen Daten dauert ein underdense-Echo 0.8 bis 1.5 s und ist
2 bis 70 Hz breit - das sind vier Prozent der Zeitachse und wenige Prozent der
Frequenzachse. Man sieht, *dass* da etwas ist, aber nicht, wie es aussieht.

Deshalb schneidet `--plot3d` auf die Ausdehnung des Ereignisses zu, sobald es
eines kennt (Ereignis-ID oder `best`). Aus `duration`, `f_min` und `f_max` der
Datenbank wird ein Fenster gebaut, das das Ereignis in der Mitte und je Seite
noch einmal dieselbe Ausdehnung als Rand enthaelt - ohne diesen Rand liesse
sich nicht sehen, dass ringsum nichts ist, und genau das ist die Aussage.

| Schalter | Wirkung |
| --- | --- |
| `--plot3d-span 20` | Zeitfenster von Hand statt `auto` |
| `--plot3d-pad 2` | mehr Rand: Vielfaches der Ereignisausdehnung je Seite (Vorgabe 1.0) |
| `--bw 400` | Bandbreite von Hand - bleibt auf das Ereignis zentriert |
| `--plot3d-full` | ganzes Band statt des zugeschnittenen Ausschnitts |

Zeit und Frequenz haengen dabei nicht aneinander: wer `--plot3d-span` setzt,
will deshalb noch lange nicht das ganze Band sehen - und schon gar nicht ein
schmales Band um 0 Hz, in dem sein Echo bei -101 Hz gar nicht vorkommt. Der
Frequenzausschnitt wandert also immer zum Ereignis.

Untergrenzen sind 4 s und 100 Hz. Darunter bleiben weniger als rund 47 Zeilen
und 68 Bins stehen, und die Flaeche wird so grobmaschig, dass die Facetten
mehr ins Auge fallen als das Ereignis. Bei Ereignis 199 (0.94 s, 70 Hz
Dopplerhub) greift stattdessen der Rand: 3.9 s x 211 Hz statt 20 s x 1198 Hz -
aus einer Nadel wird ein Kamm, an dem sich die Drift ablesen laesst.

### Der Noise Floor kommt aus einem breiteren Fenster als das Bild

Der Zuschnitt haette sich sonst selbst geschadet. Die Hoehe ist der Abstand
zum Noise Floor, und der wird je Bin als unteres Quantil ueber die Zeit
geschaetzt - dafuer braucht es Zeilen. Gemessen an einer echten Nacht streut
die Schaetzung ueber die Bins um **1.44 dB, wenn nur 53 Zeilen zur Verfuegung
stehen, aber nur um 0.50 dB bei 703**. Da der wahre Flur ueber hundert Hertz
praktisch konstant ist, ist diese Streuung reiner Schaetzfehler.

Auf der Flaeche sieht er aus wie Struktur, und er wirkt in beide Richtungen:
ein Bin mit zu tief geratenem Flur ragt zu hoch heraus, einer mit zu hohem
verschwindet. Ein zugeschnittenes Fenster haette sich also ein Rauschgebirge
gebaut, das gar keines ist.

Der Flur wird darum aus 60 s geschaetzt, unabhaengig davon, wie viel gezeigt
wird. Im Selbsttest - wo der wahre Flur bekannt ist, weil das Rauschen mit
-95 dB erzeugt wurde - sinkt der mittlere Schaetzfehler dadurch von 1.10 dB
auf 0.29 dB.

**Die Daten kommen aus dem Archiv, nicht aus dem Ereignisordner** - dort steht
nur die Spur, hier das ganze Band ueber die ganze Zeit. Ohne Archiv geht es
also nicht.

Drei Entscheidungen stecken in der Darstellung:

- **Hoehe ist der Stoerabstand, nicht der Rohpegel.** Der Rohpegel traegt die
  Schraeglage des Bandes und den absoluten Empfangspegel mit sich; beides sagt
  ueber das Ereignis nichts und macht zwei Bilder unvergleichbar.
- **Verkleinert wird ueber das Maximum, nicht den Mittelwert.** Ein Meteor
  steht in ein bis drei von ueber achthundert Bins. Wer acht davon mittelt,
  kann ihn ganz verlieren - im Selbsttest bleiben von einem 25-dB-Gipfel
  gemittelt -1.2 dB uebrig, ueber das Maximum die vollen 25 dB. Bei den
  ueblichen Fenstern greift das Verkleinern gar nicht erst; das Gitter ist mit
  900 Punkten je Achse breiter angesetzt als das Band.
- **Nach unten wird am Median gekappt.** Die Ausreisser des Rauschens nach
  unten reichen bis -25 dB, tragen keine Information und wuerden ungekappt
  einen Vorhang vor die Flaeche stellen. Nach oben wird nichts angetastet.
- **Die Grundflaeche hat den Massstab der Messung.** Eine Wasserfallzeile
  wird so lang gezeichnet wie ein Frequenzbin breit; die Form auf dem Bild ist
  damit die Form in Aufloesungszellen. Vorher stand das Kantenverhaeltnis
  fest (1.53) und traf nur zufaellig zu: bei einem schmalen Fenster lag es
  richtig (1.48 in Zellen), bei einem Echo mit Dopplerhub um Faktor 2 daneben
  (1.53 gegen 3.09) - dasselbe Ereignis sah je nach Fenster laenger oder
  breiter aus, als es ist. Sehr ungleiche Fenster werden bei 2.6 gedeckelt,
  sonst wuerde die Zeitachse beim vollen Band zum Streifen.
- **Die Hoehenachse waechst mit dem Blickwinkel.** Bei 75 Grad erschiene sie
  nur noch ein knappes Drittel so lang wie bei 34 - ohne Ausgleich stuenden
  die dB-Werte uebereinander und die Hoeheninformation waere weg. Ausgeglichen
  wird zur Haelfte (mit der Wurzel aus dem Kosinusverhaeltnis, gedeckelt bei
  Faktor 2); voll ausgeglichen waere die Flaeche bei steilem Blick ein Turm.
  Dazu kommen weniger Teilstriche auf der Hoehenachse, je steiler man schaut.
- **Unter der Flaeche bleibt ein Spalt.** Ihr Boden liegt nach dem Kappen
  genau auf dem Median - und damit auf derselben Hoehe wie die untere
  Achsenlinie. Beide streiten sich dann Pixel fuer Pixel darum, wer vorne
  liegt, und die Achse erscheint gestrichelt. Vier Prozent Luft entscheiden
  den Streit, ohne dass die Flaeche sichtbar schwebt.
- **Die Flaeche bekommt den Platz, die Skala nicht.** Eine 3D-Achse haelt von
  sich aus reichlich Abstand nach allen Seiten - gemessen trugen nur zwoelf
  Prozent der Pixel Daten, der Rest war Rand und Beschriftung. Die Achse liegt
  darum auf der ganzen Figur und wird innerhalb ihrer selbst noch einmal
  vergroessert; das bringt einundzwanzig Prozent. Dazu kommen hoechstens fuenf
  Teilstriche je Achse auf runden Werten: die Vorgabe richtet sich nach der
  Achsenlaenge in Zoll und setzte in einem zugeschnittenen Fenster ueber ein
  Dutzend, und Werte wie 17.5 dB lesen sich wie eine Genauigkeit, die keine
  ist.

Wofuer die Ansicht **nicht** taugt: fuer Grenzfaelle. Was 13 dB ueber dem
Rauschen liegt, bleibt auch raeumlich eine Beule im Teppich. Ob dort ueberhaupt
etwas ist, beantworten die Schnitte in `spectro.png`.

### Im Tagesbericht: mitgegeben, nicht gezeigt

Starke Ereignisse bekommen im Tagesbericht ein Wuerfelsymbol, das die
raeumliche Ansicht als PNG herunterlaedt. Angezeigt wird sie **nicht** - im
Bericht steht schon der Wasserfallausschnitt mit seinen Schnitten, und
zweihundert Kilobyte je Ereignis nur fuer eine zweite Ansicht desselben Echos
waeren schlecht angelegt.

**Zwei Ausloeser, verknuepft als Oder** - stark genug *oder* lang genug
reicht. Der zweite hat einen eigenen Grund: ein langes Echo lohnt den Wuerfel
auch dann, wenn es schwach bleibt. Erst ueber der Sekunde faechert sich der
Doppler sichtbar auf, und genau das zeigt die dritte Achse; ein kurzes
starkes Echo ist ein Grat, ein langes schwaches ein Grat mit Verlauf. Keines
von beiden erfuellt die Schwelle des anderen.

```toml
[report]
plot3d_min_snr = 16.0     # Stoerabstand in dB
plot3d_min_ms  = 1000.0   # Dauer in Millisekunden
```

0 schaltet den jeweiligen Ausloeser ab, 0 bei beiden die raeumlichen
Ansichten ganz. `--daily-3d-snr` und `--daily-3d-ms` stechen sie fuer einen
einzelnen Lauf. Gerechnet wird nur fuer
Ereignisse, die es auch in die Galerie geschafft haben; ohne
`--report-archive` entstehen gar keine, denn die Daten dafuer stehen allein im
Archiv - dann bleibt die Karte ohne Symbol, statt einen toten Knopf
anzubieten.

Verglichen wird der Wert **so, wie er auf der Karte steht** - der SNR auf
eine, die Dauer auf zwei Nachkommastellen gerundet. Der erste Entwurf nahm
den vollen: Ereignis 126 mit 15.9712 dB, im Bericht als "16.0 dB"
ausgewiesen, bekam bei einer Schwelle von 16.0 nichts. Eine Grenze, die man
dem Bericht nicht ansehen kann, ist keine.

An einer echten Nacht gemessen (143 Meteore, davon 12 ab 16.0 dB):

| | Bericht | Dauer |
| --- | --- | --- |
| ohne raeumliche Ansichten | 15.7 MB | 1.7 s |
| mit 12 Ansichten ab 16 dB | 17.8 MB | 4.4 s |
| mit 5 Ansichten ab 20 dB | 16.6 MB | 3.0 s |

Das sind rund 180 kB je Ereignis. Moeglich wurde das erst durch einen zweiten
Blick auf das Einlesen: `window()` hat frueher jede Archivstunde vollstaendig
entpackt, nur um zu pruefen, ob sie den Zeitpunkt abdeckt - 1186 ms je Bild.
Jetzt werden erst die Zeitstempel gelesen und dann allein der gebrauchte
Ausschnitt entpackt, 47 Zeilen statt 42188: **97 ms**. Ohne das haette ein
Bericht mit einem Dutzend Ansichten eine halbe Minute gekostet.

## Auswertung: Colorgramm und Export

```bash
.venv/bin/python -m meteorscan --report events/events.db \
    --report-archive archive --report-out report
```

Je Monat entstehen drei Dateien:

| Datei | Inhalt |
| --- | --- |
| `colorgramme_JJJJ-MM.png` | Stunden waagerecht, Tage senkrecht, Farbe = Anzahl |
| `RMOB<MM><JJJJ>.TXT` | Tage als Zeilen, 24 Stunden als Spalten, Semikolon |
| `hourly_JJJJ-MM.csv` | eine Zeile je Stunde plus Abdeckung |

Gezaehlt werden nur `underdense`, `overdense` und `head_echo` - Stoerlinien und
Flugzeuge bleiben draussen.

Zwei Dinge, die leicht falsch laufen:

- **Nicht beobachtet ist nicht null.** Stunden ohne laufenden Empfaenger
  werden im Colorgramm grau dargestellt, nicht schwarz. Sonst liest sich eine
  Nacht ohne Empfang wie eine Nacht ohne Meteore - und genau daraus entstehen
  falsche Aktivitaetskurven.
- **Die Abdeckung kommt aus dem Archiv, nicht aus der Ereignisliste.** Die
  Ereignisliste weiss nur, wann etwas passiert ist, nicht wann beobachtet
  wurde. Mit `--report-archive` wird stundengenau ausgezaehlt, wie viel einer
  Stunde tatsaechlich aufgezeichnet wurde - Luecken durch Aussetzer
  eingeschlossen, weil im Archiv je Zeile ein Zeitstempel steht. Ohne die
  Angabe faellt der Bericht auf die grobe Annahme zurueck, dass an Tagen mit
  Ereignissen durchgehend beobachtet wurde.
- **Angebrochene Stunden verzerren Raten.** `hourly_*.csv` hat deshalb
  eine Spalte `abdeckung` von 0 bis 1; wer Raten vergleicht, muss darauf
  normieren. Die Zaehlwerte selbst bleiben roh, wie es die Monatsdatei
  erwartet.
- **Der Monat wird auf volle Laenge gefuellt.** Eine Monatsdatei hat immer
  alle Tage, auch die ohne Beobachtung.

Zum RMOB-Format: rmob.org veroeffentlicht keine Formatspezifikation. Belegt
sind die Dateibenennung `RMOB<MM><JJJJ>.TXT` und die Konvention, Stunde und
Zaehlwert mit Semikolon zu trennen; danach ist dieser Export gebaut. **Vor
einer echten Einreichung bitte gegen die aktuellen Anforderungen des RMOB
pruefen.**

## Tagesbericht als HTML

```bash
.venv/bin/python -m meteorscan --config config.toml --daily \
    --report-archive archive
```

Schreibt `report/daily_JJJJ-MM-TT.html`: Kennzahlen, Tagesverlauf,
Colorgramm des Monats mit hervorgehobenem Tag, Dauer-gegen-SNR-Diagramm,
Klassenuebersicht, alle Screenshots und eine Ereignistabelle. Ohne
`--daily-date` wird der letzte Tag mit Ereignissen genommen; erlaubt sind
`JJJJ-MM-TT`, `heute` und `gestern`.

**Der Bericht ist eine einzige Datei.** Diagramme und Screenshots stecken als
Base64 darin - er laesst sich verschieben, anhaengen und archivieren, ohne
dass Bilder verloren gehen. Nichts wird nachgeladen, auch kein Skript.

### Hell, dunkel oder nach Wunsch des Lesers

```toml
[report]
theme = "dark"   # oder "light" oder "auto"
```

`--daily-theme` sticht den Wert fuer einen einzelnen Lauf. Vorgabe bleibt
`dark`, damit ein vorhandener Bericht beim Neuerzeugen aussieht wie vorher.

Bei **`auto`** stehen beide Paletten als CSS-Variablen im Kopf, und
`prefers-color-scheme` entscheidet. Die Diagramme koennen dem nicht folgen -
ein Rasterbild kennt keine Medienabfrage. Sie stecken deshalb **doppelt** im
Bericht, und das CSS blendet den falschen Satz aus. Gemessen sind alle
Diagramme zusammen 243 kB von 29,8 MB, also **0,84 Prozent**; neben den
Aufnahmen faellt der Doppelsatz nicht ins Gewicht.

**Die helle Palette ist nicht die dunkle mit getauschten Enden.** Der Akzent
`#ff7300` kommt auf Weiss auf 2,73:1 und ist dort als Schriftfarbe
unbrauchbar; hell nimmt darum `#b85000` (5,02:1). Dasselbe gilt fuer die
Klassenfarben - `#e9edf2` fuer Underdense ist auf Weiss nicht zu sehen. Der
Selbsttest prueft nicht auf Gleichstand, sondern auf die einzige Latte, die
sich halten laesst: **ueberall, wo Dunkel 4,5:1 schafft, muss Hell es auch.**

### Acht Kontrastfarben

```toml
[report]
accent = "orange"   # blau, gruen, rot, magenta, cyan, violett, grau
```

`--daily-accent` sticht den Wert; englische Schreibweisen (`blue`, `green`,
`red`, `violet`, `grey`) werden angenommen. Die Farbe faerbt Verweise,
Kachelwerte, die Umrandung des Tages im Colorgramm und die Linien in den
Diagrammen.

**Je Ton gibt es zwei Fassungen, eine je Farbschema.** Dieselbe Farbe kann
nicht auf Schwarz *und* auf Weiss lesbar sein. Beide sind gesucht, nicht
gegriffen: das Verfahren nimmt zu jedem Farbwinkel die **saettigste** Fassung,
deren Kontrast auf der Kachelflaeche dem des bestehenden Orange entspricht
(6,06:1 dunkel, 4,63:1 hell). Dadurch wiegen alle acht optisch gleich schwer.

| Ton | dunkel | hell | | Ton | dunkel | hell |
| --- | --- | --- | --- | --- | --- | --- |
| orange | `#ff7300` | `#b85000` | | magenta | `#ff5cc3` | `#d60489` |
| blau | `#429eff` | `#046ede` | | cyan | `#04acc9` | `#037c91` |
| gruen | `#04b55c` | `#038242` | | violett | `#be7dff` | `#962eff` |
| rot | `#ff6e63` | `#e01304` | | grau | `#949db0` | `#69707d` |

Der schwaechste Wert ueber alle sechzehn Fassungen liegt bei **4,52:1** - auf
der Kachelflaeche, die die schaerfere Bedingung stellt als der Seitengrund.
Orange ist Bit fuer Bit dasselbe wie vorher, damit vorhandene Berichte beim
Neuerzeugen gleich aussehen.

**Rot und Violett sind im dunklen Schema entsaettigt, nicht abgedunkelt.**
Bei voller Saettigung kommen sie auf diesem Kontrastniveau nicht an: Rot geht
mit 0,2126 in die Leuchtdichte ein, Gruen mit 0,7152. Das kostet Farbigkeit,
aber nicht Lesbarkeit.

Die Schrift *auf* dem Akzent - im gedrueckten Knopf, im Blaetterpfeil - wird
je Ton neu bestimmt statt uebernommen: was auf Orange richtig ist, ist es auf
Violett nicht.

**Das Logo faerbt sich nicht mit.** Es ist eine Datei; der Bericht kann sie
nicht umfaerben. Wer den Akzent aendert, erzeugt es neu:

```bash
python -c "from meteorscan.ui.logo import write_pair; write_pair(accent='blau')"
```

Zwei Stellen brauchten mehr als eine Farbe:

- **Nicht beobachtete Tage im Colorgramm.** Auf dunklem Grund liest sich
  Dunkelgrau als Abwesenheit; auf hellem stuende derselbe Wert als schwerer
  Block da und saehe aus wie "sehr viel" statt "nichts gemessen".
- **Das Logo.** Ein Grau, das auf beiden Gruenden traegt, kommt hoechstens
  auf 3,98:1. Darum liegt neben `assets/logo.png` eine
  `assets/logo-light.png`, und der Bericht nimmt sie im hellen Schema.
  **Die Regel gilt fuer jedes Logo:** liegt neben `<name>.png` eine
  `<name>-light.png`, wird sie hell benutzt. Fehlt sie, bleibt es bei dem
  einen Bild - das ist dann eine Entscheidung, kein stiller Fehler.

Beide Fassungen des Standardlogos entstehen mit:

```bash
python -c "from meteorscan.ui.logo import write_pair; write_pair()"
```

**Ein Klick auf eine Aufnahme zeigt sie gross** - Overlay mit X zum
Schliessen, dazu Esc; geblaettert wird mit den Pfeilen links und rechts oder
mit den Pfeiltasten. Galerie und Grossansicht benutzen dasselbe eingebettete
Bild: die Screenshots werden in voller Aufloesung (990 Pixel) als JPEG
eingebettet, gemessen 138 kB je Bild statt 217 kB als PNG. Zwei Fassungen
einzubetten wuerde den Bericht ohne Gewinn verdoppeln. **Der Bericht zeigt
jede Aufnahme des Tages**, in zeitlicher Reihenfolge. `--daily-shots N`
deckelt die Zahl, falls das zu schwer wird; dann kommen die staerksten
hinein. Voreingestellt ist 0, also kein Deckel.

**Vier Symbole je Aufnahme**, in der Kachel wie in der Grossansicht:

| Symbol | Was es tut |
| --- | --- |
| **i** | klappt die Metadaten auf: Zeitpunkt auf die Millisekunde, Klasse, SNR, Dauer, Spitzenfrequenz, Doppler-Drift, Bandbreite, Zeilen, Frequenzhub, Sende- und Abstimmfrequenz, Basisbandrate, FFT und Sprungweite, Quelle, Ordner |
| **Dreieck** | spielt die Aufnahme ab; ein zweiter Klick stoppt sie, und es laeuft immer nur eine |
| **Tonspur mit Pfeil** | laedt die Aufnahme als WAV herunter, so wie sie eingebettet ist (beschnitten und heruntergetaktet, siehe unten); fehlt die WAV-Datei, fehlt auch das Symbol |
| **Pfeil** | laedt das Bild herunter, benannt nach Tag, Uhrzeit und Ereignisnummer |

Die Kopfdaten kommen aus der `meta.json` neben dem Bild; fehlt sie, bleiben
die Werte aus der Datenbank stehen. In der Grossansicht liegen dieselben vier
Symbole unter dem Bild, dazu **i** und **Leertaste** als Tastenkuerzel.

**Der Ton wird beschnitten und heruntergetaktet.** Der Recorder legt das
Basisband auf einen 800-Hz-Ton und filtert bei 1,5 kHz - oberhalb von 8 kHz
Abtastrate steht dort nichts mehr, was zu hoeren waere. Zusammen mit dem
Beschnitt auf das Ereignis plus 1,5 s Vor- und Nachlauf schrumpft eine
Aufnahme von gemessen 195 kB auf 53 kB. `--daily-no-audio` laesst den Ton
ganz weg.

Gemessen an einer echten Nacht wiegt ein Bericht mit 60 Aufnahmen 16,0 MB,
ohne Ton 11,6 MB - Base64 kostet dabei ein Drittel obendrauf. Ungedeckelt
wuchs derselbe Tag mit allen 143 Meteoren auf 38,7 MB. Wer ihn leichter
braucht, setzt `--daily-shots` herunter oder laesst mit `--daily-no-audio`
den Ton weg.

Damit der Browser bei so vielen Bildern nicht einbricht, tragen die
Aufnahmen `loading="lazy"`: aufgebaut wird erst, was ins Bild scrollt. Der
Ton haengt ohnehin mit `preload="none"` daran und wird erst beim Abspielen
angefasst.

Der Download-Knopf bekommt seine Adresse erst im Browser, aus dem Bild
daneben. Stuende sie im HTML, laege jedes Bild zweimal in der Datei. Er
liefert deshalb die eingebettete Fassung (990 px JPEG), nicht das
Original-PNG aus dem Ereignisordner.

Kopf und Standort kommen aus `[station]` in der Konfiguration:

```toml
[station]
beacon  = "GRAVES"
name    = "Max Mustermann"
qth     = "Musterstadt"
locator = "JO40IC"
lat     = 50.11
lon     = 8.68
alt     = 40.0
logo    = "assets/logo.png"
url     = "beispiel.de"
```

Der Standort dient zugleich als Vorgabe fuer den ADS-B-Abgleich: steht unter
`[adsb]` kein `rx_lat`, nimmt der Scanner den aus `[station]`. `--station
BREITE,LAENGE[,HOEHE]` setzt ihn auf der Kommandozeile.

### Eine andere Bake als GRAVES

Voreingestellt ist GRAVES auf 143,050 MHz. Gerechnet wird aber nirgends mit
dieser Zahl: die Wellenlaenge fuer den Doppler zieht der Scanner aus
`[radio] signal_freq`, die Richtung aus `[adsb] tx_lat`/`tx_lon`. Fuer eine
andere Bake reichen drei Eintraege - **BRAMS** (Dourbes, Belgien) etwa:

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

`[station] beacon` ist reine Beschriftung, aber sie gehoert dazu: sie steht
im Berichtskopf, in der Peilung ueber dem Wasserfall, in der Statuszeile des
kopflosen Laufs und im Kommentar des Linux-Starters. Vorher stand dort
ueberall fest "GRAVES" - auch auf dem Weg nach Dourbes. Leer laesst die
Angabe weg, statt einen Namen zu erfinden.

Von Duesseldorf aus gemessen:

| | GRAVES | BRAMS |
| --- | --- | --- |
| Frequenz | 143,050 MHz | 49,970 MHz |
| Wellenlaenge | 2,096 m | 5,999 m |
| Richtung | 192,6 Grad (SSW) | 231,8 Grad (SW) |
| Entfernung | 441 km | 200 km |
| Streupunkt | 23 Grad hoch | 44 Grad hoch |

**Der Doppler ist bei BRAMS 2,86-mal kleiner**, weil die Wellenlaenge
dreimal groesser ist: 100 m/s Hoehenwind ergeben monostatisch 33 Hz statt 95.
Das Band von +/- 600 Hz waere dort noch grosszuegiger als hier - fuer GRAVES
reichen gemessen +/- 300 Hz, fuer BRAMS entsprechend rund +/- 120 Hz. Die
1,46 Hz Aufloesung bleiben dagegen richtig: die Echobreite kommt aus der
Dauer, nicht aus der Wellenlaenge.

Zwei Dinge sind damit **nicht** geprueft: die Schwellwerte des Detektors sind
gegen GRAVES-Simulationen gemessen, nicht gegen 6-m-Empfang, und wie sich ein
RTL-SDR bei 50 MHz schlaegt, weiss ich nicht - der R820T deckt ab 24 MHz ab,
ist am unteren Ende aber unempfindlicher, und 49,97 MHz liegt dicht am
6-m-Amateurband.

### Zwei Instanzen parallel

Geht - GRAVES und BRAMS gleichzeitig, zwei Sticks ueber `[radio]
device_index`. Es gibt keine Sperre und keinen Einzelinstanz-Schutz.
Gemessen kostet ein kopfloser Lauf 3-5 Prozent eines Kerns und rund 100 MB;
zwei parallel liefen ohne einen einzigen verworfenen Block.

**Jede Instanz braucht aber ihre eigenen Verzeichnisse:**

```toml
[record]
directory = "graves/events"
[archive]
directory = "graves/archive"
```

Dazu ein eigenes `--report-out`, sonst ueberschreibt der zweite Lauf den
Tagesbericht des ersten.

**`--daily`, `--report`, `--noise` und `--stats` folgen dabei
`[record] directory`.** Ohne Angabe nehmen sie die Datenbank, in die *diese*
Konfiguration schreibt - frueher stand dort fest `events/events.db`, und
zwei Instanzen mit getrennten Verzeichnissen bekamen von beiden denselben
Bericht, naemlich den einer dritten Datenbank. Eine ausdrueckliche Angabe
(`--daily pfad/zur/events.db`) sticht die Konfiguration weiterhin, und ohne
Konfigurationsdatei bleibt es bei `events/events.db` wie bisher.

**Warum das nicht nur Ordnungsliebe ist.** Zeigen zwei Scanner auf dasselbe
Archivverzeichnis, landen ihre Zeilen abwechselnd in derselben Stundendatei,
und den Beipackzettel gewinnt, wer zuletzt schreibt. Gemessen ergab das eine
strukturell gueltige Datei mit **398 statt 198 Zeilen**, deren Haelfte auf
einer Frequenz aufgenommen wurde, die nicht darinsteht - ohne Fehlermeldung.

Der Archivschreiber prueft das jetzt beim Oeffnen: stimmen `bins`,
`freq_lo`/`freq_hi`, `row_rate`, `offset_db`, `step_db` oder `signal_freq`
nicht mit dem ueberein, was schon in der Datei steht, wird nicht
geschrieben. Die Meldung nennt Feld, beide Werte und den Ausweg:

```
[archiv] abgeschaltet: .../19.bin gehoert zu einer anderen Aufnahme
(signal_freq: vorhanden 143050000.0, jetzt 49970000.0). Laeuft ein zweiter
Scanner auf dasselbe Archivverzeichnis? Jede Instanz braucht ein eigenes.
```

Abgeschaltet wird **sofort**, nicht erst nach den fuenf Fehlern, die einem
Schreibfehler zugestanden werden: eine volle Platte gibt sich vielleicht,
das hier gaebe sich nie. Der Scanner laeuft weiter und zaehlt Ereignisse -
nur das Archiv schweigt.

Zwei Faelle loesen bewusst *nicht* aus: der Neustart derselben Instanz
mitten in der Stunde haengt normal an, und ein altes Archiv ohne
`signal_freq` wird in Ruhe gelassen - was dort nicht steht, laesst sich
nicht widerlegen.

**Die Ereignisdatenbank haelt die Baken auseinander.** Jedes Ereignis traegt
seine Bake in der Spalte `beacon`. Ohne sie waeren zwei Baken in einer Datei
nicht zu trennen: `peak_freq` ist eine Ablage von der jeweiligen
Mittenfrequenz, und -324 Hz heisst dann in der einen Zeile 143,0497 MHz und
in der naechsten 49,9697 MHz.

Vorhandene Datenbanken bekommen die Spalte per `ALTER TABLE` beim naechsten
Schreiben; aeltere Zeilen behalten den leeren Text - unbekannt ist ehrlicher
als geraten. Beim Lesen wird eine fehlende Spalte mit Leerstring aufgefuellt,
statt den Tag zu verlieren.

Trifft der Recorder in einer Datei eine andere Bake an, sagt er es:

```
[ereignisse] .../events.db enthaelt bereits Ereignisse von GRAVES,
geschrieben wird jetzt BRAMS. Die Spalte haelt beide auseinander, der
Tagesbericht zaehlt sie aber zusammen - besser ein eigenes
[record] directory je Instanz.
```

Anders als beim Archiv wird nichts abgeschaltet: hier geht nichts verloren,
die Datei bleibt brauchbar. Der Tagesbericht nennt dann beide Baken im Kopf
(`BRAMS + GRAVES`), **laesst die Frequenz weg** - fuer eine der beiden waere
sie falsch - und schreibt darunter, dass Rate, Tagesverlauf und
Klassenuebersicht sie zusammenzaehlen.

**Der Kopf nennt, was aufgenommen wurde, nicht was eingestellt ist.** Steht
in den Daten eine Bake, sticht sie `[station] beacon`; sonst greift die
Konfiguration. Sonst behauptete ein alter Tag, auf der Bake aufgenommen
worden zu sein, auf die man heute gerade hoert.

**Was fehlt, entfaellt.** Jede Zeile des Kopfblocks steht fuer sich: ohne
Namen faellt die fette Zeile weg, ohne Locator bleibt der Ortsname allein
stehen (ohne haengendes `·`), ohne `url` gibt es keinen Link. `alt` haengt an
der Koordinatenzeile (`51.23°N 6.79°O · 40 m`) statt eine eigene zu
bekommen - allein stuende dort eine Hoehe ohne Ort. Die Vorgabe ist `None`
und nicht `0.0`, damit sich "nicht eingetragen" von "auf Meereshoehe"
unterscheiden laesst: sonst bekaeme jeder unkonfigurierte Bericht ein
`0 m`, und ein Standort an der Kueste duerfte seine Null nicht behalten. Ist gar nichts
gesetzt, entfaellt der ganze Block statt als leerer Kasten dazustehen. Die
Vorgaben sind leer beziehungsweise `None` - insbesondere `lat` und `lon` sind
*nicht* vorbelegt, ein anderer Betreiber bekommt also keine Duesseldorfer
Koordinaten in seinen Bericht.

Eine Ausnahme meldet sich: **steht nur eine der beiden Koordinaten da**,
sagt der Scanner das beim Start. Eine halbe Koordinate ist kein Standort und
wird verworfen - stumm weggelassen war sie der leiseste Fehler in der ganzen
Konfiguration, und sie wanderte frueher als `rx_lon = None` bis in die
ADS-B-Geometrie.

**Ohne eigenes Logo steht die Vorgabe im Kopf.** `assets/logo.png` liegt
mitgeliefert im Baum: die Wortmarke `meteorscan`, zweifarbig - `meteor` in
der Schriftfarbe des Berichts, `scan` im Akzent -, davor der Meteor aus dem
Programmicon. Dass Kopf und Reiter dieselbe Marke tragen, ist Absicht.

Sie ist gezeichnet, nicht gemalt, und laesst sich neu erzeugen, wenn sich
die Akzentfarbe aendert:

```bash
python -c "from meteorscan.ui.logo import write_pair; write_pair()"
```

Abgestimmt wurde sie nicht auf die Datei, sondern auf die Anzeige: der
Bericht zeigt das Logo mit `height: 44px`, und dort wird der Meteor
unterhalb von 0,6 der Hoehe zur Schliere und ueber 0,8 erdrueckt er die
Schrift. Gemessen bei 44 Pixel liegt der Wert bei 0,72.

**Das Programmicon steht als Favicon im Kopf** - dasselbe, das im Dock und im
Fenster sitzt, aus `[ui] icon` oder gezeichnet, wenn dort nichts steht. Es
wird in **zwei Kantenlaengen einzeln gezeichnet** (16 und 32 Pixel, zusammen
2,7 kB) statt einmal gross und vom Browser verkleinert: `ui/icon.py` zieht
den weissgluehenden Kopf unterhalb von 64 Pixeln relativ groesser, weil er
sonst beim Verkleinern zu mattem Grau verwaescht. Gemessen an der
Farbenergie des Streifens bringt das bei 16 Pixel **116 % mehr**, bei 32
Pixel 64 % - genau die Korrektur, die entfiele, wenn man das Verkleinern dem
Browser ueberliesse. Ein Icon-Pfad, der ins Leere zeigt, kostet den Bericht
nicht: dann wird der Meteor gezeichnet.

Zwei Dinge, die der Bericht bewusst anders macht als eine blosse Zaehlung:

- **Die Rate ist auf die Messzeit normiert**, nicht auf 24 Stunden. Eine
  Stunde, in der der Empfaenger nur 30 Minuten lief, zaehlt doppelt. Ohne
  `--report-archive` ist diese Messzeit nur geschaetzt - dann unterstellt der
  Bericht durchgehenden Empfang zwischen dem ersten und dem letzten Ereignis
  und sagt das im Text auch.
- **Unter dem Tagesverlauf steht die Abdeckung.** Eine niedrige Zaehlung in
  einer Stunde ohne Empfaenger ist kein Aktivitaetsminimum, und das soll man
  sehen koennen, ohne die CSV danebenzulegen.

## Weboberflaeche im Heimnetz

```bash
.venv/bin/python -m meteorscan --config config.toml --serve
```

Danach im Browser `http://<name-des-macs>.local:8143/` von jedem Geraet im
Heimnetz. Die Weboberflaeche ist ein **eigener Prozess**, der nur liest:
Datenbank (`mode=ro`), Ereignisordner, das Alter der Archivdatei und das
Protokoll. Sie laesst sich deshalb jederzeit starten und beenden, auch
mitten in einem produktiven Lauf, ohne den Empfang anzufassen. Qt laedt sie
nicht, und ausser der Standardbibliothek braucht sie nichts.

- **Live** zeigt durchgehend die letzten 24 Stunden, rollend und nicht ab
  Mitternacht, und schreibt zu jeder Zahl den Zeitraum mit Uhrzeit: empfaengt
  oder steht, Meteore der letzten 24 Stunden und der letzten Stunde, Noise
  Floor der letzten Minute, Watchdog-Neustarts seit Scannerstart, Meteore je
  Stunde als Balken und die Meteore selbst mit Spektrogramm und Ton. Ohne
  Meteore steht dort nur eine Zeile mit dem letzten; aeltere Tage stehen
  unter Tage. Ein Klick aufs Bild oeffnet die Grossansicht wie im
  Tagesbericht (blaettern mit den Pfeiltasten, `i` fuer die Metadaten,
  Leertaste fuer den Ton, Esc schliesst). Bild und Aufnahme lassen sich
  auf der Karte und in der Grossansicht herunterladen, die Aufnahme als
  volle `audio.wav` aus dem Ereignisordner. Die Kacheln laden alle 15 s nach,
  die ganze Seite alle fuenf Minuten, aber nicht, waehrend ein Echo
  abgespielt wird oder die Grossansicht offen ist.
- **Tage** listet alle Tage mit Ereignissen, jeweils mit allen Ereignissen
  des Tages und dem Tagesbericht, falls es einen gibt.
- **Statistik** rechnet ueber einen frei waehlbaren Zeitraum (Datumsfelder
  oder Heute, 7 Tage, 30 Tage, Dieser Monat, Alles; hoechstens 400 Tage),
  bei Bedarf auf volle Stunden in UTC eingegrenzt, etwa vom 13.12. 18:00 bis
  14.12. 06:00. Die Uhrzeit gilt fuer Anfang und Ende des ganzen Zeitraums,
  nicht fuer jeden Tag darin, und wirkt auf Kennzahlen, Diagramme und CSV;
  die RMOB-Datei bleibt beim vollen Monat. Gezeigt werden
  Kennzahlen mit Messzeit und staerkster Stunde, dazu Diagramme - der
  lineare Verlauf (jede Stunde ein Balken, nach Klasse gestapelt, bis 16
  Tage mit Marken um Mitternacht und 12 Uhr), die Tage
  uebereinander ueber der Tageszeit (auf die Messzeit hochgerechnet, mit
  Mittel) und das Colorgramm. Jedes Diagramm laesst sich als PNG
  herunterladen, die Zahlen dahinter als CSV je Stunde und Klasse sowie je
  Meteor. Dazu kommen die Verteilungen (SNR, Dauer und Spitzenfrequenz als
  nach Klasse gestapelte Histogramme mit Median, Dauer gegen SNR; die Dauer
  mit einem Balken je Spektrogrammzeile, ueber 2,5 s gesammelt) und der
  Noise Floor des Zeitraums mit Impulsen, Raster und Tagesgang, damit sich
  ein Einbruch der Rate dem Empfaenger oder dem Himmel zuordnen laesst.
  SNR und Dauer stehen zusaetzlich als Zeitreihe da (zwei Achsen auf
  derselben Zeit, Dauer logarithmisch): Median und mittlere Haelfte je
  Zeitabschnitt - eine Stunde bis eine Woche, je nach Laenge des Zeitraums,
  ab 5 Meteoren -, die einzelnen Meteore als Punkte dahinter. Unter **Aussortiert**
  stehen Flugzeuge, Stoertraeger und Breitbandstoerungen aus der Tabelle
  `rejected`: Verlauf je Stunde, Summe ueber die Tageszeit und Dauer gegen
  SNR mit den Meteoren blass dahinter, dazu eine CSV. Was unter der
  Ausloeseschwelle des Detektors (13 dB) bleibt, wird nie ein Ereignis und
  steht auch dort nicht.
  **Meteorstrom** vergleicht die gezaehlten Raten mit dem, was ein bekannter
  Strom an dieser Station liefern sollte: Eine Spur wird nur gehoert, wenn
  sie die Bake zum Empfaenger spiegelt, und das haengt vom Stand des
  Radianten ab (`report/showers.py`). Angepasst werden nur drei Staerken -
  konstanter Hintergrund, Tagesgang der Sporadischen, Strom; Maximum,
  Radiant und Dauer stammen aus dem IMO-Kalender 2026 und aus Jenniskens
  1994. Antennendiagramme kennt das Modell nicht, einzelne Stunden koennen
  daher abweichen. Braucht `[station] lat`/`lon`, mindestens 48 h Messzeit
  und 50 Meteore, hoechstens 31 Tage.
  Der Jahresvergleich legt denselben Kalenderzeitraum (bis 366 Tage) aus
  allen Jahren mit Daten uebereinander - bis drei Tage als Stundenraten,
  darueber als Tagesraten, immer Meteore durch Messzeit; er erscheint, sobald
  es den Zeitraum aus zwei Jahren gibt. Fuer jeden Monat des Zeitraums gibt
  es die RMOB-Monatsdatei zum Herunterladen, dieselbe wie mit `--report`
  (zum Format siehe den Hinweis dort). Die
  Messzeit kommt aus dem Spektrogramm-Archiv; Stunden mit weniger als 20 %
  Messzeit gelten als nicht beobachtet und stehen grau da, statt als null.
- **Berichte** zeigt die Tagesberichte und erzeugt auf Knopfdruck einen neuen
  fuer heute, gestern oder ein Datum.

"Empfaengt" heisst: Die Archivdatei der laufenden Stunde ist juenger als 30 s.
Das ist das ehrlichere Lebenszeichen als der Prozess, denn ein haengender
Stick laesst den Prozess leben und das Archiv stehen. Ohne Archiv gilt
ersatzweise die Noise-Reihe (juenger als drei Minuten).

**Tagesbericht automatisch.** Der Bericht des Vortags entsteht einmal am Tag
ab `daily_at` (Vorgabe 00:15 UTC), dann mit vollstaendiger Nacht und
geschlossener letzter Archivstunde. Ein Bericht fuer den laufenden Tag alle N
Minuten geht mit `report_every`, ist aber Vorgabe aus: Er wird jedes Mal
komplett neu gerechnet (ein voller Tag ergibt rund 66 MB und braucht etwa eine
Minute), und die Liveansicht kostet dagegen nichts. Berichte laufen immer
als eigener Prozess mit `nice -n 15` und immer nur einer zur Zeit.

**Automatisch starten.** Als Hintergrunddienst startet die Oberflaeche bei
der Anmeldung und nach einem Absturz von selbst neu (gedrosselt auf 30 s,
mit `Nice 10`, Ausgabe nach `web.log`). Die Dienstdatei legt an:

```bash
.venv/bin/python -m meteorscan --config config.toml --make-web-service
```

Unter macOS entsteht ein LaunchAgent in `~/Library/LaunchAgents/`, unter
Linux eine systemd-Benutzereinheit in `~/.config/systemd/user/`. Der Name
folgt aus `[station] url` - aus `example.org` wird
`org.example.meteorscan.web`, ohne Adresse `org.meteorscan.scanner.web`.
Arbeitsverzeichnis ist das Projektverzeichnis (die Pfade in `events.db`
sind relativ). Geladen wird der Dienst nicht; die passenden Befehle gibt
der Aufruf aus, unter macOS etwa:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.example.meteorscan.web.plist
```

```bash
launchctl kickstart -k gui/$(id -u)/org.example.meteorscan.web
```

```bash
launchctl bootout gui/$(id -u)/org.example.meteorscan.web
```

Laden, nach einer Codeaenderung neu starten, abschalten. Wegen `KeepAlive`
hilft `pkill` hier nicht, launchd startet den Server nach 30 s wieder.

**Was sie nicht tut.** Kein Login, kein Steuern des Scanners, kein Live-
Wasserfall. Ausgeliefert werden nur PNG, WAV, HTML, JSON und CSV aus
`events/` und `report/`. `config.toml`, `iq.npz` und die Datenbank selbst
bleiben zu, auch ueber `..` in der Adresse. Mit `lan_only = true` (Vorgabe)
werden nur Absender aus privaten Netzen beantwortet. Das hilft gegen einen
versehentlich weitergeleiteten Port, ersetzt aber kein Passwort: Im Heimnetz
sieht jeder alles. Ein Bericht laesst sich nur vom Formular der Seite selbst
anstossen, nicht von einer fremden Webseite aus.

```toml
[web]
host         = "0.0.0.0"      # "127.0.0.1" = nur von diesem Rechner aus
port         = 8143
lan_only     = true
log          = "scanner.log"
reports      = "report"
recent       = 30
daily_at     = "00:15"        # UTC; "" = kein automatischer Bericht
report_every = 0              # Bericht fuer heute alle N Minuten; 0 = aus
```

## Eigenes Icon und ein Startknopf

```bash
.venv/bin/python -m meteorscan --config config.toml --make-app . --source rtl
```

Legt `Meteor-Scanner.app` an - anklickbar, mit eigenem Icon im Dock und im
Finder. Das Paket laesst sich auf den Schreibtisch oder nach `/Programme`
verschieben.

**Alles, was nicht das Bauen steuert, wandert ins Startskript.** Man schreibt
den Aufruf also genau so hin, wie er spaeter laufen soll, und setzt nur
`--make-app` davor. Gebaut wird mit `--config`, `--make-app` und
`--make-icon`; alles andere landet im Paket. Der Pfad zur Konfiguration wird
dabei absolut eingetragen - das Paket startet spaeter aus dem Finder, nicht
aus diesem Arbeitsverzeichnis.

**Das gilt besonders fuer `--source`.** Die Vorgabe ist `sim`, der Generator
ohne Hardware. Ein Paket ohne `--source rtl` startet also den Simulator, und
das faellt erst auf, wenn im Wasserfall zu viele schoene Meteore stehen. Wer
das nicht bei jedem Bauen bedenken will, schreibt es in die Konfiguration:

```toml
source = "rtl"     # ganz oben, vor der ersten [Gruppe]
```

Die Reihenfolge ist: Vorgabe `sim`, dann `source` aus der Konfiguration, dann
`--source` von der Kommandozeile. Beim Bauen sagt der Befehl an, was er
eingetragen hat, und warnt, wenn dabei der Simulator herauskaeme.

Beim Start laesst sich noch nachlegen, ohne neu zu bauen - das Startskript
reicht durch, was ankommt:

```bash
open Meteor-Scanner.app --args --headless --archive archive
```

### Der Nachtlauf als Startknopf

**Zwei Dinge kann eine Kommandozeile, die im Paket sonst verlorengingen:**
den Rechner wachhalten und die Ausgabe mitschreiben. Dafuer gibt es zwei
eigene Bau-Schalter. Der uebliche Nachtlauf lautet von Hand

```bash
caffeinate -is \
    .venv/bin/python -m meteorscan --config config.toml --source rtl \
    --archive archive --events events --headless > scanner.log 2>&1
```

und als Startobjekt gebaut wird er so:

```bash
.venv/bin/python -m meteorscan --config config.toml --make-app . \
    --make-app-log scanner.log --make-app-awake \
    --source rtl --archive archive --events events --headless
```

Der Bau sagt an, was er eingetragen hat:

```
  Meteor-Scanner.app
Startet:  --source rtl --archive archive --events events --headless
          (Konfiguration: /Users/.../config.toml)
Protokoll: /Users/.../scanner.log  (wird angehaengt, nicht ueberschrieben)
Wachhalter: caffeinate -is, gebunden an den Scannerprozess
```

Im Paket steht danach:

```sh
#!/bin/sh
cd /Users/.../Meteor-Scanner || exit 1
printf '\n===== %s =====\n' "$(date -u '+%Y-%m-%d %H:%M:%S UTC')" >> .../scanner.log
exec >> .../scanner.log 2>&1
caffeinate -is -w $$ &
exec .../.venv/bin/python -m meteorscan --config .../config.toml \
    --source rtl --archive archive --events events --headless "$@"
```

Damit laeuft die Nacht ohne Fenster: ein Doppelklick, der Rechner bleibt
wach, alles landet in `scanner.log`, und am Morgen macht `--daily` den Bericht
daraus. Laesst man `--headless` weg, kommt stattdessen der Wasserfall -
dasselbe Paket, ein Schalter Unterschied.

**Beendet wird der kopflose Lauf mit SIGINT, nicht mit SIGTERM:**

```bash
pkill -INT -f meteorscan
```

Der Scanner faengt `KeyboardInterrupt` ab und laeuft dann durch sein
`finally`: Archivstunde schliessen, Datenbank schliessen, Bilanz ausgeben.
Gemessen an einem Lauf ueber das Startobjekt steht danach im Protokoll

```
0 Ereignisse, 0 aufgezeichnet, 54 Bloecke (0 verworfen), 56 Zeilen
Archiv: 56 Zeilen, 0.0 MB
```

Ein `pkill` ohne `-INT` schickt SIGTERM, und das beendet Python sofort - der
Lauf endet, aber diese Bilanz fehlt.

**Die Fensterfassung reagiert auf beides nicht.** Qt sitzt in seiner eigenen
Ereignisschleife und reicht SIGINT nicht an Python weiter; ein
`osascript ... to quit` findet das Programm nicht, weil der Interpreter aus
dem Python-Framework laeuft und sich fuer macOS als *Python* ausgibt, nicht
als *Meteor-Scanner*. Dort beendet man ueber das Fenster - dessen
`closeEvent` haelt die Kette an und schliesst Archiv und Datenbank. Fuer den
unbeaufsichtigten Lauf ist ohnehin `--headless` die richtige Fassung, schon
weil sie sich aus einem Skript heraus sauber beenden laesst.

Verliert man das Archiv bei einem harten Abbruch? Nein, nur die letzten
Sekunden: der Archivschreiber leert seinen Puffer alle 128 Zeilen, also
etwa alle 11 Sekunden. Nach einem SIGTERM mitten im Empfang liessen sich
14336 Zeilen (20,4 Minuten) vollstaendig zurueckgelesen - Kopf, Zeitstempel
und alle Frames unversehrt.

**Zwei Kopien des Pakets sind nicht harmlos.** Beide tragen dieselbe
Bundle-Kennung, und macOS loest `open` ueber die Kennung auf - ein `open` auf
die eine Kopie kann die andere starten. Beim Ausprobieren einer zweiten
Fassung also die alte vorher wegraeumen, oder die neue nur ueber ihren
vollen Pfad im Paket starten:

```bash
Meteor-Scanner.app/Contents/MacOS/meteor-scanner --heading
```

Das umgeht LaunchServices ganz und ist auch der schnellste Weg, ein frisch
gebautes Paket zu pruefen, ohne den Empfang zu starten.

Drei Entscheidungen stecken darin:

- **Angehaengt statt ueberschrieben.** `>` wuerde beim zweiten Doppelklick
  die Nacht davor loeschen. Die Trennzeile mit UTC-Zeitstempel haelt die
  Laeufe im Protokoll auseinander. Wer lieber ueberschreibt, aendert das
  `>>` im Skript - es ist eine gewoehnliche Textdatei.
- **`exec >>` statt Umleitung am Ende der Zeile.** So erbt der Scanner die
  bereits umgelenkten Dateikanaele; das gilt dann auch fuer alles, was
  darunter noch Ausgaben macht.
- **`caffeinate -is -w $$ &` statt `caffeinate -is python ...`.** Die
  vorgeschaltete Variante machte `caffeinate` zum Hauptprozess und Python zu
  seinem Kind - das Paket verloere im Dock seinen Namen. Mit `-w $$` bindet
  sich der Wachhalter an *diesen* Prozess, und weil `exec` die Kennung
  behaelt, endet die Sperre genau dann, wenn der Scanner endet, auch beim
  Absturz. Nachgemessen mit `pmset -g assertions`:
  `PreventUserIdleSystemSleep 1` waehrend des Laufs, danach ist der
  Wachhalter von selbst weg.

Unter Linux uebernimmt `systemd-inhibit --what=idle:sleep` die Rolle von
`caffeinate`; ohne systemd bleibt der Schalter wirkungslos, und der Bau sagt
das an.

**Das Icon wird gezeichnet, nicht mitgeliefert.** Ein PNG im Repository
muesste in jeder Groesse dabeiliegen und passte nach jeder Farbaenderung
nicht mehr. Stattdessen entsteht es in `meteorscan/ui/icon.py` aus denselben
Farben wie der Wasserfall, in genau der Kantenlaenge, die gebraucht wird: ein
Meteor mit weissgluehendem Kopf ueber dem Nachtblau der `sdr`-Farbtabelle.
Wer ein eigenes Bild will, traegt es in die Konfiguration ein - es wird
eingepasst, nicht verzerrt:

```toml
[ui]
icon = "assets/mein-icon.png"
```

Die drei Formate einzeln gibt es mit `--make-icon` (Vorgabe: `assets/`):

| Datei | Wofuer |
| --- | --- |
| `icon.png` | 512 Pixel, fuer alles Uebrige |
| `icon.icns` | macOS-Programmpaket, sechs Groessen von 32 bis 1024 |
| `icon.ico` | Windows-Verknuepfung, sechs Groessen von 16 bis 256 |

Die ICNS-Datei entsteht ohne `iconutil`: das Format ist ein Container aus
Kennung, Gesamtlaenge und je Eintrag vier Zeichen Typ, vier Byte Laenge und
den PNG-Daten. Das sind zehn Zeilen und laeuft auch dort, wo die
Entwicklerwerkzeuge von Apple fehlen. Geprueft ist es gegen `iconutil`,
`sips` und Pillow.

**Das Dock-Icon kommt auf zwei Wegen**, und beide sind noetig:

- Beim Start aus dem Finder nimmt macOS das `icon.icns` aus dem Paket. Das
  ist auch das Bild, das im Finder auf dem Paket sitzt.
- Waehrend das Programm laeuft, setzt Qt es ueber
  `QApplication.setWindowIcon()` noch einmal - damit traegt das Fenster
  dasselbe Icon, auch wenn der Scanner von der Kommandozeile gestartet
  wurde und gar kein Paket im Spiel ist. Der Cocoa-Teil von Qt reicht das an
  `setApplicationIconImage:` weiter, also an genau die Stelle, die das Dock
  liest.

**Das Paket ist ein Verweis, keine Kopie.** Darin steht ein vierzeiliges
Shell-Skript: ins Projektverzeichnis wechseln, den Interpreter *dieses* venv
starten, `-m meteorscan --config <absoluter Pfad>` anhaengen. Nichts wird
uebersetzt, nichts eingepackt; geaenderter Code laeuft beim naechsten Start.
Der Preis: verschiebt man Projekt oder venv, zeigt das Paket ins Leere -
dann noch einmal `--make-app`.

Eine Falle steckt darin, die beim ersten Versuch auch zugeschnappt ist: der
Interpreter darf **nicht** ueber `Path.resolve()` laufen. In einem venv ist
`bin/python` ein Verweis auf den System-Python, und wer dem Verweis folgt,
startet Python ohne die Pakete des venv. Das Paket braeche dann mit
"No module named pyqtgraph" ab - beim Anklicken, wo niemand die Meldung
sieht.

Unter Linux schreibt derselbe Befehl eine `.desktop`-Datei mit dem PNG
daneben. Unter Windows gibt es kein Startobjekt; dort legt man eine
Verknuepfung auf `pythonw.exe -m meteorscan` an und waehlt das `icon.ico`
aus.

## Unterschiede zwischen macOS, Linux und Windows

Der Scanner selbst ist plattformunabhaengig - NumPy, SciPy, matplotlib und
`pyrtlsdr` laufen ueberall gleich. Verschieden ist alles, was das
Betriebssystem beisteuert: Treiber, Startobjekt, Wachhalten, Beenden.

| | macOS | Linux | Windows |
| --- | --- | --- | --- |
| Treiber | `brew install rtl-sdr` | `apt install rtl-sdr`, DVB-Treiber ausschliessen | Zadig: WinUSB statt DVB-Treiber |
| Interpreter im venv | `.venv/bin/python` | `.venv/bin/python` | `.venv\Scripts\python.exe` |
| `--make-app` erzeugt | `Meteor-Scanner.app` | `meteor-scanner.desktop` + PNG | nichts - Verknuepfung von Hand |
| Icon | `.icns` im Paket | PNG neben der `.desktop` | `.ico` aus `--make-icon` |
| `--make-app-awake` | `caffeinate -is -w $$` | `systemd-inhibit --what=idle:sleep` | nicht umgesetzt |
| kopflos beenden | `pkill -INT -f "meteorscan.*--headless"` | dasselbe | kein SIGINT; Strg-C im Fenster |
| Stand | gemessen | im Container geprueft, ohne echten Stick | ungetestet |

Entwickelt und im Dauerbetrieb ist das hier auf macOS. Stand der uebrigen
Plattformen am 18.12.2026:

| Plattform | Stand |
| --- | --- |
| Linux ARM64 | Debian 13, Python 3.13: voller Selbsttest gruen |
| Linux AMD64 | Ubuntu 24.04, Python 3.12, emuliert: Selbsttest ohne die drei zeitkritischen Gruppen gruen |
| Raspberry Pi 5 | **ungetestet**, rechnerisch etwa 7 % eines Kerns |
| Raspberry Pi 4 | **ungetestet**, rechnerisch etwa 16-22 % eines Kerns |
| Windows | **ungetestet** |

Auf beiden Linux-Varianten liefen ausserdem: das Startobjekt ueber
`gio launch`, das Beenden per SIGINT bis zum Schliessen des Empfaengers, das
Fenster unter X11 und die Weboberflaeche; `desktop-file-validate` und
`systemd-analyze verify` sind ohne Beanstandung. Der Stick war dabei ein
Platzhalter, der Rauschen in Echtzeit liefert - USB und Treiber sind also
**nicht** geprueft.

Die Pi-Werte sind hochgerechnet: kopflos mit Archiv gemessen 1,18 % eines
M6-Kerns unter Linux ARM64, umgelegt mit dem Einzelkern-Wert aus Geekbench 6
(M6 rund 4650, Pi 5 rund 764, Pi 4 je nach Quelle 247 bis 340). Nicht
enthalten sind die Ereignisbilder und der Prozess `rtl_sdr`. Auf 0,21 Kern
gedrosselt - so viel leisten die vier Kerne eines Pi 4 nach dem schlechteren
Wert zusammen - hielt der Scanner Echtzeit. Noetig ist ein 64-Bit-System; fuer
32 Bit gibt es keine fertigen Pakete von NumPy und SciPy.

**Linux.** Zwei Dinge sind beim RTL-Stick anders als unter macOS. Erstens
belegt der Kernel ihn beim Einstecken als DVB-Empfaenger; das Modul muss
weg:

```bash
echo 'blacklist dvb_usb_rtl28xxu' | sudo tee /etc/modprobe.d/no-rtl-dvb.conf
```

Zweitens braucht der Zugriff ohne `sudo` eine udev-Regel - das Paket
`rtl-sdr` bringt sie ueblicherweise als `/lib/udev/rules.d/60-librtlsdr.rules`
schon mit. Fuer den RTL-SDR Blog V4 muss das Paket 2.0.1 oder neuer sein
(Debian 13, Ubuntu 24.04). Das Fenster braucht `libxcb-cursor0`, die Glocke
`libva2` und `libpulse0`. Die erzeugte `.desktop`-Datei gehoert nach
`~/.local/share/applications/`; ob sie in Ordnung ist, sagt
`desktop-file-validate`. Auf einem Raspberry Pi laeuft der Scanner sinnvoll
nur kopflos - dafuer muss PyQt6 gar nicht installiert sein (siehe unten).

**Windows.** Es gibt kein Startobjekt. Der Weg von Hand: `--make-icon`
schreibt `assets\icon.ico`, dann eine Verknuepfung auf

```
.venv\Scripts\pythonw.exe -m meteorscan --config config.toml --source rtl
```

anlegen, unter *Ausfuehren in* das Projektverzeichnis eintragen und unter
*Anderes Symbol* die `icon.ico` waehlen. `pythonw.exe` statt `python.exe`
unterdrueckt das Konsolenfenster. Fuer ein Protokoll nimmt man stattdessen
eine `.cmd`-Datei mit `> scanner.log 2>&1` am Ende. Das Wachhalten hat kein
Gegenstueck im Code; es geht ueber die Energieoptionen oder ein
`powercfg`-Schema.

**Qt wird nur fuer die Oberflaeche geladen.** Frueher zog jeder Aufruf die
ganze Qt-Schicht mit: `from ..ui import colormaps` im Recorder laedt das
Paket `meteorscan.ui`, und dessen `__init__` lud das Hauptfenster samt
pyqtgraph und PyQt6. Ein kopfloser Lauf auf einem Raspberry Pi ohne PyQt6
waere damit an einem ImportError gescheitert - obwohl er Qt nicht braucht.
Seit dem Umbau auf `__getattr__` gilt gemessen:

| Aufruf | geladene Qt-Module |
| --- | --- |
| `import meteorscan.app` (kopflos, Bericht, Icon) | 0 |
| `from meteorscan.ui import MainWindow` | 172 |

Der Selbsttest prueft das in einem eigenen Interpreter, damit es nicht
unbemerkt zurueckkommt.

## Flugzeugabgleich ueber ADS-B (abschaltbar, Vorgabe: aus)

Der heuristische Flugzeugfilter im Detektor geht ueber Dauer und Dopplerhub -
er trifft meistens, aber eben nur meistens. Mit ADS-B laesst sich statt dessen
ausrechnen, welche Frequenzverschiebung ein bekanntes Flugzeug an diesem Ort
und zu dieser Zeit erzeugen **muss**:

    f_d = -(1/lambda) * d/dt (|P - Sender| + |P - Empfaenger|)

Passt die gerechnete Frequenz zum beobachteten Dopplerhub, ist die Sache
entschieden - keine Heuristik mehr.

```bash
.venv/bin/python -m meteorscan --source rtl --headless \
    --adsb --station 50.1234,8.5678,150
```

Gelesen wird `aircraft.json` von dump1090, readsb oder tar1090 - per URL oder
aus einer Datei. Die Datei-Variante ist nicht nur zum Testen da: ein
Mitschnitt laesst sich spaeter erneut gegen die Ereignisse halten. Es wird nur
die Standardbibliothek benutzt, kein zusaetzliches Paket.

Vier Dinge, die dabei zaehlen:

- **Der eigene Standort ist Pflicht.** Ohne ihn steht die halbe Geometrie
  nicht fest; der Start bricht mit einer klaren Meldung ab.
- **Der Funkhorizont reicht weiter als der geometrische.** Durch Refraktion
  rechnet man ueblich mit dem 4/3-fachen Erdradius, was den Horizont um rund
  15 Prozent hinausschiebt - fuer ein Verkehrsflugzeug in 10 km Hoehe etwa
  -0.5 Grad Hoehenwinkel. Ohne diesen Zuschlag werden Flugzeuge knapp hinter
  dem Horizont verworfen und ihre Echos landen in der Meteorstatistik. Im
  Test macht das den Unterschied zwischen "unsichtbar" und -137 Hz.
- **Alte Positionen werden nicht fortgeschrieben.** Ein Flugzeug legt in einer
  Minute 15 km zurueck; laenger extrapoliert ist die gerechnete Frequenz
  wertlos und erzeugt Falschzuordnungen.
- **Verglichen wird der ganze Verlauf**, nicht nur die Frequenz zum Zeitpunkt
  der Spitze: das Flugzeug wandert waehrend des Ereignisses weiter, und dieser
  Gang muss zum beobachteten Hub passen.

Geprueft ist das gegen analytisch bekannte Faelle: senkrechter Steigflug mit
100 m/s ueber einem Standort mit Sender und Empfaenger am selben Ort ergibt
exakt -2v/lambda = -95.4 Hz, ein waagerechter Ueberflug genau darueber exakt
null, und ein Flug entlang der Verbindungslinie Sender-Empfaenger ergibt
unabhaengig von der Geschwindigkeit null - die bekannte Eigenheit bistatischer
Anordnungen.

Am echten Empfaenger ist der Abgleich noch nicht erprobt; dafuer fehlt bisher
ein laufendes dump1090.

## Oszillator kalibrieren

Bei 143 MHz sind 1 ppm rund 143 Hz - mehr als das halbe Anzeigefenster. Ein
unkalibrierter Empfaenger misst den Meteordoppler also systematisch falsch,
und der Traeger wandert waehrend des Warmlaufens sichtbar durchs Bild.

Mit ADS-B gibt es endlich eine Referenz: fuer ein bekanntes Flugzeug ist die
Frequenzverschiebung ausrechenbar, und die Differenz zur gemessenen Frequenz
ist der eigene Fehler.

    beobachtet = gerechnet - Fehler    =>    Fehler = gerechnet - beobachtet

```bash
.venv/bin/python -m meteorscan --source rtl --headless \
    --adsb --station 50.1234,8.5678,150 --calibrate
```

Am Ende steht dann etwa `Oszillatorfehler +137.4 Hz (+0.961 ppm), Streuung
2.4 Hz, aus 23 Flugzeugechos` - und der Vorschlag, kuenftig mit
`--lo-offset 137.4` zu starten. Mit `--calibrate-apply` wird der Wert
angewandt, sobald er belastbar ist; der Mischer laeuft dabei
phasenkontinuierlich weiter, es entsteht also kein Sprung.

Warum `--lo-offset` und nicht `--ppm`: `ppm` gibt der Stick selbst aus, mit
seiner eigenen Vorzeichenkonvention. `lo_offset` wirkt rein rechnerisch im
DDC, und dessen Vorzeichen ist gemessen - der Selbsttest schickt einen Ton mit
kuenstlich verstimmtem Oszillator durch die Kette und prueft, dass die
Korrektur ihn wieder an die richtige Stelle setzt.

Geschaetzt wird ueber den **Median**: eine einzelne Fehlzuordnung oder ein
Echo, dessen Spitze nicht auf der Traegerlinie liegt, verschiebt ihn nicht.
Die ausgewiesene Streuung sagt, wie belastbar der Wert ist.

## Ueberwachung des Datenstroms

Ein RTL-SDR kann mitten im Betrieb aufhoeren zu liefern, ohne dass irgendetwas
einen Fehler meldet: der Prozess lebt, die USB-Transfers stehen einfach. In
einem 20-Minuten-Messlauf versiegte der Strom nach 7.5 Minuten - und der
Scanner lief 12.5 Minuten weiter, mit null verworfenen Bloecken und ohne eine
einzige Warnung. Fuer einen Lauf ueber Nacht ist das der schlimmste denkbare
Fehlerfall: am Morgen ist die Datei leer und niemand weiss, seit wann.

Am Stick gemessen, zweimal zwanzig Minuten:

| | ohne Watchdog | mit Watchdog | mit Watchdog und gutem Kabel |
| --- | --- | --- | --- |
| Aussetzer | 1 (toedlich) | 10 (aufgefangen) | 0 |
| Datenausbeute | 38 % | 91 % | 100 % |

Der Watchdog prueft deshalb das Alter des letzten Blocks. Bleibt er
`stall_timeout` Sekunden aus, wird das gemeldet (Statuszeile der GUI,
Konsole im Headless-Betrieb) und die Quelle neu gestartet - mit wachsender
Wartezeit, damit ein wirklich totes Geraet nicht im Sekundentakt
angesprochen wird.

## Details, die nicht offensichtlich sind

- **Abstimmung 2 kHz neben dem Nutzsignal.** Der DC-Spike des RTL-SDR liegt
  sonst genau auf dem Traeger. Der DDC schiebt das Signal danach exakt auf
  0 Hz.
- **Zustandsbehaftete Filter.** Mischer und Dezimator setzen ueber
  Blockgrenzen hinweg nahtlos fort. Ohne das erzeugen die Einschwinger
  periodische Streifen im Wasserfall, die schwache Pings zudecken. Der
  Selbsttest prueft genau das.
- **Sampleuhr statt Systemuhr.** Die Zeitachse zaehlt Samples; nur wenn
  Bloecke verloren gehen, wird auf die Systemzeit nachgezogen.
- **`rtl_sdr` per Subprozess statt `pyrtlsdr`.** Die Python-Bindings scheitern
  mit dem Homebrew-`librtlsdr` schon beim Import (`rtlsdr_set_dithering`
  existiert nur im rtl-sdr-blog-Fork).
- **Aussetzer koennen am Kabel liegen.** Zehn Aussetzer in zwanzig Minuten
  verschwanden restlos, nachdem das USB-Kabel getauscht wurde: 12076 statt
  10969 Bloecke, null Neustarts - und der Noise Floor sank nebenbei von
  -88.3 auf -90.0 dB. Ein schlechtes Kabel kostet also nicht nur Daten,
  sondern auch Empfindlichkeit. Bevor man die Software verdaechtigt: Kabel und
  Port tauschen.
- **Ein stehender Empfaenger meldet keinen Fehler.** Er liefert einfach
  nichts mehr. Wer nur auf Ausnahmen und verworfene Bloecke schaut, merkt es
  nie - beides bleibt sauber. Nur das Alter des letzten Blocks verraet es.
- **Ein Schreibfehler darf den Scanner nicht mitreissen.** Laeuft die Platte
  voll, faengt der Archiv-Thread das ab, meldet es und gibt nach fuenf
  Fehlversuchen das Archiv auf - der Scanner detektiert weiter. Vorher starb
  der Thread still und niemand haette gemerkt, dass nichts mehr geschrieben
  wird.
- **rtl_sdr braucht einen geordneten Abgang.** SIGINT und mehrere Sekunden
  Geduld, SIGKILL nur als letztes Mittel. Ein Hardkill mitten in laufenden
  USB-Transfers laesst den Stick in einem Zustand zurueck, in dem der Tuner
  nicht mehr auf dem I2C-Bus antwortet: das Geraet streamt dann weiter mit
  voller Datenrate, aber das Band ist leer. Symptome sind
  `r82xx_write: i2c wr failed` und eine Geraetekennung, die von
  `RTLSDRBlog, Blog V4` auf leer zurueckfaellt. Hilft nur Aus- und Einstecken.
- **Beenden heisst: erst den Subprozess toeten.** Der Lesethread haengt im
  blockierenden `readinto`. Wer nur ein Stop-Flag setzt und auf den Thread
  wartet, laesst `rtl_sdr` weiterlaufen - der Stick bleibt belegt und der
  naechste Start bekommt kein Geraet mehr.
- **Oszillatorfehler.** 1 ppm sind bei 143 MHz rund 143 Hz - mehr als das
  halbe Anzeigefenster. Ohne TCXO wandert der Traeger sichtbar durchs Bild,
  waehrend der Stick warm wird.

## Simulator

Der Generator erzeugt Basisbandsignale so, wie sie nach dem DDC aussehen:
Underdense-Pings (kurz, exponentieller Abfall), Overdense-Echos (Sekunden bis
Minuten, mit Fading), Head-Echoes (steiler Doppler-Sweep) und
Flugzeugreflexionen (glatte S-Kurve durch die Nulldopplerlage). Alle
SNR-Angaben beziehen sich auf 1 Hz Rauschbandbreite.

```bash
.venv/bin/python -m meteorscan --meteor-rate 60
```

**Simulator-Laeufe bleiben getrennt.** Ohne ausdrueckliches `--events` schreibt
der Simulator seine Ereignisse nach `events-sim/` und, falls das Archiv
eingeschaltet ist, nach `archive-sim/`, nie in die echten Verzeichnisse.
Frueher nahm er die Vorgabe `events/`, und am 12.12.2026 standen so zwei
kuenstliche Meteore in der echten Datenbank. Erkennbar waren sie nur noch an
`source = "sim"` in ihrer `meta.json`. `--daily`, `--stats` und `--serve`
lesen weiterhin `events/`.

## Naechste Schritte

1. ADS-B-Abgleich und Kalibrierung gegen ein laufendes dump1090 erproben
2. Raten in der Auswertung auf die Abdeckung normieren, nicht nur ausweisen

## Bekannte Grenzen

- Die Einordnung nach Art ist eine Heuristik aus Dauer und Doppler-Rate.
- Der Stoerlinien-Filter ist auf realistische Raten ausgelegt. Ab etwa
  20 Meteoren pro Minute - dem Zehnfachen eines starken Schauers - faengt er
  an, echte Ereignisse zu verwerfen; dann `repeat_min` hochsetzen.
- Nach dem Start bleibt der Detektor 8 Sekunden stumm, bis die
  Noise-Floor-Schaetzung belastbar ist. Das gilt auch je Archivdatei bei der
  Neuauswertung.
- Der Noise Floor ist in dBFS und ohne Kalibrierung nicht in dBm umzurechnen.
  Ein Sprung nach einem Wechsel von Verstaerkung, FFT-Laenge oder Antenne ist
  keine Aussage ueber die Stoerlage - die Verstaerkung wird deshalb
  mitgeschrieben und ein Wechsel im Diagramm markiert, die uebrigen beiden
  nicht.

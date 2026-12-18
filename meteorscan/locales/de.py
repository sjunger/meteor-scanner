"""German catalogue: English text in the code -> German text on screen."""

TEXTS: dict[str, str] = {
    "started":
        "gestartet",
    "all":
        "alle",
    "done":
        "fertig",
    "ERROR":
        "FEHLER",
    "bottom":
        "unten",
    "top":
        "oben",
    "Underdense":
        "Underdense",
    "Overdense":
        "Overdense",
    "invalid day":
        "ungueltiger Tag",
    "already running ({running})":
        "laeuft schon ({running})",
    "<p class=\"lb-hint\">Click an image for the large view &ndash; browse "
    "there with &lsaquo; &rsaquo; or the arrow keys, close with X or Esc. "
    "The icons show the metadata, play the recording, download it as WAV "
    "and download the image.</p>":
        "<p class=\"lb-hint\">Bild anklicken für die Großansicht &ndash; "
        "dort blättern mit &lsaquo; &rsaquo; oder den Pfeiltasten, "
        "schließen mit X oder Esc. Die Symbole zeigen die Metadaten, "
        "spielen die Aufnahme ab, laden sie als WAV herunter und laden das "
        "Bild herunter.</p>",
    "<p class=\"note\">No events yet.</p>":
        "<p class=\"note\">Noch keine Ereignisse.</p>",
    "Unreadable date '{raw}' - using {default:%Y-%m-%d} instead.":
        "Unlesbares Datum '{raw}' - stattdessen {default:%d.%m.%Y}.",
    "Unreadable hour '{raw}' - using the whole day instead.":
        "Unlesbare Stunde '{raw}' - stattdessen der ganze Tag.",
    "End before start - showing {h0:02d}:00 to {h1:02d}:00. For a night, "
    "pick the following day as \"to\".":
        "Ende vor Anfang - gezeigt {h0:02d} bis {h1:02d} Uhr. Für eine "
        "Nacht bei \"bis\" den Folgetag wählen.",
    "Start and end are the same - showing {h0:02d}:00 to {h1:02d}:00.":
        "Anfang und Ende gleich - gezeigt {h0:02d} bis {h1:02d} Uhr.",
    "At most {MAX_DAYS} days at once - showing from {first:%Y-%m-%d}.":
        "Hoechstens {MAX_DAYS} Tage auf einmal - gezeigt ab "
        "{first:%d.%m.%Y}.",
    "Days":
        "Tage",
    "Statistics":
        "Statistik",
    "Reports":
        "Berichte",
    "<footer>Meteor-Scanner web interface &middot; read-only, reception runs "
    "independently of it &middot; all times UTC</footer>":
        "<footer>Meteor-Scanner-Weboberfläche &middot; liest nur, der Empfang "
        "läuft unabhängig davon &middot; alle Zeiten UTC</footer>",
    "receiving":
        "empfängt",
    "stopped":
        "steht",
    "Archive written <span data-k=\"archive.age\">{age:.0f}</span> s ago":
        "Archiv vor <span data-k=\"archive.age\">{age:.0f}</span> s "
        "geschrieben",
    "no archive":
        "kein Archiv",
    "Meteors, last 24 h":
        "Meteore, letzte 24 h",
    "since <span data-k=\"since_24h\">{since_24h}</span> UTC":
        "seit <span data-k=\"since_24h\">{since_24h}</span> UTC",
    "Meteors, last hour":
        "Meteore, letzte Stunde",
    "since <span data-k=\"since_1h\">{x}</span> UTC":
        "seit <span data-k=\"since_1h\">{x}</span> UTC",
    "Mean of minute <span data-k=\"noise.minute\">{minute}</span> UTC":
        "Mittel der Minute <span data-k=\"noise.minute\">{minute}</span> UTC",
    "source restarts since the scanner started":
        "Neustarts der Quelle seit Scannerstart",
    "<h2>Meteors per hour, last 24 hours</h2><figure><div "
    "class=\"bars\">{bars}</div><figcaption>Hours in UTC, from {x} {x2}:00 "
    "to the current hour (right, highlighted). The daily report shows the "
    "course of the day with observing time.</figcaption></figure>":
        "<h2>Meteore je Stunde, letzte 24 Stunden</h2><figure><div "
        "class=\"bars\">{bars}</div><figcaption>Stunden in UTC, von {x} "
        "{x2}:00 bis zur laufenden Stunde (rechts, hervorgehoben). Den "
        "Tagesverlauf mit Messzeit zeigt der "
        "Tagesbericht.</figcaption></figure>",
    "the {recent} latest":
        "die {recent} neuesten",
    "<h2>Meteors of the last 24 hours</h2><p class=\"note\">Since "
    "{since_24h} UTC, {shown}, latest first. Older days under <a "
    "href=\"/days\">Days</a>.</p>":
        "<h2>Meteore der letzten 24 Stunden</h2><p class=\"note\">Seit "
        "{since_24h} UTC, {shown}, neueste zuerst. Ältere Tage unter <a "
        "href=\"/days\">Tage</a>.</p>",
    "<h2>Last 24 hours</h2>":
        "<h2>Letzte 24 Stunden</h2>",
    "No meteor since {since_24h} UTC.":
        "Kein Meteor seit {since_24h} UTC.",
    " The last one was on <a href=\"/day/{x}\">{x2}</a> at {x3} UTC (#{id}).":
        " Der letzte war am <a href=\"/day/{x}\">{x2}</a> um {x3} UTC "
        "(#{id}).",
    " Older days under <a href=\"/days\">Days</a>.":
        " Ältere Tage unter <a href=\"/days\">Tage</a>.",
    "Log since the scanner started ":
        "Protokoll seit Scannerstart ",
    "Log since the last start":
        "Protokoll seit dem letzten Start",
    "As of <span data-k=\"utc\">{utc}</span> UTC":
        "Stand <span data-k=\"utc\">{utc}</span> UTC",
    "<h2>Days with events</h2><div class=\"panel\"><table><thead><tr><th>Day "
    "(UTC)</th><th>Meteors</th><th>rejected</th><th>Daily "
    "report</th></tr></thead><tbody>":
        "<h2>Tage mit Ereignissen</h2><div "
        "class=\"panel\"><table><thead><tr><th>Tag "
        "(UTC)</th><th>Meteore</th><th>aussortiert</th><th>Tagesbericht</th></tr></thead><tbody>",
    "<a href=\"/file/{self}\"{NEW_TAB}>open</a>":
        "<a href=\"/file/{self}\"{NEW_TAB}>öffnen</a>",
    "{rows} days":
        "{rows} Tage",
    "Meteors":
        "Meteore",
    "Strongest echo":
        "Stärkstes Echo",
    "Rejected":
        "Aussortiert",
    "<p class=\"note\">Daily report: <a "
    "href=\"/file/{self}\"{NEW_TAB}>{rep}</a></p>":
        "<p class=\"note\">Tagesbericht: <a "
        "href=\"/file/{self}\"{NEW_TAB}>{rep}</a></p>",
    "<h2>Meteors</h2>":
        "<h2>Meteore</h2>",
    "<h2>Rejected</h2><details class=\"panel\"><summary>{rejected} events "
    "that are not meteors &ndash; "
    "show</summary><table><thead><tr><th>No.</th><th>UTC</th><th>Class</th><th>SNR</th><th>Duration</th><th>Frequency</th><th>Drift</th></tr></thead><tbody>":
        "<h2>Aussortiert</h2><details class=\"panel\"><summary>{rejected} "
        "Ereignisse, die keine Meteore sind &ndash; "
        "anzeigen</summary><table><thead><tr><th>Nr.</th><th>UTC</th><th>Klasse</th><th>SNR</th><th>Dauer</th><th>Frequenz</th><th>Drift</th></tr></thead><tbody>",
    "Day":
        "Tag",
    "<h2>New report</h2><div class=\"panel\" style=\"padding-bottom:14px\">":
        "<h2>Neuer Bericht</h2><div class=\"panel\" "
        "style=\"padding-bottom:14px\">",
    "<form class=\"make\" method=\"post\" action=\"/reports\"><button "
    "class=\"main\" name=\"day\" value=\"today\">today</button><button "
    "name=\"day\" value=\"yesterday\">yesterday</button><input name=\"day\" "
    "placeholder=\"YYYY-MM-DD\"><button>create</button></form>":
        "<form class=\"make\" method=\"post\" action=\"/reports\"><button "
        "class=\"main\" name=\"day\" value=\"today\">heute</button><button "
        "name=\"day\" value=\"yesterday\">gestern</button><input name=\"day\" "
        "placeholder=\"JJJJ-MM-TT\"><button>erzeugen</button></form>",
    "<p class=\"note\">Report for {running} is being created (for "
    "{since:.0f} s) &ndash; reload the page later.</p>":
        "<p class=\"note\">Bericht für {running} wird erzeugt (seit "
        "{since:.0f} s) &ndash; Seite später neu laden.</p>",
    "<p class=\"note\">Last run {tag}: {x} after {seconds:.0f} s &middot; ":
        "<p class=\"note\">Zuletzt {tag}: {x} nach {seconds:.0f} s &middot; ",
    "Previous day automatically from {daily_at} UTC":
        "Vortag automatisch ab {daily_at} UTC",
    "today every {report_every:g} min":
        "heute alle {report_every:g} min",
    "On request only":
        "Nur auf Knopfdruck",
    ". Runs at low priority next to reception; a full day takes about a "
    "minute.</p></div>":
        ". Läuft mit niedriger Priorität neben dem Empfang; ein voller Tag "
        "braucht etwa eine Minute.</p></div>",
    "<h2>Existing reports</h2><div "
    "class=\"panel\"><table><thead><tr><th>Report</th><th>Size</th><th>created</th></tr></thead><tbody>":
        "<h2>Vorhandene Berichte</h2><div "
        "class=\"panel\"><table><thead><tr><th>Bericht</th><th>Größe</th><th>erzeugt</th></tr></thead><tbody>",
    "{items} reports":
        "{items} Berichte",
    "<h2>Rejected</h2>":
        "<h2>Aussortiert</h2>",
    "<p class=\"note\">Rejected events are recorded only since the scanner "
    "runs the new version - it creates the table <code>rejected</code> at "
    "its next start. Until then it drops aircraft, interfering carriers "
    "and broadband interference without noting them anywhere.</p>":
        "<p class=\"note\">Aussortiertes wird erst erfasst, seit der Scanner "
        "mit dem neuen Stand läuft - die Tabelle <code>rejected</code> "
        "legt er beim nächsten Start an. Bis dahin verwirft er Flugzeuge, "
        "Störträger und Breitbandstörungen, ohne sie irgendwo "
        "festzuhalten.</p>",
    " Recorded since {datetime} UTC.":
        " Erfasst seit {datetime} UTC.",
    "<p class=\"note\">Nothing was rejected in this period.{since}</p>":
        "<p class=\"note\">In diesem Zeitraum wurde nichts "
        "aussortiert.{since}</p>",
    "<b>{utc} rejected</b> {chips}<br>Top: per hour by class. Bottom left: "
    "summed over the time of day (aircraft follow the flight schedule). "
    "Bottom right: duration against SNR with the meteors faint behind - "
    "this shows where the classifier decides narrowly. Only key figures "
    "are recorded, no image and no sound. What stays below the trigger "
    "threshold of 13 dB never becomes an event and does not appear here "
    "either.{since} <a href=\"/statistics/rejected.csv?{q}\" "
    "download=\"meteor_rejected_{stem}.csv\">CSV</a>":
        "<b>{utc} aussortiert</b> {chips}<br>Oben je Stunde nach Klasse, "
        "links unten summiert über die Tageszeit (Flugzeuge folgen dem "
        "Flugplan), rechts unten Dauer gegen SNR mit den Meteoren blass "
        "dahinter - dort sieht man, wo der Klassifikator knapp "
        "entscheidet. Erfasst werden nur Kennzahlen, kein Bild und kein "
        "Ton. Was unter der Auslöseschwelle von 13 dB bleibt, wird gar "
        "nicht erst ein Ereignis und steht auch hier nicht.{since} <a "
        "href=\"/statistics/rejected.csv?{q}\" "
        "download=\"meteor_rejected_{stem}.csv\">CSV</a>",
    "<h2>Year comparison</h2>":
        "<h2>Jahresvergleich</h2>",
    "<p class=\"note\">The comparison needs a period of at most "
    "{MAX_COMPARE} days.</p>":
        "<p class=\"note\">Der Vergleich braucht einen Zeitraum von "
        "höchstens {MAX_COMPARE} Tagen.</p>",
    "<p class=\"note\">The same calendar period is so far available from ":
        "<p class=\"note\">Derselbe Kalenderzeitraum liegt bisher nur aus ",
    "no year":
        "keinem Jahr",
    " only. As soon as a second year has it, the years are overlaid "
    "here.</p>":
        " vor. Sobald es ihn aus einem zweiten Jahr gibt, stehen die Jahre "
        "hier übereinander.</p>",
    "Year comparison":
        "Jahresvergleich",
    "The same calendar period from {years} years ({x}), the latest in the "
    "accent color. Up to three days hourly rates, above that daily rates, "
    "always meteors divided by observing time; days with less than one "
    "hour of observing time stay empty.":
        "Derselbe Kalenderzeitraum aus {years} Jahren ({x}), das jüngste "
        "im Akzent. Bis drei Tage Stundenraten, darüber Tagesraten, immer "
        "Meteore durch Messzeit; Tage unter einer Stunde Messzeit bleiben "
        "leer.",
    "<h2>RMOB monthly file</h2><p class=\"note\">{links}<br>Days as rows, 24 "
    "hours as columns, separated by semicolons, always the full month - "
    "the same file as <code>--report</code> on the command line. Hours "
    "without observation appear as 0. rmob.org does not publish a format "
    "specification: <b>please check against the current RMOB requirements "
    "before submitting.</b></p>":
        "<h2>RMOB-Monatsdatei</h2><p class=\"note\">{links}<br>Tage als "
        "Zeilen, 24 Stunden als Spalten, Semikolon als Trenner, immer der "
        "volle Monat - dieselbe Datei wie <code>--report</code> auf der "
        "Kommandozeile. Nicht beobachtete Stunden stehen darin als 0. "
        "rmob.org veröffentlicht keine Formatspezifikation: <b>vor einer "
        "Einreichung bitte gegen die aktuellen Anforderungen des RMOB "
        "prüfen.</b></p>",
    "Today":
        "Heute",
    "7 days":
        "7 Tage",
    "30 days":
        "30 Tage",
    "This month":
        "Dieser Monat",
    "All":
        "Alles",
    "<form class=\"make\" method=\"get\" action=\"/statistics\"><label>from "
    "<input type=\"date\" name=\"start\" value=\"{first}\">{x}</label><label>to "
    "<input type=\"date\" name=\"end\" "
    "value=\"{last}\">{x2}</label><label>UTC</label><button class=\"main\" "
    "type=\"submit\">Show</button><span class=\"quick\">{x3}</span></form>":
        "<form class=\"make\" method=\"get\" action=\"/statistics\"><label>von "
        "<input type=\"date\" name=\"start\" "
        "value=\"{first}\">{x}</label><label>bis <input type=\"date\" "
        "name=\"end\" value=\"{last}\">{x2}</label><label>UTC</label><button "
        "class=\"main\" type=\"submit\">Anzeigen</button><span "
        "class=\"quick\">{x3}</span></form>",
    "Time from":
        "Uhrzeit von",
    "Time to":
        "Uhrzeit bis",
    "{x:%Y-%m-%d}, {h:02d}–{x2:02d} h UTC":
        "{x:%d.%m.%Y}, {h:02d}–{x2:02d} Uhr UTC",
    "Observing time":
        "Messzeit",
    "on {observed_days} of {days} days":
        "an {observed_days} von {days} Tagen",
    "Mean rate":
        "Mittlere Rate",
    "meteors divided by observing time":
        "Meteore durch Messzeit",
    "Busiest hour":
        "Stärkste Stunde",
    "<h2>{title}</h2><figure><a href=\"{src}\"{NEW_TAB}><img src=\"{src}\" "
    "alt=\"{title}\"></a><figcaption>{caption} <a class=\"dl\" "
    "href=\"{src}&amp;dl=1\" download=\"meteor_{name}_{stem}.png\">Download "
    "PNG</a></figcaption></figure>":
        "<h2>{title}</h2><figure><a href=\"{src}\"{NEW_TAB}><img src=\"{src}\" "
        "alt=\"{title}\"></a><figcaption>{caption} <a class=\"dl\" "
        "href=\"{src}&amp;dl=1\" download=\"meteor_{name}_{stem}.png\">PNG "
        "herunterladen</a></figcaption></figure>",
    "<p class=\"note\">In this period there was neither observation nor a "
    "meteor.</p>":
        "<p class=\"note\">In diesem Zeitraum wurde weder beobachtet noch "
        "ein Meteor gezählt.</p>",
    "Timeline":
        "Verlauf",
    "One bar per hour, stacked by class, as counted. Gray: not observed "
    "(less than {x} % of the hour in the archive).":
        "Jede Stunde ein Balken, gestapelt nach Klasse, so wie gezählt. "
        "Grau: nicht beobachtet (weniger als {x} % der Stunde im Archiv).",
    "Days overlaid":
        "Tage übereinander",
    "One line per observed day over the time of day, scaled to the full "
    "hour. The thick line is the mean: all meteors of an hour divided by "
    "the total observing time of that hour.":
        "Eine Linie je beobachtetem Tag über der Tageszeit, auf die volle "
        "Stunde hochgerechnet. Die dicke Linie ist das Mittel: alle "
        "Meteore einer Stunde durch die gesamte Messzeit dieser Stunde.",
    "Colorgramme":
        "Colorgramm",
    "Days vertically, hours horizontally, color = meteors counted. Gray: "
    "not observed":
        "Tage senkrecht, Stunden waagerecht, Farbe = gezählte Meteore. "
        "Grau: nicht beobachtet",
    " or outside the selected time.":
        " oder außerhalb der gewählten Uhrzeit.",
    "Distributions":
        "Verteilungen",
    "SNR, duration and peak frequency (the Doppler shift against the "
    "beacon) as histograms, stacked by class, with median; bottom right "
    "duration against SNR, one circle per meteor. Duration counts in whole "
    "spectrogram rows (about 0.085 s), each bar is one row; everything "
    "above 2.5 s is collected in the last bar.":
        "SNR, Dauer und Spitzenfrequenz (der Dopplerversatz gegen die "
        "Bake) als Histogramm, nach Klasse gestapelt, mit Median; rechts "
        "unten Dauer gegen SNR, je Meteor ein Kreis. Die Dauer zählt in "
        "ganzen Spektrogrammzeilen (rund 0,085 s), jeder Balken ist eine "
        "Zeile; alles über 2,5 s steht gesammelt im letzten Balken.",
    "SNR and duration over time":
        "SNR und Dauer über die Zeit",
    "Top: the SNR, bottom: the duration (logarithmic). The orange line is "
    "the median per time bin, the band around it the middle half of the "
    "meteors; both only from 5 meteors per bin. The dots are the "
    "individual meteors. When line and band rise, stronger and longer "
    "echoes are coming in, as during a shower; when they lie flat at the "
    "very bottom, there are almost only weak, short echoes just above the "
    "threshold.":
        "Oben das SNR, unten die Dauer (logarithmisch). Die orange Linie "
        "ist der Median je Zeitabschnitt, das Band darum die mittlere "
        "Hälfte der Meteore; beides erst ab 5 Meteoren im Abschnitt. Die "
        "Punkte sind die einzelnen Meteore. Steigen Linie und Band, kommen "
        "hellere und längere Echos, wie bei einem Schauer; liegen sie "
        "flach ganz unten, sind es fast nur schwache, kurze Echos knapp "
        "über der Schwelle.",
    "Top: the noise floor per minute with the span from the quietest to "
    "the loudest row, below it the impulses per minute; from two days on "
    "also the grid of days &times; hours and the diurnal curve. A drop in "
    "the meteor rate with a high noise floor or many impulses at the same "
    "time comes from the receiver, not from the sky.":
        "Oben der Noise Floor je Minute mit der Spanne von der ruhigsten "
        "bis zur lautesten Zeile, darunter die Impulse je Minute; ab zwei "
        "Tagen dazu das Raster Tage &times; Stunden und der Tagesgang. Ein "
        "Einbruch der Meteorrate bei gleichzeitig hohem Noise Floor oder "
        "vielen Impulsen liegt am Empfänger, nicht am Himmel.",
    "<h2>Noise Floor</h2><p class=\"note\">No noise series is stored for "
    "this period.</p>":
        "<h2>Noise Floor</h2><p class=\"note\">Für diesen Zeitraum ist keine "
        "Rauschreihe gespeichert.</p>",
    "<p class=\"note\">The numbers behind the charts: <a "
    "href=\"/statistics/hours.csv?{q}\" "
    "download=\"meteor_hours_{stem}.csv\">per hour</a> (class, observing "
    "time, scaled rate) and <a href=\"/statistics/events.csv?{q}\" "
    "download=\"meteor_events_{stem}.csv\">per meteor</a> (time, class, "
    "SNR, duration, frequency, drift, bandwidth), each as CSV.</p>":
        "<p class=\"note\">Die Zahlen hinter den Diagrammen: <a "
        "href=\"/statistics/hours.csv?{q}\" "
        "download=\"meteor_hours_{stem}.csv\">je Stunde</a> (Klasse, "
        "Messzeit, hochgerechnete Rate) und <a "
        "href=\"/statistics/events.csv?{q}\" "
        "download=\"meteor_events_{stem}.csv\">je Meteor</a> (Zeit, "
        "Klasse, SNR, Dauer, Frequenz, Drift, Bandbreite), jeweils als "
        "CSV.</p>",
    "home network only":
        "nur aus dem Heimnetz",
    "Database not readable right now: {exc}":
        "Datenbank gerade nicht lesbar: {exc}",
    "foreign origin":
        "fremde Herkunft",
    "not observed":
        "nicht beobachtet",
    "Meteors per hour":
        "Meteore je Stunde",
    "Meteors per hour of observation":
        "Meteore je Beobachtungsstunde",
    "Meteors per hour, {r} – {bottom} meteors in {hours_observed:.1f} h of "
    "observation":
        "Meteore je Stunde, {r} – {bottom} Meteore in {hours_observed:.1f} "
        "h Messzeit",
    "Mean (normalized to observing time)":
        "Mittel (auf Messzeit normiert)",
    "Hour (UTC)":
        "Stunde (UTC)",
    "Meteors per hour (scaled)":
        "Meteore je Stunde (hochgerechnet)",
    "Diurnal curve, {seen} days overlaid, {r}":
        "Tagesgang, {seen} Tage übereinander, {r}",
    "Colorgramme {r} – {total} meteors":
        "Colorgramm {r} – {total} Meteore",
    "Duration (s)":
        "Dauer (s)",
    "over {DURATION_LIMIT:g}":
        "über {DURATION_LIMIT:g}",
    "Peak frequency (Hz, Doppler)":
        "Spitzenfrequenz (Hz, Doppler)",
    "Distributions, {span} – {snr} meteors":
        "Verteilungen, {span} – {snr} Meteore",
    "Noise Floor, {span} – {hours:.1f} h measured":
        "Noise Floor, {span} – {hours:.1f} h gemessen",
    "{year} ({total} meteors, {hours_observed:.0f} h)":
        "{year} ({total} Meteore, {hours_observed:.0f} h)",
    "Meteors per hour of observation":
        "Meteore je Stunde Messzeit",
    "Year comparison {span}":
        "Jahresvergleich {span}",
    "middle half":
        "mittlere Hälfte",
    "day":
        "Tag",
    "week":
        "Woche",
    "hour":
        "Stunde",
    "{width} hours":
        "{width} Stunden",
    "SNR and duration, {r} – {t} meteors, median per {step}":
        "SNR und Dauer, {r} – {t} Meteore, Median je {step}",
    "per hour":
        "je Stunde",
    "Rejected, {r} – {utc} events":
        "Aussortiert, {r} – {utc} Ereignisse",
    "Total per hour of day":
        "Summe je Tagesstunde",
    "scaled to the full hour":
        "hochgerechnet auf die volle Stunde",
    "Observed %":
        "Messzeit %",
    "Colorgramme {stem} - {total} meteors":
        "Colorgramm {stem} - {total} Meteore",
    "Event #{id} - {x:.1f} s x {x2:.0f} Hz from the archive, cropped to "
    "the event; height is the distance to the noise floor":
        "Ereignis #{id} - {x:.1f} s x {x2:.0f} Hz aus dem Archiv, auf das "
        "Ereignis zugeschnitten; Hoehe ist der Abstand zum Noise Floor",
    "Time (UTC)":
        "Zeit (UTC)",
    "Class":
        "Klasse",
    "Duration":
        "Dauer",
    "Peak frequency":
        "Spitzenfrequenz",
    "Doppler drift":
        "Doppler-Drift",
    "Bandwidth":
        "Bandbreite",
    "Rows":
        "Zeilen",
    "Frequency range":
        "Frequenzhub",
    "Aircraft":
        "Flugzeug",
    "Transmit frequency":
        "Sendefrequenz",
    "Tuning":
        "Abstimmung",
    "Baseband":
        "Basisband",
    " / hop {hop}":
        " / Sprung {hop}",
    "Source":
        "Quelle",
    "Folder":
        "Ordner",
    "<table><thead><tr><th>Class</th><th>Count</th><th>Share</th><th>SNR "
    "median</th><th>Duration median</th></tr></thead><tbody>":
        "<table><thead><tr><th>Klasse</th><th>Anzahl</th><th>Anteil</th><th>SNR "
        "Median</th><th>Dauer Median</th></tr></thead><tbody>",
    "<table><thead><tr><th>No.</th><th>UTC</th><th>Class</th><th>SNR</th><th>Duration</th><th>Frequency</th><th>Drift</th><th>Width</th></tr></thead><tbody>":
        "<table><thead><tr><th>Nr.</th><th>UTC</th><th>Klasse</th><th>SNR</th><th>Dauer</th><th>Frequenz</th><th>Drift</th><th>Breite</th></tr></thead><tbody>",
    "<p class=\"note\">{x} more events not listed.</p>":
        "<p class=\"note\">{x} weitere Ereignisse nicht aufgeführt.</p>",
    "{gaps:.1f} h without reception":
        "{gaps:.1f} h ohne Empfang",
    "per observed hour":
        "je beobachteter Stunde",
    "Most active hour":
        "Aktivste Stunde",
    "{x} meteors":
        "{x} Meteore",
    "{x:.1f} dB between the quietest and the loudest minute":
        "{x:.1f} dB zwischen der ruhigsten und der lautesten Minute",
    "<h1>Meteor-Scatter · Daily report<small>{day_label} (UTC)":
        "<h1>Meteor-Scatter · Tagesbericht<small>{day_label} (UTC)",
    "<p class=\"note\">This day contains events from <b>":
        "<p class=\"note\">Dieser Tag enthält Ereignisse von <b>",
    " and ":
        " und ",
    "</b>. All figures above count them together – rate, course of the day "
    "and class overview therefore say nothing about a single beacon. "
    "Separate reports need separate databases.</p>":
        "</b>. Alle Zahlen oben zählen sie zusammen – Rate, Tagesverlauf "
        "und Klassenübersicht sind damit keine Aussage über eine einzelne "
        "Bake. Getrennte Berichte brauchen getrennte Datenbanken.</p>",
    "<p class=\"note\">Without an archive the observing time is only "
    "estimated: it assumes uninterrupted reception between the first and "
    "the last event. With <code>--report-archive</code> it is measured.</p>":
        "<p class=\"note\">Ohne Archiv ist die Messzeit nur geschätzt: sie "
        "unterstellt durchgehenden Empfang zwischen dem ersten und dem "
        "letzten Ereignis. Mit <code>--report-archive</code> wird sie "
        "gemessen.</p>",
    "<h2>Course of the day</h2>":
        "<h2>Tagesverlauf</h2>",
    "Hourly counts":
        "Stundenverlauf",
    "<figcaption>Bars: meteors counted per hour by class. Below: the share "
    "of the hour during which the receiver was running – where it is "
    "missing, a low count is not a minimum of "
    "activity.</figcaption></figure>":
        "<figcaption>Balken: gezählte Meteore je Stunde nach Klasse. Unten "
        "der Anteil der Stunde, in dem der Empfänger gelaufen ist – wo er "
        "fehlt, ist eine niedrige Zählung kein "
        "Aktivitätsminimum.</figcaption></figure>",
    "Duration against SNR":
        "Dauer gegen SNR",
    "<h2>In context</h2>":
        "<h2>Einordnung</h2>",
    "<figcaption>The whole month, this day outlined in orange. Gray means: "
    "no receiver, not zero meteors.</figcaption></figure>":
        "<figcaption>Der ganze Monat, dieser Tag orange umrandet. Grau "
        "heißt: kein Empfänger, nicht null Meteore.</figcaption></figure>",
    "<figcaption>Duration against signal strength – what the day consists "
    "of.</figcaption></figure><div class=\"panel\">{report}<p "
    "class=\"note\">The classes come from a heuristic on duration, Doppler "
    "spread and Doppler rate. It separates short from long reliably, but "
    "does not get every single case right.</p></div></div>":
        "<figcaption>Dauer gegen Signalstärke – woraus der Tag "
        "besteht.</figcaption></figure><div class=\"panel\">{report}<p "
        "class=\"note\">Die Klassen kommen aus einer Heuristik über Dauer, "
        "Dopplerhub und Doppler-Rate. Sie trennt zuverlässig kurz von "
        "lang, nicht aber jeden Einzelfall richtig.</p></div></div>",
    "Noise floor of the day":
        "Noise Floor des Tages",
    "Top: the noise floor per minute, with the span between the quietest "
    "and the loudest waterfall row of the minute faint behind it – a wide "
    "band means a restless environment, a narrow one means that the "
    "receiver essentially hears itself. Bottom: the broadband impulses. A "
    "jump dates a change of the installation or the environment to the "
    "minute.":
        "Oben der Noise Floor je Minute, dahinter blass die Spanne "
        "zwischen der ruhigsten und der lautesten Wasserfallzeile der "
        "Minute – ein breites Band heißt unruhiges Umfeld, ein schmales "
        "heißt, dass der Empfänger im Wesentlichen sich selbst hört. Unten "
        "die Breitbandimpulse. Ein Sprung datiert eine Änderung an der "
        "Anlage oder im Umfeld auf die Minute genau.",
    " Conspicuous: ":
        " Auffällig: ",
    " – the strongest excess sits in the same bin again and again, which "
    "points to an interference line.":
        " – dort steht die stärkste Überhöhung immer wieder im selben Bin, "
        "das spricht für eine Störlinie.",
    "<figcaption>{caption} The figure is in dBFS and comparable only with "
    "itself – as long as gain, FFT length and antenna stay the "
    "same.</figcaption></figure>":
        "<figcaption>{caption} Die Angabe ist in dBFS und nur mit sich "
        "selbst vergleichbar – solange Verstärkung, FFT-Länge und Antenne "
        "gleich bleiben.</figcaption></figure>",
    "<h2>Recordings</h2>":
        "<h2>Aufnahmen</h2>",
    "{shots} of {total_shots} recordings – the strongest.":
        "{shots} der {total_shots} Aufnahmen – die stärksten.",
    "No image was found for {missing} events – either recording was off, "
    "or the folders are no longer where the database says.":
        "Zu {missing} Ereignissen wurde kein Bild gefunden – entweder lief "
        "die Aufzeichnung nicht, oder die Ordner liegen nicht mehr dort, "
        "wo sie in der Datenbank stehen.",
    "Click an image for the large view – browse there with ‹ › or the "
    "arrow keys, close with X or Esc.":
        "Bild anklicken für die Großansicht – dort blättern mit ‹ › oder "
        "den Pfeiltasten, schließen mit X oder Esc.",
    "The icons show the metadata, play the recording and download it (WAV, "
    "as embedded) and download the image (the embedded version, up to "
    "{image_width} px wide).":
        "Die Symbole zeigen die Metadaten, spielen die Aufnahme ab und "
        "laden sie herunter (WAV, wie eingebettet) und laden das Bild "
        "herunter (die eingebettete Fassung, bis {image_width} px breit).",
    "The sound is trimmed to the event and downsampled to {x} kHz.":
        "Der Ton ist auf das Ereignis beschnitten und auf {x} kHz "
        "heruntergetaktet.",
    "For {x} of the events shown there is no WAV file any more.":
        "Zu {x} der gezeigten Ereignisse liegt keine WAV-Datei mehr vor.",
    "from {x:.2f} s duration":
        "ab {x:.2f} s Dauer",
    "The cube on {spatial} events {x} downloads a spatial view – it is "
    "contained in the report but not displayed.":
        "Der Würfel bei {spatial} Ereignissen {x} lädt eine räumliche "
        "Ansicht herunter – sie steckt im Bericht, wird aber nicht "
        "angezeigt.",
    " or ":
        " oder ",
    "<h2>All events</h2>":
        "<h2>Alle Ereignisse</h2>",
    "%Y-%m-%d %H:%M UTC":
        "%d.%m.%Y %H:%M UTC",
    "<footer>Created {stamp} with Meteor-Scanner · {rows} events from {html}. "
    "The classification is a heuristic on duration, Doppler spread and "
    "Doppler rate; without ADS-B matching an \"aircraft\" is a guess, not a "
    "finding.</footer></div>":
        "<footer>Erzeugt {stamp} mit Meteor-Scanner · {rows} Ereignisse aus "
        "{html}. Die Klassifikation ist eine Heuristik aus Dauer, "
        "Dopplerhub und Doppler-Rate; ohne ADS-B-Abgleich ist ein "
        "„Flugzeug“ eine Vermutung, keine Feststellung.</footer></div>",
    "quietest to loudest row (10 % .. 90 %)":
        "ruhigste bis lauteste Zeile (10 % .. 90 %)",
    "Noise floor per minute":
        "Noise Floor je Minute",
    "Gain {before:.0f} -> {after:.0f} dB":
        "Verstaerkung {before:.0f} -> {after:.0f} dB",
    "Impulses\n"
    "per minute":
        "Impulse\n"
        "je Minute",
    "gray = not measured":
        "grau = nicht gemessen",
    "Diurnal curve":
        "Tagesgang",
    "gray = observed for less than {minutes:.0f} min":
        "grau = weniger als {minutes:.0f} min beobachtet",
    "gray = not observed":
        "grau = nicht beobachtet",
    "Colorgramme - {total} events ({x})":
        "Colorgramm - {total} Ereignisse ({x})",
    "Offset / Hz":
        "Ablage / Hz",
    "Time / s":
        "Zeit / s",
    "Level":
        "Pegel",
    "Offset from the carrier":
        "Ablage vom Traeger",
    "Offset from {x:.4f} MHz":
        "Ablage von {x:.4f} MHz",
    "Antenna to {h}":
        "Antenne auf {h}",
    "transmitter":
        "Sender",
    "True bearing from the station {lat:.3f} / {lon:.3f} to the "
    "transmitter.  The elevation applies to a scattering point halfway at "
    "{height_km:.0f} km altitude - that is where meteor trails reflect.":
        "Rechtweisender Kurs vom Standort {lat:.3f} / {lon:.3f} zum "
        "Sender.  Der Hoehenwinkel gilt fuer einen Streupunkt auf halber "
        "Strecke in {height_km:.0f} km Hoehe - dort reflektieren "
        "Meteorspuren.",
    "Auto level":
        "Auto-Pegel",
    "Level relative to the estimated noise floor":
        "Pegel relativ zum geschaetzten Noise Floor",
    "Colors":
        "Farben",
    "Time depth":
        "Zeittiefe",
    "Clear peak hold":
        "Peak-Hold loeschen",
    "No alert sound possible - ":
        "Kein Hinweiston moeglich - ",
    "Alert sound on: a ping for every detected event":
        "Hinweiston an: bei jedem erkannten Ereignis erklingt ein Ping",
    "Alert sound off":
        "Hinweiston aus",
    ".  It counts the same as \"Events\" in the status bar - so aircraft and "
    "interfering carriers as well.":
        ".  Gezaehlt wird dasselbe wie in der Statuszeile unter "
        "„Ereignisse“ - also auch Flugzeuge und Stoertraeger.",
    "Resume":
        "Weiter",
    "Noise {noise_db:6.1f} dB":
        "Rauschen {noise_db:6.1f} dB",
    "Load {x:4.0f} %":
        "Last {x:4.0f} %",
    "Blocks {blocks_in} (-{blocks_dropped})":
        "Bloecke {blocks_in} (-{blocks_dropped})",
    "Rows {frames_out} (-{frames_dropped})":
        "Zeilen {frames_out} (-{frames_dropped})",
    "Events {events_total} ({events_written} rec.)":
        "Ereignisse {events_total} ({events_written} aufgez.)",
    "ARCHIVE DISABLED (write error)":
        "ARCHIV ABGESCHALTET (Schreibfehler)",
    "ARCHIVE is losing data ({dropped} rows, {clipped_high} values, "
    "{errors} errors)":
        "ARCHIV verliert Daten ({dropped} Zeilen, {clipped_high} Werte, "
        "{errors} Fehler)",
    "NO DATA for {data_age:.0f} s":
        "KEINE DATEN seit {data_age:.0f} s",
    "Time relative to the start of the event [s]":
        "Zeit relativ zum Ereignisbeginn [s]",
    "Offset from {x:.4f} MHz [Hz]":
        "Ablage von {x:.4f} MHz [Hz]",
    "Offset [Hz]":
        "Ablage [Hz]",
    "Spectrum at the moment of the peak":
        "Spektrum im Augenblick der Spitze",
    "strongest noise outlier of this row ({rest:.1f} dB)":
        "staerkster Rauschausreisser dieser Zeile ({rest:.1f} dB)",
    "Show metadata":
        "Metadaten anzeigen",
    "Metadata":
        "Metadaten",
    "Play recording":
        "Aufnahme abspielen",
    "Play":
        "Abspielen",
    "Download recording":
        "Aufnahme herunterladen",
    "Download image":
        "Bild herunterladen",
    "Download":
        "Herunterladen",
    "Close":
        "Schließen",
    "Previous image":
        "Vorheriges Bild",
    "Next image":
        "Nächstes Bild",
    "Download spatial view (PNG)":
        "Räumliche Ansicht herunterladen (PNG)",
    "Spatial view":
        "Räumliche Ansicht",
    "Event number from events.db":
        "Ereignis-Nummer aus events.db",
    "Head echo":
        "Head-Echo",
    "Interfering carrier":
        "Störträger",
    "Broadband interference":
        "Breitbandstörung",
    "%Y-%m-%d":
        "%d.%m.%Y",
    "%d %b":
        "%d.%m.",
    "%Y-%m-%d %H:%M:%S":
        "%d.%m.%Y %H:%M:%S",
    "%Y-%m-%d %H:%M":
        "%d.%m.%Y %H:%M",
    "%d %b %y":
        "%d.%m.%y",
    "%d %b\n"
    "%H:%M":
        "%d.%m.\n"
        "%H:%M",
    "E":
        "O",
    "cropped to the event":
        "auf das Ereignis zugeschnitten",
    "time cropped to the event":
        "Zeit auf das Ereignis zugeschnitten",
    "band cropped to the event":
        "Band auf das Ereignis zugeschnitten",
    "fixed window":
        "festes Fenster",
    ", band set by hand around the event":
        ", Band von Hand um das Ereignis",
    "{shown:.1f} s x {x:.0f} Hz from the archive ({cut}), {times} rows x "
    "{freqs} bins; height is the distance to the noise floor":
        "{shown:.1f} s x {x:.0f} Hz aus dem Archiv ({cut}), {times} Zeilen "
        "x {freqs} Bins; Hoehe ist der Abstand zum Noise Floor",
    "Noise Floor {start:%Y-%m-%d} to {end:%Y-%m-%d}":
        "Noise Floor {start:%d.%m.%Y} bis {end:%d.%m.%Y}",
    "{name} {azimuth:.1f} deg ({compass}), {distance_km:.0f} km, "
    "scattering point {elevation:.0f} deg high":
        "{name} {azimuth:.1f} Grad ({compass}), {distance_km:.0f} km, "
        "Streupunkt {elevation:.0f} Grad hoch",
    "from {snr:.1f} dB":
        "ab {snr:.1f} dB",
    "Quadrantids":
        "Quadrantiden",
    "Eta Aquariids":
        "Eta-Aquariiden",
    "Southern Delta Aquariids":
        "Südliche Delta-Aquariiden",
    "Perseids":
        "Perseiden",
    "Orionids":
        "Orioniden",
    "Geminids":
        "Geminiden",
    "Ursids":
        "Ursiden",
    "The comparison needs the position of the station ([station] lat "
    "and lon).":
        "Der Vergleich braucht den Standort der Station ([station] lat "
        "und lon).",
    "The comparison with a shower needs a period of at most {days} "
    "days.":
        "Der Vergleich mit einem Meteorstrom braucht einen Zeitraum "
        "von höchstens {days} Tagen.",
    "None of the showers in the list was near its maximum while the "
    "station was observing.":
        "Keiner der Ströme aus der Liste war in der Messzeit nahe an "
        "seinem Maximum.",
    "The {name} were active, but telling them from the background "
    "takes at least {hours:.0f} h of observation and {meteors} "
    "meteors. A longer period with quiet days before or after helps "
    "most.":
        "Die {name} waren aktiv, aber um sie vom Hintergrund zu "
        "trennen, braucht es mindestens {hours:.0f} h Messzeit und "
        "{meteors} Meteore. Am meisten hilft ein längerer Zeitraum mit "
        "ruhigen Tagen davor oder danach.",
    "The radiant of the {name} yields no echoes at this station.":
        "Der Radiant der {name} liefert an dieser Station keine Echos.",
    "Counted":
        "Gezählt",
    "Model: background + {name}":
        "Modell: Hintergrund + {name}",
    "Background alone":
        "Nur Hintergrund",
    "{name}: {share:.0f} ± {error:.0f} of {total} meteors, {span}":
        "{name}: {share:.0f} ± {error:.0f} von {total} Meteoren, {span}",
    "Time of day, mean of the {days} days with the shower active":
        "Tageszeit, Mittel der {days} Tage mit aktivem Strom",
    "<h2>Meteor shower</h2>":
        "<h2>Meteorstrom</h2>",
    "Meteor shower":
        "Meteorstrom",
    "The counts fit the {name}: about <b>{share:.0f} &plusmn; "
    "{error:.0f} of {total} meteors</b> belong to them.":
        "Die Zählung passt zu den {name}: Etwa <b>{share:.0f} &plusmn; "
        "{error:.0f} von {total} Meteoren</b> gehören dazu.",
    "The {name} do not stand out from the background here; the line "
    "shows what the fit makes of them, not a detection.":
        "Die {name} heben sich hier nicht vom Hintergrund ab; die "
        "Linie zeigt, was die Anpassung daraus macht, keinen Nachweis.",
    " Blue: counted, scaled to the full hour. Orange: what is expected "
    "when the radiant stands where it does and a trail has to reflect "
    "the beacon towards the station; dashed: the background without "
    "the shower. Bottom: the same over the time of day, with the range "
    "of pure chance. Only the strengths are fitted; maximum, radiant "
    "and duration of the shower come from published lists. The "
    "antennas are not in the model, so single hours may be off. Which "
    "meteor belongs to the shower cannot be told.":
        " Blau: gezählt, auf die volle Stunde hochgerechnet. Orange: "
        "was zu erwarten ist, wenn der Radiant dort steht, wo er "
        "steht, und eine Spur die Bake zur Station spiegeln muss; "
        "gestrichelt: der Hintergrund ohne den Strom. Unten: dasselbe "
        "über der Tageszeit, mit dem Bereich des reinen Zufalls. "
        "Angepasst werden nur die Stärken; Maximum, Radiant und Dauer "
        "des Stroms stammen aus veröffentlichten Listen. Die Antennen "
        "stecken nicht im Modell, einzelne Stunden können daher "
        "abweichen. Welcher Meteor zum Strom gehört, lässt sich nicht "
        "sagen.",
}

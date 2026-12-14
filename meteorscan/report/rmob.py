"""Export der Stundenraten.

Achtung: Das genaue Einreichungsformat des RMOB liess sich aus den
offiziellen Quellen nicht zweifelsfrei belegen - rmob.org veroeffentlicht
keine Formatspezifikation.  Belegt sind die Dateibenennung
(``RMOB<MM><JJJJ>.TXT``) und die Konvention, Stunde und Zaehlwert mit
Semikolon zu trennen.  Danach ist dieser Export gebaut.  Vor einer echten
Einreichung bitte gegen die aktuellen Anforderungen des RMOB pruefen.
"""
from __future__ import annotations

from pathlib import Path

from .counts import HourlyCounts

HOURS = [f"{h:02d}" for h in range(24)]


def monthly_filename(year: int, month: int) -> str:
    return f"RMOB{month:02d}{year:04d}.TXT"


def monthly_text(counts: HourlyCounts) -> str:
    """Tage als Zeilen, 24 Stunden als Spalten, Semikolon als Trenner.

    Als Text getrennt vom Schreiben: die Weboberflaeche liefert dieselbe
    Datei aus, ohne sie auf die Platte zu legen.
    """
    lines = ["Tag;" + ";".join(HOURS)]
    for day, row in zip(counts.days, counts.matrix):
        lines.append(f"{day.day:02d};" + ";".join(str(int(v)) for v in row))
    lines.append("Summe;" + ";".join(str(int(v)) for v in counts.matrix.sum(axis=0)))
    return "\n".join(lines) + "\n"


def write_monthly(path: Path, counts: HourlyCounts) -> Path:
    path.write_text(monthly_text(counts))
    return path


def write_hourly(path: Path, counts: HourlyCounts) -> Path:
    """Eine Zeile je Stunde - Format fuer die eigene Auswertung.

    Die Spalte ``abdeckung`` sagt, welcher Anteil der Stunde ueberhaupt
    aufgezeichnet wurde.  Wer Raten vergleicht, muss darauf normieren.
    """
    lines = ["datum;stunde;anzahl;abdeckung"]
    for day, row, cov in zip(counts.days, counts.matrix, counts.coverage):
        for hour, value in enumerate(row):
            lines.append(f"{day.isoformat()};{hour:02d};{int(value)};"
                         f"{cov[hour]:.3f}")
    path.write_text("\n".join(lines) + "\n")
    return path

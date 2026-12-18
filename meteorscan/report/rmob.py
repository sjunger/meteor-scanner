"""Export of the hourly rates.

Note: the exact submission format of RMOB could not be established beyond
doubt from the official sources - rmob.org publishes no format
specification.  What is documented is the file naming
(``RMOB<MM><YYYY>.TXT``) and the convention of separating hour and count by
semicolons.  This export is built accordingly.  Before a real submission
please check against the current requirements of RMOB.
"""
from __future__ import annotations

from pathlib import Path

from .counts import HourlyCounts

HOURS = [f"{h:02d}" for h in range(24)]


def monthly_filename(year: int, month: int) -> str:
    return f"RMOB{month:02d}{year:04d}.TXT"


def monthly_text(counts: HourlyCounts) -> str:
    """Days as rows, 24 hours as columns, semicolon as separator.

    As text, separate from writing: the web interface delivers the same file
    without putting it on disk.
    """
    lines = ["Day;" + ";".join(HOURS)]
    for day, row in zip(counts.days, counts.matrix):
        lines.append(f"{day.day:02d};" + ";".join(str(int(v)) for v in row))
    lines.append("Total;" + ";".join(str(int(v)) for v in counts.matrix.sum(axis=0)))
    return "\n".join(lines) + "\n"


def write_monthly(path: Path, counts: HourlyCounts) -> Path:
    path.write_text(monthly_text(counts), encoding="utf-8")
    return path


def write_hourly(path: Path, counts: HourlyCounts) -> Path:
    """One row per hour - a format for one's own evaluation.

    The column ``coverage`` says which share of the hour was recorded at
    all.  Whoever compares rates has to normalize to it.
    """
    lines = ["date;hour;count;coverage"]
    for day, row, cov in zip(counts.days, counts.matrix, counts.coverage):
        for hour, value in enumerate(row):
            lines.append(f"{day.isoformat()};{hour:02d};{int(value)};"
                         f"{cov[hour]:.3f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path

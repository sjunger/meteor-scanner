"""HTTP server of the web interface - standard library only.

Deliberately without a framework: the server runs permanently next to the
scanner on a computer that is not its alone.  Every additional dependency
would be another place where an update disturbs the night run.

Something is written in one place only: a daily report at the push of a
button.  It runs as a process of its own with low priority so that it takes
no computing time from the reception, and only one at a time.
"""
from __future__ import annotations

import html
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import numpy as np

from ..i18n import decimal, language, tr
from ..report.counts import METEOR_KINDS
from ..report.theme import resolve as resolve_theme
from .stats import (CHARTS, MAX_COMPARE, MAX_DAYS, MIN_COVERAGE, Charts,
                    Window, events, events_csv, kind_color, rejected,
                    rejected_csv, shower_fit, read_only_uri)

#: Only these extensions are served.  The event folder also contains iq.npz
#: with almost a megabyte per event - nobody needs that in a browser, and
#: the report is the place for raw data.
SERVED = {".png": "image/png", ".wav": "audio/wav",
          ".html": "text/html; charset=utf-8",
          ".json": "application/json", ".csv": "text/csv; charset=utf-8"}

#: The archive file of the current hour may be this old before the scanner
#: counts as stalled.  The writer buffers 128 rows, that is about 11 s; 30 s
#: leave room for a slow flush without concealing a real outage for long.
ARCHIVE_STALE = 30.0
#: Without an archive only the noise series remains, which writes once a
#: minute.
NOISE_STALE = 180.0

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def lan_client(address: str) -> bool:
    """Does the remote end belong to the home network?

    The address of the sender is checked, not the binding of the server: an
    accidentally forwarded port at the router then does get through but is
    turned away because of its public sender address.
    """
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


def _de_date(iso: str) -> str:
    """2026-12-12 -> the format of the selected language, as in the report."""
    return date.fromisoformat(iso[:10]).strftime(tr("%Y-%m-%d"))


def _de(stamp: datetime) -> str:
    return stamp.strftime(tr("%Y-%m-%d %H:%M"))


def _utc(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


class Station:
    """Everything the interface can know about the station - read only."""

    def __init__(self, cfg, root: str | Path | None = None) -> None:
        self.cfg = cfg
        # The paths in events.db are relative to the project directory; so
        # the server has to run from there like the scanner itself.
        self.root = Path(root or Path.cwd()).resolve()
        self.events_dir = (self.root / cfg.record.directory).resolve()
        self.db_path = self.events_dir / "events.db"
        self.archive_dir = ((self.root / cfg.archive.directory).resolve()
                            if cfg.archive.enabled else None)
        self.reports_dir = (self.root / cfg.web.reports).resolve()
        self.log_path = (self.root / cfg.web.log) if cfg.web.log else None

    # -- Database ----------------------------------------------------------

    def _db(self) -> sqlite3.Connection | None:
        if not self.db_path.exists():
            return None
        # mode=ro: the server must never create or lock the database. The
        # queries take milliseconds; the recorder waits up to five seconds
        # for a lock, so it always gets through.
        db = sqlite3.connect(read_only_uri(self.db_path), uri=True,
                             timeout=2.0)
        db.row_factory = sqlite3.Row
        return db

    def events(self, day: str | None = None, limit: int = 30,
               meteors: bool | None = True,
               since: str | None = None) -> list[dict]:
        """Events, newest first.

        ``meteors=True`` is the same selection as in the daily report: only
        ``METEOR_KINDS``.  Aircraft, interfering carriers and broadband
        interference are listed there as rejected - the interface shows them
        only if explicitly asked for (``False``), and ``None`` returns
        everything.
        """
        db = self._db()
        if db is None:
            return []
        where, args = [], []
        if day:
            where.append("utc >= ? AND utc < ?")
            args += [day, day + "T99"]
        if since:
            where.append("utc >= ?")
            args.append(since)
        if meteors is not None:
            marks = ",".join("?" * len(METEOR_KINDS))
            where.append(f"kind {'' if meteors else 'NOT '}IN ({marks})")
            args += list(METEOR_KINDS)
        sql = "SELECT * FROM events"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY utc DESC"
        if not day:
            sql += " LIMIT ?"
            args.append(limit)
        try:
            rows = db.execute(sql, args).fetchall()
        finally:
            db.close()
        out = []
        for row in rows:
            item = dict(row)
            folder = self.root / row["path"]
            item["png"] = (folder / "spectro.png").is_file()
            item["wav"] = (folder / "audio.wav").is_file()
            out.append(item)
        return out

    def hourly(self, day: str) -> list[int]:
        """Meteors per UTC hour of a day - the live view of the rate."""
        counts = [0] * 24
        db = self._db()
        if db is None:
            return counts
        marks = ",".join("?" * len(METEOR_KINDS))
        try:
            for hour, n in db.execute(
                    "SELECT CAST(substr(utc, 12, 2) AS INTEGER), COUNT(*)"
                    f" FROM events WHERE utc >= ? AND utc < ?"
                    f" AND kind IN ({marks}) GROUP BY 1",
                    (day, day + "T99", *METEOR_KINDS)):
                if 0 <= hour < 24:
                    counts[hour] = n
        finally:
            db.close()
        return counts

    def hourly_24(self, now: datetime) -> list[tuple[str, int]]:
        """Meteors per hour for the last 24 hours, oldest first.

        Rolling instead of from midnight, so that chart, tiles and gallery
        show the same period.  The current hour is the last one.
        """
        first = now.replace(minute=0, second=0, microsecond=0) \
            - timedelta(hours=23)
        keys = [(first + timedelta(hours=i)).strftime("%Y-%m-%dT%H")
                for i in range(24)]
        counts = dict.fromkeys(keys, 0)
        db = self._db()
        if db is not None:
            marks = ",".join("?" * len(METEOR_KINDS))
            try:
                for key, n in db.execute(
                        "SELECT substr(utc, 1, 13), COUNT(*) FROM events"
                        f" WHERE utc >= ? AND kind IN ({marks}) GROUP BY 1",
                        (first.isoformat(), *METEOR_KINDS)):
                    if key in counts:
                        counts[key] = n
            finally:
                db.close()
        return list(counts.items())

    def days(self) -> list[tuple[str, int, int]]:
        """``(day, meteors, rejected)``, newest first."""
        db = self._db()
        if db is None:
            return []
        marks = ",".join("?" * len(METEOR_KINDS))
        try:
            return [tuple(r) for r in db.execute(
                "SELECT substr(utc, 1, 10) AS d,"
                f" SUM(kind IN ({marks})), SUM(kind NOT IN ({marks}))"
                " FROM events GROUP BY d ORDER BY d DESC",
                METEOR_KINDS * 2).fetchall()]
        finally:
            db.close()

    def span(self) -> tuple[date, date] | None:
        """First and last day with a meteor."""
        db = self._db()
        if db is None:
            return None
        marks = ",".join("?" * len(METEOR_KINDS))
        try:
            a, b = db.execute(
                "SELECT min(substr(utc, 1, 10)), max(substr(utc, 1, 10))"
                f" FROM events WHERE kind IN ({marks})",
                METEOR_KINDS).fetchone()
        finally:
            db.close()
        if not a:
            return None
        return date.fromisoformat(a), date.fromisoformat(b)

    # -- Signs of life -----------------------------------------------------

    def newest_archive(self) -> Path | None:
        if self.archive_dir is None or not self.archive_dir.is_dir():
            return None
        for day in sorted((p for p in self.archive_dir.iterdir()
                           if p.is_dir() and _DATE.match(p.name)),
                          reverse=True):
            files = sorted(day.glob("*.bin"))
            if files:
                return files[-1]
        return None

    def log_tail(self, lines: int = 12) -> tuple[list[str], int, str | None]:
        """Last lines of the current section, watchdog count, start time.

        Only the section since the last start counts: a restart of the
        source in August says nothing about tonight.
        """
        if self.log_path is None or not self.log_path.is_file():
            return [], 0, None
        # The log grows over months - read only the end.
        with open(self.log_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 256_000))
            text = fh.read().decode("utf-8", "replace")
        section = text.split("\n=====")[-1].splitlines()
        started = None
        if section and section[0].strip().endswith("====="):
            # Header line of the launcher: "===== 2026-12-12 17:16:23 UTC
            # ====="
            found = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})", section[0])
            if found:
                started = f"{_de_date(found.group(1))} {found.group(2)}"
            section = section[1:]
        watchdog = sum("[watchdog]" in s and any(m in s for m in RESTART_MARKS)
                       for s in section)
        return section[-lines:], watchdog, started

    def status(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        today = datetime.fromtimestamp(now, tz=timezone.utc)
        hour_ago = today - timedelta(hours=1)
        day_ago = today - timedelta(hours=24)
        # The periods are written out along with the values: a number
        # without "since when" cannot be interpreted on a page that is
        # opened at some arbitrary time.
        out: dict = {"utc": today.strftime("%Y-%m-%d %H:%M:%S"),
                     "live": False, "archive": None, "noise": None,
                     "today": {}, "last_hour": 0, "total_today": 0,
                     "kinds_24h": {}, "total_24h": 0,
                     "since_24h": _de(day_ago), "since_1h": _de(hour_ago)}

        newest = self.newest_archive()
        if newest is not None:
            age = now - newest.stat().st_mtime
            out["archive"] = {"file": str(newest.relative_to(self.root))
                              if newest.is_relative_to(self.root)
                              else str(newest),
                              "age": round(age, 1),
                              "mb": round(newest.stat().st_size / 1e6, 1)}

        db = self._db()
        if db is not None:
            try:
                day = today.date().isoformat()
                for kind, n in db.execute(
                        "SELECT kind, COUNT(*) FROM events WHERE utc >= ?"
                        " AND utc < ? GROUP BY kind", (day, day + "T99")):
                    out["today"][kind] = n
                for kind, n in db.execute(
                        "SELECT kind, COUNT(*) FROM events WHERE utc >= ?"
                        " GROUP BY kind", (day_ago.isoformat(),)):
                    out["kinds_24h"][kind] = n
                out["last_hour"] = db.execute(
                    "SELECT COUNT(*) FROM events WHERE utc >= ? AND kind IN"
                    f" ({','.join('?' * len(METEOR_KINDS))})",
                    (hour_ago.isoformat(), *METEOR_KINDS)).fetchone()[0]
                try:
                    row = db.execute("SELECT utc, floor_db FROM noise"
                                     " ORDER BY utc DESC LIMIT 1").fetchone()
                except sqlite3.OperationalError:
                    row = None      # old database without a noise series
                if row is not None:
                    out["noise"] = {
                        "utc": row["utc"], "floor_db": round(row["floor_db"], 2),
                        "age": round(now - _utc(row["utc"]).timestamp(), 1)}
            finally:
                db.close()
        out["total_today"] = sum(out["today"].get(k, 0) for k in METEOR_KINDS)
        out["total_24h"] = sum(out["kinds_24h"].get(k, 0) for k in METEOR_KINDS)
        if out["noise"] is not None:
            out["noise"]["minute"] = _utc(out["noise"]["utc"]).strftime("%H:%M")

        # The archive is the more honest sign of life: it writes every row,
        # the noise series only one minute after the fact.
        if out["archive"] is not None and self.archive_dir is not None:
            out["live"] = out["archive"]["age"] < ARCHIVE_STALE
        elif out["noise"] is not None:
            out["live"] = out["noise"]["age"] < NOISE_STALE
        out["log"], out["watchdog"], out["started"] = self.log_tail()
        return out

    # -- Files -------------------------------------------------------------

    def resolve_file(self, rel: str) -> Path | None:
        """Path from the URL - only within the released folders.

        ``config.toml`` is one level above ``events/``; a ``..`` in the
        address must not get there.  That is why the path is first resolved
        and then checked, not the other way round.
        """
        try:
            path = (self.root / rel).resolve()
        except (OSError, ValueError):
            return None
        if path.suffix.lower() not in SERVED or not path.is_file():
            return None
        allowed = (self.events_dir, self.reports_dir)
        if not any(path.is_relative_to(base) for base in allowed):
            return None
        return path

    def reports(self) -> list[Path]:
        if not self.reports_dir.is_dir():
            return []
        return sorted(self.reports_dir.glob("daily_*.html"),
                      reverse=True)


class ReportJob:
    """A daily report at the push of a button, one at a time at most."""

    def __init__(self, command) -> None:
        #: ``command(day) -> list[str]``; replaceable for the self-test.
        self.command = command
        self._lock = threading.Lock()
        self.running: str | None = None
        self.started = 0.0
        self.last: dict | None = None

    @staticmethod
    def valid(day_name: str) -> bool:
        return day_name in ("today", "yesterday", "heute", "gestern") or bool(_DATE.match(day_name))

    def start(self, day_name: str) -> str:
        if not self.valid(day_name):
            return tr("invalid day")
        with self._lock:
            if self.running:
                return tr("already running ({running})", running=self.running)
            self.running, self.started = day_name, time.time()
        threading.Thread(target=self._run, args=(day_name,), daemon=True).start()
        return tr("started")

    def _run(self, day_name: str) -> None:
        try:
            done = subprocess.run(self.command(day_name), capture_output=True,
                                  text=True, timeout=3600)
            lines = [s for s in (done.stdout + done.stderr).splitlines() if s]
            result = {"day": day_name, "ok": done.returncode == 0,
                      "text": lines[-3:]}
        except (OSError, subprocess.SubprocessError) as exc:
            result = {"day": day_name, "ok": False, "text": [str(exc)]}
        result["seconds"] = round(time.time() - self.started, 1)
        with self._lock:
            self.last, self.running = result, None

    def state(self) -> dict:
        with self._lock:
            return {"running": self.running,
                    "since": round(time.time() - self.started, 1)
                    if self.running else None,
                    "last": self.last}


class Scheduler:
    """Reports without the push of a button.

    The previous day is written once after ``daily_at`` (UTC) - that is the
    report for the archive, with the complete night.  A running report for
    today is included only on request (``report_every`` minutes): it is
    recalculated completely on every run and outdated right away.
    """

    def __init__(self, station: Station, job: ReportJob,
                 daily_at: str = "00:15", every_min: float = 0.0) -> None:
        self.station = station
        self.job = job
        self.daily_at = daily_at.strip()
        self.every = max(0.0, float(every_min)) * 60.0
        self._done_for: str | None = None
        self._last_today = 0.0
        if self.daily_at:
            hh, mm = (int(x) for x in self.daily_at.split(":"))
            self._at = hh * 60 + mm
        # If yesterday's report is already there, do not calculate it again
        # after every restart of the server.
        yesterday = (datetime.now(timezone.utc).date()
                     - timedelta(days=1)).isoformat()
        if (station.reports_dir / f"daily_{yesterday}.html").exists():
            self._done_for = yesterday

    def tick(self, now: datetime | None = None) -> str | None:
        """Check once and trigger one report at most."""
        now = now or datetime.now(timezone.utc)
        if self.job.state()["running"]:
            return None
        if self.daily_at and now.hour * 60 + now.minute >= self._at:
            yesterday = (now.date() - timedelta(days=1)).isoformat()
            if self._done_for != yesterday:
                self._done_for = yesterday
                # Write out the date instead of "yesterday": if the report
                # runs across midnight, "yesterday" would otherwise mean a
                # different day.
                self.job.start(yesterday)
                return yesterday
        if self.every and now.timestamp() - self._last_today >= self.every:
            self._last_today = now.timestamp()
            self.job.start(now.date().isoformat())
            return now.date().isoformat()
        return None

    def run_forever(self, interval: float = 30.0) -> None:
        while True:
            try:
                self.tick()
            except Exception as exc:          # the server should keep running
                print(f"[web] schedule: {exc}", flush=True)
            time.sleep(interval)


def daily_command(config: str | None, reports: str):
    """Call for a report - the same as from the command line."""
    def build(day_name: str) -> list[str]:
        cmd = [sys.executable, "-m", "meteorscan"]
        if config:
            cmd += ["--config", config]
        cmd += ["--daily", "--daily-date", day_name, "--report-out", reports]
        # nice: on a full day the report works through spectrograms for a
        # minute - the reception should not notice it.
        nice = shutil.which("nice")
        return ([nice, "-n", "15"] + cmd) if nice else cmd
    return build


# -- Pages -----------------------------------------------------------------
#
# Header, tiles, style sheet, logo and favicon come from the daily report
# itself, not from a copy: that way report and interface still look the same
# after the next change to the report.  report.daily loads matplotlib only
# when drawing, so the import costs nothing.

#: What only the interface needs - everything else is in the style sheet of
#: the report.
EXTRA_CSS = """
nav.tabs { display: flex; gap: 4px; margin: 18px 0 0; flex-wrap: wrap; }
nav.tabs a { color: var(--muted); text-decoration: none; font-size: 13px;
             padding: 6px 12px; border-radius: 8px;
             border: 1px solid transparent; }
nav.tabs a:hover { color: var(--text); border-color: var(--line); }
nav.tabs a.on { color: var(--on-accent); background: var(--accent); }
.live { display: inline-block; width: 10px; height: 10px; border-radius: 50%;
        margin-right: 8px; vertical-align: 3px; background: var(--faint); }
.live.on { background: var(--accent); box-shadow: 0 0 0 4px var(--line); }
.bars { display: grid; grid-template-columns: repeat(24, 1fr); gap: 3px;
        height: 170px; align-items: end; padding: 6px 4px 0; }
.bars div { display: flex; flex-direction: column; justify-content: flex-end;
            align-items: center; min-width: 0; font-size: 10px;
            color: var(--faint); font-variant-numeric: tabular-nums; }
.bars i { display: block; width: 100%; background: var(--accent);
          opacity: .7; border-radius: 3px 3px 0 0; min-height: 1px; }
.bars .now i { opacity: 1; }
.bars .now b { color: var(--text); }
.bars span { color: var(--muted); }
.bars b { font-weight: 400; margin-top: 3px; }
form.make { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
form.make button, form.make input, form.make select { font: inherit; font-size: 13px;
        border-radius: 8px; padding: 7px 14px; border: 1px solid var(--line); }
form.make button { background: var(--surface2); color: var(--text);
        cursor: pointer; }
form.make button:hover { border-color: var(--accent); color: var(--accent); }
form.make button.main { background: var(--accent); color: var(--on-accent);
        border-color: var(--accent); }
form.make input, form.make select { background: var(--surface); color: var(--text);
        width: 9.5em; }
form.make select { width: auto; padding: 7px 8px; margin-left: 4px; }
form.make label { color: var(--muted); font-size: 13px; }
form.make .quick { display: flex; gap: 6px; flex-wrap: wrap; margin-left: 8px; }
form.make .quick a { font-size: 13px; padding: 6px 11px; border-radius: 8px;
        border: 1px solid var(--line); color: var(--muted);
        text-decoration: none; }
form.make .quick a:hover { border-color: var(--accent); color: var(--accent); }
form.make .quick a.on { border-color: var(--accent); color: var(--accent); }
figure a.dl { margin-left: 6px; white-space: nowrap; }
details.panel summary { cursor: pointer; color: var(--muted); font-size: 13px;
        padding-bottom: 10px; }
pre.log { background: var(--surface); border: 1px solid var(--line);
          border-radius: 10px; padding: 12px 14px; overflow-x: auto;
          font-size: 12px; color: var(--muted); margin: 0; }
"""

_STATUS_JS = """
async function upd() {
  try {
    const s = await (await fetch('/status.json')).json();
    for (const el of document.querySelectorAll('[data-k]')) {
      let v = el.dataset.k.split('.').reduce((o, k) => o == null ? o : o[k], s);
      if (el.dataset.k === 'since_1h' && v) v = v.slice(-5);
      el.textContent = v == null ? '\\u2013' : v;
    }
    document.querySelector('.live').classList.toggle('on', s.live);
    document.getElementById('livetext').textContent =
      s.live ? '@LIVE@' : '@STOPPED@';
  } catch (e) {}
}
setInterval(upd, 15000);
// Reload bars and cards every five minutes - but not while an echo is
// playing or the large view is open.
setInterval(() => {
  const box = document.getElementById('lightbox');
  if (document.querySelector('.playing') || (box && !box.hidden)) return;
  location.reload();
}, 300000);
"""


def _status_js() -> str:
    return (_STATUS_JS.replace("@LIVE@", tr("receiving"))
            .replace("@STOPPED@", tr("stopped")))



#: How the log names a restart of the source: the current wording of
#: ``Pipeline`` and the one of scanners from before the translation.
RESTART_MARKS = ("Restarting the source", "neu gestartet")

#: Daily reports open in a tab of their own: they are large (up to 66 MB)
#: and take a while to load - the live view should stay open meanwhile and
#: keep refreshing.
NEW_TAB = ' target="_blank" rel="noopener"'


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _clock(utc: str) -> str:
    return utc[11:19]


def _shot(ev: dict, root: Path) -> str:
    """Card as in the daily report.

    Same structure as there, so that the same script serves the large view,
    the metadata and the sound.  Only there are addresses here instead of
    embedded data - the page stays small, the browser loads image and sound
    only when they are needed.
    """
    from ..report.daily import (ICON_DOWN, ICON_INFO, ICON_PLAY, ICON_STOP,
                                ICON_WAV, kind_label, EventRow, _facts_table, _kind_var)

    path = _esc(ev["path"])
    kind = ev["kind"]
    utc = datetime.fromisoformat(ev["utc"]).astimezone(timezone.utc)
    row = EventRow(id=int(ev["id"]), utc=utc, kind=kind,
                   snr_db=float(ev["peak_snr_db"]),
                   duration=float(ev["duration"]),
                   peak_freq=float(ev["peak_freq"]),
                   doppler_slope=float(ev["doppler_slope"]),
                   bandwidth_hz=float(ev["bandwidth_hz"]),
                   n_frames=int(ev["n_frames"]), folder=root / ev["path"],
                   f_min=float(ev["f_min"]), f_max=float(ev["f_max"]),
                   beacon=str(ev.get("beacon") or ""))
    tools = [f'<button class="tool js-info" type="button" '
             f'title="{tr("Show metadata")}" aria-label="{tr("Metadata")}">'
             f'{ICON_INFO}</button>']
    track = ""
    if ev["wav"]:
        tools.append(f'<button class="tool js-play" type="button" '
                     f'title="{tr("Play recording")}" aria-label="{tr("Play")}">'
                     f'<span class="go">{ICON_PLAY}</span>'
                     f'<span class="stop">{ICON_STOP}</span></button>')
        track = (f'<audio preload="none" '
                 f'src="/file/{path}/audio.wav"></audio>')
        # The full recording from the event folder, not cropped
        tools.append(f'<a class="tool js-wav" href="#" '
                     f'data-name="meteor_{utc:%Y-%m-%d_%H%M%S}_{ev["id"]}.wav" '
                     f'title="{tr("Download recording")}" '
                     f'aria-label="{tr("Download recording")}">{ICON_WAV}</a>')
    img = ""
    if ev["png"]:
        img = f'<img loading="lazy" src="/file/{path}/spectro.png" alt="">'
        name = f"meteor_{utc:%Y-%m-%d_%H%M%S}_{ev['id']}.png"
        tools.append(f'<a class="tool js-dl" href="#" data-name="{name}" '
                     f'title="{tr("Download image")}" '
                     f'aria-label="{tr("Download")}">{ICON_DOWN}</a>')
    return (f'<div class="shot">{img}<div class="meta">'
            f'<b>{utc.strftime(tr("%Y-%m-%d %H:%M:%S"))} UTC</b> &middot; '
            f'<span style="color:{_kind_var(kind)}">'
            f'{_esc(kind_label(kind))}</span>'
            f'<span class="eid">#{ev["id"]}</span><br>'
            f'{ev["peak_snr_db"]:.1f} dB &middot; {ev["duration"]:.2f} s'
            f' &middot; {ev["peak_freq"]:+.1f} Hz &middot; '
            f'{ev["doppler_slope"]:+.1f} Hz/s</div>'
            f'<div class="tools">{"".join(tools)}</div>'
            f'<div class="facts" hidden>{_facts_table(row)}</div>'
            f'{track}</div>')


def _lightbox_hint() -> str:
    """Below every gallery, as in the daily report."""
    return (tr("<p class=\"lb-hint\">Click an image for the large view "
               "&ndash; browse there with &lsaquo; &rsaquo; or the arrow "
               "keys, close with X or Esc. The icons show the metadata, "
               "play the recording, download it as WAV and download the "
               "image.</p>"))


def _gallery(events: list[dict], root: Path) -> str:
    if not events:
        return tr("<p class=\"note\">No events yet.</p>")
    return ('<div class="gallery">' + "".join(_shot(e, root) for e in events)
            + "</div>" + _lightbox_hint())


def stats_range(query: dict) -> tuple:
    """``(window, note)`` from ``?start=&end=&start_hour=&end_hour=``.

    Without a value the last seven days, without a time whole days.  What
    does not fit is adjusted instead of rejected - with a note, so that
    nobody reads a different number than they asked for.
    """
    today = datetime.now(timezone.utc).date()
    notes = []

    def day(name: str, default):
        raw = (query.get(name) or [""])[0].strip()
        if not raw:
            return default
        try:
            return date.fromisoformat(raw)
        except ValueError:
            notes.append(tr("Unreadable date '{raw}' - using "
                            "{default:%Y-%m-%d} instead.", raw=raw,
                            default=default))
            return default

    def hour(name: str) -> int | None:
        raw = (query.get(name) or [""])[0].strip()
        if not raw:
            return None
        if re.fullmatch(r"[0-9]{1,2}", raw) and int(raw) <= 24:
            return int(raw)
        notes.append(tr("Unreadable hour '{raw}' - using the whole day "
                        "instead.", raw=raw))
        return None

    last = day("end", today)
    first = day("start", last - timedelta(days=6))
    h0, h1 = hour("start_hour"), hour("end_hour")
    if first > last:
        # Swap along with the hours, if there are any
        first, last, h0, h1 = last, first, h1, h0
    h0 = 0 if h0 is None else h0
    h1 = 24 if h1 is None else h1
    # 24:00 as the start and 0:00 as the end are the neighboring day
    if h0 == 24:
        first, h0 = first + timedelta(days=1), 0
    if h1 == 0 and last > first:
        last, h1 = last - timedelta(days=1), 24
    if first > last:                       # both the same midnight
        first = last
    if first == last and h0 > h1:
        h0, h1 = h1, h0
        notes.append(tr("End before start - showing {h0:02d}:00 to "
                        "{h1:02d}:00. For a night, pick the following day "
                        "as \"to\".", h0=h0, h1=h1))
    elif first == last and h0 == h1:
        h0 = min(h0, 23)
        h1 = h0 + 1
        notes.append(tr("Start and end are the same - showing {h0:02d}:00 "
                        "to {h1:02d}:00.", h0=h0, h1=h1))
    if (last - first).days + 1 > MAX_DAYS:
        first, h0 = last - timedelta(days=MAX_DAYS - 1), 0
        notes.append(tr("At most {MAX_DAYS} days at once - showing from "
                        "{first:%Y-%m-%d}.", MAX_DAYS=MAX_DAYS, first=first))
    return Window(first, last, h0, h1), " ".join(notes)


class Pages:
    def __init__(self, station: Station, job: ReportJob) -> None:
        from ..report.daily import _favicon, _logo_for, _station_block
        from ..report.daily import SCRIPT, lightbox_markup, stylesheet

        self.station = station
        self.job = job
        cfg = station.cfg
        try:
            base, alt = resolve_theme(cfg.report.theme, cfg.report.accent)
            mode, accent = cfg.report.theme, cfg.report.accent
        except ValueError:
            base, alt = resolve_theme("dark", "orange")
            mode, accent = "dark", "orange"
        self.css = stylesheet(mode, accent) + EXTRA_CSS
        # Embed logo and favicon once at the start: they do not change, and
        # every page would otherwise go through base64 and PIL again.
        self.logos = ""
        source = cfg.station.logo or ""
        if source:
            palettes = [base] + ([alt] if alt is not None else [])
            marks = [(p, _logo_for(source, p)) for p in palettes]
            if len({d for _, d in marks}) == 1:
                marks = marks[:1]
            self.logos = "".join(
                f'<img class="{"logo" if len(marks) == 1 else "logo only-" + p.name}"'
                f' src="{d}" alt="">' for p, d in marks if d)
        try:
            self.favicon = _favicon(cfg.ui.icon)
        except Exception:             # the icon is decoration, no reason to die
            self.favicon = ""
        # Large view including the script, unchanged from the daily report;
        # without a gallery on the page the script returns at once.
        self.lightbox = lightbox_markup()
        self.script = SCRIPT
        self.who = _station_block(cfg.station)
        # Charts of the statistics in the base palette of the page.  With
        # "auto" they do not follow the change between light and dark - a
        # PNG cannot do that, and drawing two sets per request is not worth
        # it.
        self.charts = Charts(station.db_path,
                             station.archive_dir or station.root / "archive",
                             base, cfg.ui.colormap,
                             tx=(cfg.adsb.tx_lat, cfg.adsb.tx_lon),
                             rx=None if None in (cfg.station.lat,
                                                 cfg.station.lon)
                             else (cfg.station.lat, cfg.station.lon))
        st = cfg.station
        self.name = st.name or ""
        freq = decimal(f"{cfg.radio.signal_freq / 1e6:.3f}") + " MHz"
        self.beacon_text = " ".join(t for t in (_esc(st.beacon or ""), freq) if t)

    def frame(self, active: str, title: str, sub: str, body: str,
              script: str = "") -> str:
        links = (("/", "Live"), ("/days", tr("Days")), ("/statistics", tr("Statistics")),
                 ("/reports", tr("Reports")))
        nav = "".join(f'<a href="{h}"{" class=on" if h == active else ""}>'
                      f"{t}</a>" for h, t in links)
        head = (f"<header>{self.logos}"
                f"<h1>Meteor-Scatter &middot; {title}<small>{sub}</small></h1>"
                + (f'<div class="who">{self.who}</div>' if self.who else "")
                + "</header>")
        page = f"Meteor-Scatter {title}" + (f" &middot; {_esc(self.name)}"
                                            if self.name else "")
        foot = (tr("<footer>Meteor-Scanner web interface &middot; read-only, "
                   "reception runs independently of it &middot; all times "
                   "UTC</footer>"))
        return (f"<!doctype html>\n<html lang=\"{language()}\">\n<head>\n"
                '<meta charset="utf-8">\n<meta name="viewport" '
                'content="width=device-width, initial-scale=1">\n'
                f"<title>{page}</title>\n{self.favicon}"
                f"<style>{self.css}</style>\n</head>\n<body>\n"
                f'<div class="wrap">{head}<nav class="tabs">{nav}</nav>'
                f"{body}{foot}</div>{self.lightbox}"
                f"<script>{self.script}{script}</script>\n"
                "</body>\n</html>\n")

    def status(self) -> str:
        from ..report.daily import _kind_chip, _tile

        s = self.station.status()
        arch, noise = s["archive"], s["noise"]
        now = datetime.strptime(s["utc"], "%Y-%m-%d %H:%M:%S")
        live = ('<span class="live' + (" on" if s["live"] else "") + '"></span>'
                '<span id="livetext">'
                + (tr("receiving") if s["live"] else tr("stopped")) + "</span>")
        chips = " ".join(_kind_chip(k, n)
                         for k, n in sorted(s["kinds_24h"].items())
                         if k in METEOR_KINDS)
        tiles = [
            _tile("Scanner", live,
                  (tr("Archive written <span "
                      "data-k=\"archive.age\">{age:.0f}</span> s ago",
                      age=arch["age"])) if arch else tr("no archive")),
            _tile(tr("Meteors, last 24 h"),
                  f'<span data-k="total_24h">{s["total_24h"]}</span>',
                  tr("since <span data-k=\"since_24h\">{since_24h}</span> UTC",
                     since_24h=s["since_24h"])
                  + (f"<br>{chips}" if chips else ""), accent=True),
            _tile(tr("Meteors, last hour"),
                  f'<span data-k="last_hour">{s["last_hour"]}</span>',
                  tr("since <span data-k=\"since_1h\">{x}</span> UTC",
                     x=s["since_1h"][-5:])),
            _tile("Noise Floor",
                  f'<span data-k="noise.floor_db">'
                  f'{noise["floor_db"]:.1f}</span><em> dBFS</em>'
                  if noise else "&ndash;",
                  (tr("Mean of minute <span "
                      "data-k=\"noise.minute\">{minute}</span> UTC",
                      minute=noise["minute"])) if noise else ""),
            _tile("Watchdog", f'<span data-k="watchdog">{s["watchdog"]}</span>',
                  tr("source restarts since the scanner started")
                  + (f'<br>{s["started"]} UTC' if s["started"] else "")),
        ]
        body = f'<div class="tiles">{"".join(tiles)}</div>'

        if s["total_24h"]:
            hours = self.station.hourly_24(now)
            top = max(max(n for _, n in hours), 1)
            bars = "".join(
                f'<div title="{_de_date(k[:10])} {k[11:13]}:00 UTC: {n}"'
                f'{" class=now" if i == 23 else ""}>'
                f'<span>{n or ""}</span>'
                f'<i style="height:{120 * n / top:.0f}px"></i>'
                f"<b>{k[11:13]}</b></div>"
                for i, (k, n) in enumerate(hours))
            first = hours[0][0]
            body += (tr("<h2>Meteors per hour, last 24 "
                        "hours</h2><figure><div "
                        "class=\"bars\">{bars}</div><figcaption>Hours in "
                        "UTC, from {x} {x2}:00 to the current hour (right, "
                        "highlighted). The daily report shows the course "
                        "of the day with observing "
                        "time.</figcaption></figure>", bars=bars,
                        x=_de_date(first[:10]), x2=first[11:13]))
            recent = self.station.events(
                limit=self.station.cfg.web.recent,
                since=(now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S"))
            shown = (tr("the {recent} latest", recent=len(recent)) if len(recent) < s["total_24h"]
                     else tr("all"))
            body += (tr("<h2>Meteors of the last 24 hours</h2><p "
                        "class=\"note\">Since {since_24h} UTC, {shown}, "
                        "latest first. Older days under <a "
                        "href=\"/days\">Days</a>.</p>",
                        since_24h=s["since_24h"], shown=shown)
                     + _gallery(recent, self.station.root))
        else:
            # An empty chart with 24 zeros looks like a measurement but says
            # nothing - a line with the period is enough.
            body += tr("<h2>Last 24 hours</h2>")
            text = tr("No meteor since {since_24h} UTC.",
                      since_24h=s["since_24h"])
            last = self.station.events(limit=1)
            if last:
                ev = last[0]
                text += (tr(" The last one was on <a "
                            "href=\"/day/{x}\">{x2}</a> at {x3} UTC (#{id}).",
                            x=_esc(ev["utc"][:10]),
                            x2=_de_date(ev["utc"][:10]), x3=ev["utc"][11:16],
                            id=ev["id"]))
            text += tr(" Older days under <a href=\"/days\">Days</a>.")
            body += f'<p class="note">{text}</p>'

        if s["log"]:
            title = (tr("Log since the scanner started ") + s["started"] + " UTC"
                     if s["started"] else tr("Log since the last start"))
            body += (f"<h2>{title}</h2>"
                     '<pre class="log">' + _esc("\n".join(s["log"]))
                     + "</pre>")
        sub = (tr("As of <span data-k=\"utc\">{utc}</span> UTC",
                  utc=_esc(s["utc"]))
               + (f" &middot; {self.beacon_text}" if self.beacon_text else ""))
        return self.frame("/", "Live", sub, body, _status_js())

    def days(self) -> str:
        rows = self.station.days()
        reports = {p.name for p in self.station.reports()}
        body = (tr("<h2>Days with events</h2><div "
                   "class=\"panel\"><table><thead><tr><th>Day "
                   "(UTC)</th><th>Meteors</th><th>rejected</th><th>Daily "
                   "report</th></tr></thead><tbody>"))
        for day, meteors, rejected in rows:
            rep = f"daily_{day}.html"
            link = (tr("<a href=\"/file/{self}\"{NEW_TAB}>open</a>",
                       self=_esc(self._rel(rep)), NEW_TAB=NEW_TAB)
                    if rep in reports else "&ndash;")
            body += (f'<tr><td><a href="/day/{day}">{day}</a></td>'
                     f"<td>{meteors}</td><td>{rejected}</td><td>{link}</td></tr>")
        body += "</tbody></table></div>"
        sub = tr("{rows} days", rows=len(rows)) + (f" &middot; {self.beacon_text}" if self.beacon_text
                                     else "")
        return self.frame("/days", tr("Days"), sub, body)

    def day(self, day: str) -> str:
        from ..report.daily import kind_label, _kind_chip, _kind_var, _tile

        meteors = self.station.events(day=day, meteors=True)
        rejected = self.station.events(day=day, meteors=False)
        rep = f"daily_{day}.html"
        has_report = (self.station.reports_dir / rep).is_file()

        def chips(rows):
            kinds: dict[str, int] = {}
            for r in rows:
                kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
            return " ".join(_kind_chip(k, n) for k, n in sorted(kinds.items()))

        tiles = [_tile(tr("Meteors"), str(len(meteors)), chips(meteors),
                       accent=True)]
        if meteors:
            best = max(meteors, key=lambda e: e["peak_snr_db"])
            tiles.append(_tile(tr("Strongest echo"),
                               f'{best["peak_snr_db"]:.1f}<em> dB</em>',
                               f'{_clock(best["utc"])} UTC &middot; '
                               f'{best["duration"]:.2f} s'))
        if rejected:
            tiles.append(_tile(tr("Rejected"), str(len(rejected)),
                               chips(rejected)))
        body = f'<div class="tiles">{"".join(tiles)}</div>'
        if has_report:
            body += (tr("<p class=\"note\">Daily report: <a "
                        "href=\"/file/{self}\"{NEW_TAB}>{rep}</a></p>",
                        self=_esc(self._rel(rep)), NEW_TAB=NEW_TAB, rep=rep))
        body += tr("<h2>Meteors</h2>") + _gallery(meteors, self.station.root)
        if rejected:
            # As in the report: rejected does not mean concealed, but not in
            # the gallery either - only as a table for checking.
            body += (tr("<h2>Rejected</h2><details "
                        "class=\"panel\"><summary>{rejected} events that are "
                        "not meteors &ndash; "
                        "show</summary><table><thead><tr><th>No.</th><th>UTC</th><th>Class</th><th>SNR</th><th>Duration</th><th>Frequency</th><th>Drift</th></tr></thead><tbody>",
                        rejected=len(rejected)))
            for r in sorted(rejected, key=lambda e: e["utc"]):
                body += (f'<tr><td class="eid">#{r["id"]}</td>'
                         f'<td>{_clock(r["utc"])}</td>'
                         f'<td style="color:{_kind_var(r["kind"])}">'
                         f'{_esc(kind_label(r["kind"]))}</td>'
                         f'<td>{r["peak_snr_db"]:.1f} dB</td>'
                         f'<td>{r["duration"]:.2f} s</td>'
                         f'<td>{r["peak_freq"]:+.1f} Hz</td>'
                         f'<td>{r["doppler_slope"]:+.1f} Hz/s</td></tr>')
            body += "</tbody></table></details>"
        try:
            label = datetime.fromisoformat(day).strftime(tr("%Y-%m-%d"))
        except ValueError:
            label = day
        sub = f"{label} (UTC)" + (f" &middot; {self.beacon_text}" if self.beacon_text else "")
        return self.frame("/days", tr("Day"), sub, body)

    def _rel(self, name: str) -> str:
        path = self.station.reports_dir / name
        return str(path.relative_to(self.station.root))

    def reports(self, note: str = "") -> str:
        st = self.job.state()
        body = tr("<h2>New report</h2><div class=\"panel\" "
                  "style=\"padding-bottom:14px\">")
        if note:
            body += f'<p class="note" style="margin:0 0 12px">{_esc(note)}</p>'
        body += (tr("<form class=\"make\" method=\"post\" "
                    "action=\"/reports\"><button class=\"main\" name=\"day\" "
                    "value=\"today\">today</button><button name=\"day\" "
                    "value=\"yesterday\">yesterday</button><input name=\"day\" "
                    "placeholder=\"YYYY-MM-DD\"><button>create</button></form>"))
        if st["running"]:
            body += (tr("<p class=\"note\">Report for {running} is being "
                        "created (for {since:.0f} s) &ndash; reload the "
                        "page later.</p>", running=_esc(st["running"]),
                        since=st["since"]))
        elif st["last"]:
            last = st["last"]
            body += (tr("<p class=\"note\">Last run {tag}: {x} after "
                        "{seconds:.0f} s &middot; ", tag=_esc(last["day"]),
                        x=tr("done") if last["ok"] else tr("ERROR"),
                        seconds=last["seconds"])
                     + _esc(" / ".join(last["text"])) + "</p>")
        cfg = self.station.cfg.web
        plan = []
        if cfg.daily_at:
            plan.append(tr("Previous day automatically from {daily_at} UTC",
                           daily_at=_esc(cfg.daily_at)))
        if cfg.report_every:
            plan.append(tr("today every {report_every:g} min",
                           report_every=cfg.report_every))
        body += ('<p class="note">' + ("; ".join(plan) or tr("On request only"))
                 + tr(". Runs at low priority next to reception; a full "
                      "day takes about a minute.</p></div>"))
        items = self.station.reports()
        body += (tr("<h2>Existing reports</h2><div "
                    "class=\"panel\"><table><thead><tr><th>Report</th><th>Size</th><th>created</th></tr></thead><tbody>"))
        for p in items:
            stat = p.stat()
            when = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
            body += (f'<tr><td><a href="/file/{_esc(self._rel(p.name))}"'
                     f'{NEW_TAB}>'
                     f"{_esc(p.name)}</a></td>"
                     f"<td>{stat.st_size / 1e6:.1f} MB</td>"
                     f"<td>{when:%Y-%m-%d %H:%M} UTC</td></tr>")
        body += "</tbody></table></div>"
        sub = tr("{items} reports", items=len(items)) + (f" &middot; {self.beacon_text}"
                                          if self.beacon_text else "")
        return self.frame("/reports", tr("Reports"), sub, body)

    def _rejected(self, window: Window, figure) -> str:
        """What the classifier rejected - or why there is nothing here."""
        from ..report.daily import _kind_chip

        head = tr("<h2>Rejected</h2>")
        rj = rejected(self.charts.db_path, window)
        if rj is None:
            return (head + tr("<p class=\"note\">Rejected events are "
                              "recorded only since the scanner runs the "
                              "new version - it creates the table "
                              "<code>rejected</code> at its next start. "
                              "Until then it drops aircraft, interfering "
                              "carriers and broadband interference without "
                              "noting them anywhere.</p>"))
        since = (tr(" Recorded since {datetime} UTC.",
                    datetime=_de(datetime.fromisoformat(rj['since']))) if rj["since"] else "")
        if not len(rj["utc"]):
            return (head + tr("<p class=\"note\">Nothing was rejected in "
                              "this period.{since}</p>", since=since))
        kinds = {}
        for k in rj["kind"]:
            kinds[k] = kinds.get(k, 0) + 1
        chips = " ".join(_kind_chip(k, n) for k, n in kinds.items())
        q, stem = _esc(window.query), window.stem
        return figure(
            "rejected", tr("Rejected"),
            tr("<b>{utc} rejected</b> {chips}<br>Top: per hour by class. "
               "Bottom left: summed over the time of day (aircraft follow "
               "the flight schedule). Bottom right: duration against SNR "
               "with the meteors faint behind - this shows where the "
               "classifier decides narrowly. Only key figures are "
               "recorded, no image and no sound. What stays below the "
               "trigger threshold of 13 dB never becomes an event and does "
               "not appear here either.{since} <a "
               "href=\"/statistics/rejected.csv?{q}\" "
               "download=\"meteor_rejected_{stem}.csv\">CSV</a>",
               utc=len(rj['utc']), chips=chips, since=since, q=q, stem=stem))

    def _shower(self, r, figure) -> str:
        """Counts against the radiant of a shower - or why there is none."""
        fit, reason = shower_fit(r, self.charts.tx, self.charts.rx)
        if fit is None:
            return (tr("<h2>Meteor shower</h2>")
                    + f'<p class="note">{_esc(reason)}</p>')
        if fit.clear:
            verdict = tr("The counts fit the {name}: about <b>{share:.0f} "
                         "&plusmn; {error:.0f} of {total} meteors</b> "
                         "belong to them.", name=fit.shower.name,
                         share=fit.share, error=fit.share_error,
                         total=fit.total)
        else:
            verdict = tr("The {name} do not stand out from the background "
                         "here; the line shows what the fit makes of them, "
                         "not a detection.", name=fit.shower.name)
        return figure(
            "shower", tr("Meteor shower"),
            verdict + tr(" Blue: counted, scaled to the full hour. Orange: "
                         "what is expected when the radiant stands where it "
                         "does and a trail has to reflect the beacon towards "
                         "the station; dashed: the background without the "
                         "shower. Bottom: the same over the time of day, "
                         "with the range of pure chance. Only the strengths "
                         "are fitted; maximum, radiant and duration of the "
                         "shower come from published lists. The antennas are "
                         "not in the model, so single hours may be off. "
                         "Which meteor belongs to the shower cannot be told."))

    def _compare(self, window: Window, figure) -> str:
        """Comparison of years - or a sentence why there is none (yet)."""
        head = tr("<h2>Year comparison</h2>")
        if window.days > MAX_COMPARE:
            return (head + tr("<p class=\"note\">The comparison needs a "
                              "period of at most {MAX_COMPARE} days.</p>",
                              MAX_COMPARE=MAX_COMPARE))
        years = [y for y, _ in self.charts.windows(window)]
        if len(years) < 2:
            return (head + tr("<p class=\"note\">The same calendar period is "
                              "so far available from ")
                    + (f"{years[0]}" if years else tr("no year"))
                    + tr(" only. As soon as a second year has it, the "
                         "years are overlaid here.</p>"))
        return figure(
            "years", tr("Year comparison"),
            tr("The same calendar period from {years} years ({x}), the "
               "latest in the accent color. Up to three days hourly rates, "
               "above that daily rates, always meteors divided by "
               "observing time; days with less than one hour of observing "
               "time stay empty.", years=len(years),
               x=', '.join(map(str, years))))

    def _rmob(self, first: date, last: date) -> str:
        """Monthly files for every month the period touches."""
        months = []
        y, m = first.year, first.month
        while (y, m) <= (last.year, last.month):
            months.append((y, m))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        if len(months) > 24:
            months = months[-24:]
        links = " ".join(
            f'<a href="/statistics/rmob.txt?month={y:04d}-{m:02d}" '
            f'download="RMOB{m:02d}{y:04d}.TXT">{m:02d}/{y:04d}</a>'
            for y, m in months)
        return (tr("<h2>RMOB monthly file</h2><p "
                   "class=\"note\">{links}<br>Days as rows, 24 hours as "
                   "columns, separated by semicolons, always the full "
                   "month - the same file as <code>--report</code> on the "
                   "command line. Hours without observation appear as 0. "
                   "rmob.org does not publish a format specification: "
                   "<b>please check against the current RMOB requirements "
                   "before submitting.</b></p>", links=links))

    def statistics(self, query: dict) -> str:
        from ..report.daily import _kind_chip, _tile

        window, note = stats_range(query)
        first, last = window.first, window.last
        r = self.charts.range(window)
        total = r.total
        meteors = int(total.sum())
        hours = r.hours_observed
        q, stem = _esc(window.query), window.stem
        today = datetime.now(timezone.utc).date()

        def quick(label: str, a, b) -> str:
            on = " class=on" if Window(a, b) == window else ""
            return (f'<a{on} href="/statistics?start={a.isoformat()}'
                    f'&amp;end={b.isoformat()}">{label}</a>')

        def hour_select(name: str, title: str, values, chosen: int) -> str:
            # Selection instead of a time field: calculation is in full
            # hours, and <input type="time"> does not know 24:00 as the end
            # of a day.
            options = "".join(
                f'<option value="{h}"{" selected" if h == chosen else ""}>'
                f"{h:02d}:00</option>" for h in values)
            return (f'<select name="{name}" aria-label="{title}">'
                    f"{options}</select>")

        span = self.station.span()
        picks = [quick(tr("Today"), today, today),
                 quick(tr("7 days"), today - timedelta(days=6), today),
                 quick(tr("30 days"), today - timedelta(days=29), today),
                 quick(tr("This month"), today.replace(day=1), today)]
        if span:
            picks.append(quick(tr("All"), span[0], max(span[1], today)))
        body = (tr("<form class=\"make\" method=\"get\" "
                   "action=\"/statistics\"><label>from <input type=\"date\" "
                   "name=\"start\" value=\"{first}\">{x}</label><label>to <input "
                   "type=\"date\" name=\"end\" "
                   "value=\"{last}\">{x2}</label><label>UTC</label><button "
                   "class=\"main\" type=\"submit\">Show</button><span "
                   "class=\"quick\">{x3}</span></form>",
                   first=first.isoformat(),
                   x=hour_select("start_hour", tr("Time from"), range(24), window.h0),
                   last=last.isoformat(),
                   x2=hour_select("end_hour", tr("Time to"), range(1, 25), window.h1),
                   x3="".join(picks)))
        if note:
            body += f'<p class="note">{_esc(note)}</p>'

        # Key figures, each with its period
        observed_days = int(r.observed.any(axis=1).sum())
        rate = meteors / hours if hours > 0 else 0.0
        peak = ""
        if meteors:
            i, h = np.unravel_index(int(np.argmax(total)), total.shape)
            peak = (f"{int(total[i, h])}",
                    tr("{x:%Y-%m-%d}, {h:02d}–{x2:02d} h UTC", x=r.days[i],
                       h=h, x2=h + 1))
        chips = " ".join(_kind_chip(k, int(m.sum()))
                         for k, m in r.per_kind.items() if m.sum())
        tiles = [_tile(tr("Meteors"), f"{meteors}", chips, accent=True),
                 _tile(tr("Observing time"), f"{hours:.1f} h",
                       tr("on {observed_days} of {days} days",
                          observed_days=observed_days, days=len(r.days))),
                 _tile(tr("Mean rate"), f"{rate:.1f} /h",
                       tr("meteors divided by observing time"))]
        if peak:
            tiles.append(_tile(tr("Busiest hour"), peak[0], peak[1]))
        # The dots of the classes in the same colors as the bars below
        tone = kind_color(self.charts.theme, "underdense")
        body += (f'<div class="tiles" style="--kind-underdense:{tone}">'
                 f'{"".join(tiles)}</div>')

        def figure(name: str, title: str, caption: str) -> str:
            src = f"/statistics/{name}.png?{q}"
            return (tr("<h2>{title}</h2><figure><a "
                       "href=\"{src}\"{NEW_TAB}><img src=\"{src}\" "
                       "alt=\"{title}\"></a><figcaption>{caption} <a "
                       "class=\"dl\" href=\"{src}&amp;dl=1\" "
                       "download=\"meteor_{name}_{stem}.png\">Download "
                       "PNG</a></figcaption></figure>", title=title, src=src,
                       NEW_TAB=NEW_TAB, caption=caption, name=name, stem=stem))

        if not meteors and not hours:
            body += (tr("<p class=\"note\">In this period there was neither "
                        "observation nor a meteor.</p>"))
        else:
            body += figure(
                "timeline", tr("Timeline"),
                tr("One bar per hour, stacked by class, as counted. Gray: "
                   "not observed (less than {x} % of the hour in the "
                   "archive).", x=int(MIN_COVERAGE * 100)))
            body += figure(
                "days", tr("Days overlaid"),
                tr("One line per observed day over the time of day, scaled "
                   "to the full hour. The thick line is the mean: all "
                   "meteors of an hour divided by the total observing time "
                   "of that hour."))
            body += figure(
                "colorgramme", tr("Colorgramme"),
                tr("Days vertically, hours horizontally, color = meteors "
                   "counted. Gray: not observed")
                + ("." if window.whole_days
                   else tr(" or outside the selected time.")))
            if meteors:
                body += figure(
                    "distributions", tr("Distributions"),
                    tr("SNR, duration and peak frequency (the Doppler "
                       "shift against the beacon) as histograms, stacked "
                       "by class, with median; bottom right duration "
                       "against SNR, one circle per meteor. Duration "
                       "counts in whole spectrogram rows (about 0.085 s), "
                       "each bar is one row; everything above 2.5 s is "
                       "collected in the last bar."))
            if meteors:
                body += figure(
                    "series", tr("SNR and duration over time"),
                    tr("Top: the SNR, bottom: the duration (logarithmic). "
                       "The orange line is the median per time bin, the "
                       "band around it the middle half of the meteors; "
                       "both only from 5 meteors per bin. The dots are the "
                       "individual meteors. When line and band rise, "
                       "stronger and longer echoes are coming in, as "
                       "during a shower; when they lie flat at the very "
                       "bottom, there are almost only weak, short echoes "
                       "just above the threshold."))
            body += self._shower(r, figure)
            body += self._rejected(window, figure)
            minutes = self.charts.noise_minutes(window)
            if minutes:
                body += figure(
                    "noise", "Noise Floor",
                    tr("Top: the noise floor per minute with the span from "
                       "the quietest to the loudest row, below it the "
                       "impulses per minute; from two days on also the "
                       "grid of days &times; hours and the diurnal curve. "
                       "A drop in the meteor rate with a high noise floor "
                       "or many impulses at the same time comes from the "
                       "receiver, not from the sky."))
            else:
                body += (tr("<h2>Noise Floor</h2><p class=\"note\">No noise "
                            "series is stored for this period.</p>"))
            body += self._compare(window, figure)
            body += self._rmob(first, last)
            body += (tr("<p class=\"note\">The numbers behind the charts: <a "
                        "href=\"/statistics/hours.csv?{q}\" "
                        "download=\"meteor_hours_{stem}.csv\">per hour</a> "
                        "(class, observing time, scaled rate) and <a "
                        "href=\"/statistics/events.csv?{q}\" "
                        "download=\"meteor_events_{stem}.csv\">per "
                        "meteor</a> (time, class, SNR, duration, "
                        "frequency, drift, bandwidth), each as CSV.</p>", q=q,
                        stem=stem))
        sub = f"{window.label()} (UTC)"
        return self.frame("/statistics", tr("Statistics"), sub, body)


# -- HTTP ------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "meteorscan-web"
    pages: Pages
    lan_only = True

    def log_message(self, fmt, *args) -> None:
        # No log entry per request: the server runs for weeks, and a status
        # page that reports every 15 s would flood any log.
        pass

    def _allowed(self) -> bool:
        if not self.lan_only or lan_client(self.client_address[0]):
            return True
        self.send_error(HTTPStatus.FORBIDDEN, tr("home network only"))
        return False

    def _send(self, body: str | bytes, ctype="text/html; charset=utf-8",
              status=HTTPStatus.OK) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._allowed():
            return
        parts = urlsplit(self.path)
        path, query = parts.path, parts.query
        try:
            if path == "/":
                self._send(self.pages.status())
            elif path == "/status.json":
                state = self.pages.station.status()
                state["report"] = self.pages.job.state()
                self._send(json.dumps(state), "application/json")
            elif path == "/days":
                self._send(self.pages.days())
            elif path.startswith("/day/") and _DATE.match(path[5:]):
                self._send(self.pages.day(path[5:]))
            elif path == "/reports":
                self._send(self.pages.reports())
            elif path == "/statistics":
                self._send(self.pages.statistics(parse_qs(query)))
            elif path.startswith("/statistics/"):
                self._stats_file(path[len("/statistics/"):], parse_qs(query))
            elif path.startswith("/file/"):
                self._file(unquote(path[len("/file/"):]))
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError):
            pass        # the browser has left the page
        except sqlite3.OperationalError as exc:
            self._send(tr("Database not readable right now: {exc}",
                          exc=_esc(exc)),
                       status=HTTPStatus.SERVICE_UNAVAILABLE)

    def do_POST(self) -> None:
        if not self._allowed():
            return
        if urlsplit(self.path).path != "/reports":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        # Only forms from this page itself.  Otherwise any foreign web page
        # opened by someone in the home network could trigger reports.
        own = f"http://{self.headers.get('Host', '')}"
        origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
        if not origin or not (origin == own or origin.startswith(own + "/")):
            self.send_error(HTTPStatus.FORBIDDEN, tr("foreign origin"))
            return
        size = min(int(self.headers.get("Content-Length") or 0), 4096)
        form = parse_qs(self.rfile.read(size).decode("utf-8", "replace"))
        # Several fields are named "day" (buttons and input field): the
        # first one that is not empty wins.
        day_name = next((t.strip() for t in form.get("day", []) if t.strip()), "")
        note = self.pages.job.start(day_name)
        self._send(self.pages.reports(f"{day_name or '(empty)'}: {note}"))

    def _stats_file(self, name: str, query: dict) -> None:
        """Chart or hourly table of the statistics.

        ``dl=1`` sends it as an attachment: then even a browser that does
        not know the ``download`` attribute saves it instead of displaying
        it.
        """
        window, _ = stats_range(query)
        stem = window.stem
        charts = self.pages.charts
        if name == "hours.csv":
            data = charts.range(window).csv().encode("utf-8")
            ctype, fname = "text/csv; charset=utf-8", f"meteor_hours_{stem}.csv"
        elif name == "rmob.txt":
            raw = (query.get("month") or [""])[0]
            hit = re.fullmatch(r"(\d{4})-(\d{2})", raw)
            if not hit or not 1 <= int(hit[2]) <= 12:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            y, m = int(hit[1]), int(hit[2])
            data = charts.rmob(y, m).encode("ascii")
            ctype, fname = "text/plain; charset=ascii", f"RMOB{m:02d}{y:04d}.TXT"
        elif name == "rejected.csv":
            rj = rejected(charts.db_path, window)
            data = rejected_csv(rj or {k: [] for k in (
                "utc", "kind", "reason", "snr", "duration", "freq", "slope",
                "bandwidth", "aircraft")}).encode("utf-8")
            ctype = "text/csv; charset=utf-8"
            fname = f"meteor_rejected_{stem}.csv"
        elif name == "events.csv":
            data = events_csv(events(charts.db_path, window)).encode()
            ctype = "text/csv; charset=utf-8"
            fname = f"meteor_events_{stem}.csv"
        elif name.endswith(".png") and name[:-4] in CHARTS:
            try:
                data = charts.png(name[:-4], window)
            except KeyError:              # no noise series in the period
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype, fname = "image/png", f"meteor_{name[:-4]}_{stem}.png"
        else:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if ((query.get("dl") or [""])[0] == "1"
                or name.endswith((".csv", ".txt"))):
            self.send_header("Content-Disposition",
                             f'attachment; filename="{fname}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _file(self, rel: str) -> None:
        path = self.pages.station.resolve_file(rel)
        if path is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        # Byte ranges: Safari and iOS play audio only if the server supports
        # them - otherwise the player simply stays gray.
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        partial = rng is not None and size > 0
        if partial:
            a, b = rng.groups()
            if a:
                start = int(a)
                end = min(int(b), size - 1) if b else size - 1
            elif b:
                start = max(0, size - int(b))
            if start > end or start >= size:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT if partial
                           else HTTPStatus.OK)
        self.send_header("Content-Type", SERVED[path.suffix.lower()])
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                chunk = fh.read(min(262_144, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def make_server(station: Station, job: ReportJob, host: str, port: int,
                lan_only: bool = True) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,),
                   {"pages": Pages(station, job), "lan_only": lan_only})
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    server_cls = type("Server", (ThreadingHTTPServer,),
                      {"address_family": family, "daemon_threads": True})
    return server_cls((host, port), handler)


def _lan_address() -> str | None:
    """Own address in the home network, for the start message.

    A UDP connect sends no packet, it only asks the routing table.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def serve(cfg, config: str | None, host: str | None = None,
          port: int | None = None) -> int:
    station = Station(cfg)
    if not station.db_path.exists():
        print((f"Note: {station.db_path} does not exist (yet) - the "
              "pages stay empty until the scanner writes the first "
              "event"))
    host = cfg.web.host if host is None else host
    port = cfg.web.port if port is None else port
    job = ReportJob(daily_command(config, str(station.reports_dir)))
    try:
        server = make_server(station, job, host, port, cfg.web.lan_only)
    except OSError as exc:
        print((f"Port {port} on {host or 'all addresses'} is not "
              f"available: {exc}"))
        return 1
    sched = Scheduler(station, job, cfg.web.daily_at, cfg.web.report_every)
    threading.Thread(target=sched.run_forever, daemon=True).start()
    shown = host if host not in ("", "0.0.0.0", "::") else _lan_address()
    print(f"WebUI: http://{shown or 'localhost'}:{port}/", flush=True)
    name = socket.gethostname()
    if shown and not name.endswith(".local"):
        name += ".local"
    print(f"       http://{name}:{port}/  (Bonjour name)", flush=True)
    if cfg.web.lan_only:
        print("Only requests from the home network are answered.", flush=True)
    plan = []
    if cfg.web.daily_at:
        plan.append(f"previous day daily from {cfg.web.daily_at} UTC")
    if cfg.web.report_every:
        plan.append(f"today every {cfg.web.report_every:g} min")
    print("Daily report: " + (", ".join(plan) if plan else "on request only")
          + f" -> {station.reports_dir}", flush=True)
    print("Stop with Ctrl-C", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0

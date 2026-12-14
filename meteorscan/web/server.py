"""HTTP-Server der Weboberflaeche - nur Standardbibliothek.

Bewusst ohne Framework: der Server laeuft dauerhaft neben dem Scanner auf
einem Rechner, der nicht ihm allein gehoert.  Jede zusaetzliche Abhaengigkeit
waere eine weitere Stelle, an der ein Update den Nachtlauf stoert.

Geschrieben wird nur an einer Stelle: ein Tagesbericht auf Knopfdruck.  Der
laeuft als eigener Prozess mit niedriger Prioritaet, damit er dem Empfang
keine Rechenzeit wegnimmt, und immer nur einer zur Zeit.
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

from ..report.counts import METEOR_KINDS
from ..report.theme import resolve as resolve_theme
from .stats import (CHARTS, MAX_COMPARE, MAX_DAYS, MIN_COVERAGE, Charts,
                    events, events_csv, rejected, rejected_csv)

#: Nur diese Endungen werden ausgeliefert.  Der Ereignisordner enthaelt
#: auch iq.npz mit fast einem Megabyte je Ereignis - das braucht im
#: Browser niemand, und der Bericht ist die Stelle fuer Rohdaten.
SERVED = {".png": "image/png", ".wav": "audio/wav",
          ".html": "text/html; charset=utf-8",
          ".json": "application/json", ".csv": "text/csv; charset=utf-8"}

#: So alt darf die Archivdatei der laufenden Stunde sein, bevor der Scanner
#: als stehend gilt.  Der Schreiber puffert 128 Zeilen, also rund 11 s;
#: 30 s lassen Luft fuer einen langsamen Flush, ohne einen echten
#: Ausfall lange zu verschweigen.
ARCHIVE_STALE = 30.0
#: Ohne Archiv bleibt nur die Noise-Reihe, die einmal je Minute schreibt.
NOISE_STALE = 180.0

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def lan_client(address: str) -> bool:
    """Gehoert die Gegenstelle zum Heimnetz?

    Geprueft wird die Absenderadresse, nicht die Bindung des Servers: ein
    versehentlich weitergeleiteter Port am Router kommt dann zwar durch,
    wird aber mit einer oeffentlichen Absenderadresse abgewiesen.
    """
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


def _de_date(iso: str) -> str:
    """2026-12-12 -> 12.12.2026 - so, wie es im Bericht auch steht."""
    return f"{iso[8:10]}.{iso[5:7]}.{iso[0:4]}"


def _de(stamp: datetime) -> str:
    return stamp.strftime("%d.%m.%Y %H:%M")


def _utc(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


class Station:
    """Alles, was die Oberflaeche ueber die Station wissen kann - lesend."""

    def __init__(self, cfg, root: str | Path | None = None) -> None:
        self.cfg = cfg
        # Die Pfade in events.db sind relativ zum Projektverzeichnis; der
        # Server muss also von dort aus laufen wie der Scanner selbst.
        self.root = Path(root or Path.cwd()).resolve()
        self.events_dir = (self.root / cfg.record.directory).resolve()
        self.db_path = self.events_dir / "events.db"
        self.archive_dir = ((self.root / cfg.archive.directory).resolve()
                            if cfg.archive.enabled else None)
        self.reports_dir = (self.root / cfg.web.reports).resolve()
        self.log_path = (self.root / cfg.web.log) if cfg.web.log else None

    # -- Datenbank ---------------------------------------------------------

    def _db(self) -> sqlite3.Connection | None:
        if not self.db_path.exists():
            return None
        # mode=ro: der Server darf die Datenbank nie anlegen oder sperren.
        # Die Abfragen dauern Millisekunden; der Rekorder wartet bis zu
        # fuenf Sekunden auf eine Sperre, kommt also immer durch.
        db = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True,
                             timeout=2.0)
        db.row_factory = sqlite3.Row
        return db

    def events(self, day: str | None = None, limit: int = 30,
               meteors: bool | None = True,
               since: str | None = None) -> list[dict]:
        """Ereignisse, neuestes zuerst.

        ``meteors=True`` ist dieselbe Auswahl wie im Tagesbericht: nur
        ``METEOR_KINDS``.  Flugzeuge, Stoertraeger und Breitbandstoerungen
        stehen dort unter "Aussortiert" - die Oberflaeche zeigt sie nur,
        wenn ausdruecklich nach ihnen gefragt wird (``False``), und
        ``None`` liefert alles.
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
        """Meteore je UTC-Stunde eines Tages - die Liveansicht der Rate."""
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
        """Meteore je Stunde fuer die letzten 24 Stunden, aelteste zuerst.

        Rollend statt ab Mitternacht, damit Diagramm, Kacheln und Galerie
        denselben Zeitraum zeigen.  Die laufende Stunde ist die letzte.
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
        """``(Tag, Meteore, aussortiert)``, neuester zuerst."""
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
        """Erster und letzter Tag mit einem Meteor."""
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

    # -- Lebenszeichen -----------------------------------------------------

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
        """Letzte Zeilen des laufenden Abschnitts, Watchdog-Zahl, Startzeit.

        Nur der Abschnitt seit dem letzten Start zaehlt: ein Neustart der
        Quelle im August sagt nichts ueber die Nacht von heute.
        """
        if self.log_path is None or not self.log_path.is_file():
            return [], 0, None
        # Das Protokoll waechst ueber Monate - nur das Ende lesen.
        with open(self.log_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 256_000))
            text = fh.read().decode("utf-8", "replace")
        section = text.split("\n=====")[-1].splitlines()
        started = None
        if section and section[0].strip().endswith("====="):
            # Kopfzeile des Startobjekts: "===== 2026-12-12 17:16:23 UTC ====="
            found = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})", section[0])
            if found:
                started = f"{_de_date(found.group(1))} {found.group(2)}"
            section = section[1:]
        watchdog = sum("[watchdog]" in s and "neu gestartet" in s
                       for s in section)
        return section[-lines:], watchdog, started

    def status(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        today = datetime.fromtimestamp(now, tz=timezone.utc)
        hour_ago = today - timedelta(hours=1)
        day_ago = today - timedelta(hours=24)
        # Die Zeitraeume stehen ausgeschrieben mit drin: eine Zahl ohne
        # "seit wann" ist auf einer Seite, die man irgendwann aufruft, nicht
        # zu deuten.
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
                    row = None      # alte Datenbank ohne Noise-Reihe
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

        # Das Archiv ist das ehrlichere Lebenszeichen: es schreibt jede Zeile,
        # die Noise-Reihe nur eine Minute im Nachhinein.
        if out["archive"] is not None and self.archive_dir is not None:
            out["live"] = out["archive"]["age"] < ARCHIVE_STALE
        elif out["noise"] is not None:
            out["live"] = out["noise"]["age"] < NOISE_STALE
        out["log"], out["watchdog"], out["started"] = self.log_tail()
        return out

    # -- Dateien -----------------------------------------------------------

    def resolve_file(self, rel: str) -> Path | None:
        """Pfad aus der URL - nur innerhalb der freigegebenen Ordner.

        ``config.toml`` liegt eine Ebene ueber ``events/``; ein ``..`` in
        der Adresse darf dort nicht hinkommen.  Deshalb wird erst aufgeloest
        und dann geprueft, nicht umgekehrt.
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
        return sorted(self.reports_dir.glob("tagesbericht_*.html"),
                      reverse=True)


class ReportJob:
    """Ein Tagesbericht auf Knopfdruck, hoechstens einer zur Zeit."""

    def __init__(self, command) -> None:
        #: ``command(tag) -> list[str]``; austauschbar fuer den Selbsttest.
        self.command = command
        self._lock = threading.Lock()
        self.running: str | None = None
        self.started = 0.0
        self.last: dict | None = None

    @staticmethod
    def valid(tag: str) -> bool:
        return tag in ("heute", "gestern") or bool(_DATE.match(tag))

    def start(self, tag: str) -> str:
        if not self.valid(tag):
            return "ungueltiger Tag"
        with self._lock:
            if self.running:
                return f"laeuft schon ({self.running})"
            self.running, self.started = tag, time.time()
        threading.Thread(target=self._run, args=(tag,), daemon=True).start()
        return "gestartet"

    def _run(self, tag: str) -> None:
        try:
            done = subprocess.run(self.command(tag), capture_output=True,
                                  text=True, timeout=3600)
            lines = [s for s in (done.stdout + done.stderr).splitlines() if s]
            result = {"tag": tag, "ok": done.returncode == 0,
                      "text": lines[-3:]}
        except (OSError, subprocess.SubprocessError) as exc:
            result = {"tag": tag, "ok": False, "text": [str(exc)]}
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
    """Berichte ohne Knopfdruck.

    Der Vortag wird einmal nach ``daily_at`` (UTC) geschrieben - das ist der
    Bericht fuers Archiv, mit vollstaendiger Nacht.  Ein laufender Bericht
    fuer heute ist nur auf Wunsch dabei (``report_every`` Minuten): er wird
    bei jedem Lauf komplett neu gerechnet und gleich wieder ueberholt.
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
        # Ist der Bericht von gestern schon da, nicht nach jedem Neustart
        # des Servers noch einmal rechnen.
        yesterday = (datetime.now(timezone.utc).date()
                     - timedelta(days=1)).isoformat()
        if (station.reports_dir / f"tagesbericht_{yesterday}.html").exists():
            self._done_for = yesterday

    def tick(self, now: datetime | None = None) -> str | None:
        """Einmal pruefen und hoechstens einen Bericht anstossen."""
        now = now or datetime.now(timezone.utc)
        if self.job.state()["running"]:
            return None
        if self.daily_at and now.hour * 60 + now.minute >= self._at:
            yesterday = (now.date() - timedelta(days=1)).isoformat()
            if self._done_for != yesterday:
                self._done_for = yesterday
                # Datum ausschreiben statt "gestern": laeuft der Bericht
                # ueber Mitternacht, meinte "gestern" sonst einen anderen Tag.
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
            except Exception as exc:          # Server soll weiterlaufen
                print(f"[web] Zeitplan: {exc}", flush=True)
            time.sleep(interval)


def daily_command(config: str | None, reports: str):
    """Aufruf fuer einen Bericht - derselbe wie von der Kommandozeile."""
    def build(tag: str) -> list[str]:
        cmd = [sys.executable, "-m", "meteorscan"]
        if config:
            cmd += ["--config", config]
        cmd += ["--daily", "--daily-date", tag, "--report-out", reports]
        # nice: der Bericht rechnet bei einem vollen Tag eine Minute lang
        # Spektrogramme durch - der Empfang soll davon nichts merken.
        nice = shutil.which("nice")
        return ([nice, "-n", "15"] + cmd) if nice else cmd
    return build


# -- Seiten ----------------------------------------------------------------
#
# Kopf, Kacheln, Stilblatt, Logo und Favicon kommen aus dem Tagesbericht
# selbst, nicht aus einer Kopie: so sehen Bericht und Oberflaeche auch nach
# der naechsten Aenderung am Bericht noch gleich aus.  report.daily laedt
# matplotlib erst beim Zeichnen, der Import kostet also nichts.

#: Was nur die Oberflaeche braucht - alles andere steht im Stilblatt des
#: Berichts.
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
form.make button, form.make input { font: inherit; font-size: 13px;
        border-radius: 8px; padding: 7px 14px; border: 1px solid var(--line); }
form.make button { background: var(--surface2); color: var(--text);
        cursor: pointer; }
form.make button:hover { border-color: var(--accent); color: var(--accent); }
form.make button.main { background: var(--accent); color: var(--on-accent);
        border-color: var(--accent); }
form.make input { background: var(--surface); color: var(--text);
        width: 9.5em; }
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
      s.live ? 'empf\\u00e4ngt' : 'steht';
  } catch (e) {}
}
setInterval(upd, 15000);
// Balken und Karten alle fuenf Minuten neu - aber nicht, waehrend gerade
// ein Echo laeuft oder die Grossansicht offen ist.
setInterval(() => {
  const box = document.getElementById('lightbox');
  if (document.querySelector('.playing') || (box && !box.hidden)) return;
  location.reload();
}, 300000);
"""


#: Tagesberichte oeffnen in einem eigenen Tab: sie sind gross (bis 66 MB)
#: und brauchen eine Weile zum Laden - die Liveansicht soll dabei offen
#: bleiben und weiter nachladen.
NEW_TAB = ' target="_blank" rel="noopener"'


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _clock(utc: str) -> str:
    return utc[11:19]


def _shot(ev: dict, root: Path) -> str:
    """Karte wie im Tagesbericht.

    Gleicher Aufbau wie dort, damit dasselbe Skript die Grossansicht,
    die Metadaten und den Ton bedient.  Nur stehen hier Adressen statt
    eingebetteter Daten - die Seite bleibt klein, der Browser laedt Bild
    und Ton erst, wenn sie gebraucht werden.
    """
    from ..report.daily import (ICON_DOWN, ICON_INFO, ICON_PLAY, ICON_STOP,
                                ICON_WAV, KIND_LABELS, EventRow, _facts_table, _kind_var)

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
             f'title="Metadaten anzeigen" aria-label="Metadaten">'
             f'{ICON_INFO}</button>']
    track = ""
    if ev["wav"]:
        tools.append(f'<button class="tool js-play" type="button" '
                     f'title="Aufnahme abspielen" aria-label="Abspielen">'
                     f'<span class="go">{ICON_PLAY}</span>'
                     f'<span class="stop">{ICON_STOP}</span></button>')
        track = (f'<audio preload="none" '
                 f'src="/datei/{path}/audio.wav"></audio>')
        # Die volle Aufnahme aus dem Ereignisordner, nicht beschnitten
        tools.append(f'<a class="tool js-wav" href="#" '
                     f'data-name="meteor_{utc:%Y-%m-%d_%H%M%S}_{ev["id"]}.wav" '
                     f'title="Aufnahme herunterladen" '
                     f'aria-label="Aufnahme herunterladen">{ICON_WAV}</a>')
    img = ""
    if ev["png"]:
        img = f'<img loading="lazy" src="/datei/{path}/spectro.png" alt="">'
        name = f"meteor_{utc:%Y-%m-%d_%H%M%S}_{ev['id']}.png"
        tools.append(f'<a class="tool js-dl" href="#" data-name="{name}" '
                     f'title="Bild herunterladen" '
                     f'aria-label="Herunterladen">{ICON_DOWN}</a>')
    return (f'<div class="shot">{img}<div class="meta">'
            f'<b>{utc:%d.%m.%Y %H:%M:%S} UTC</b> &middot; '
            f'<span style="color:{_kind_var(kind)}">'
            f'{_esc(KIND_LABELS.get(kind, kind))}</span>'
            f'<span class="eid">#{ev["id"]}</span><br>'
            f'{ev["peak_snr_db"]:.1f} dB &middot; {ev["duration"]:.2f} s'
            f' &middot; {ev["peak_freq"]:+.1f} Hz &middot; '
            f'{ev["doppler_slope"]:+.1f} Hz/s</div>'
            f'<div class="tools">{"".join(tools)}</div>'
            f'<div class="facts" hidden>{_facts_table(row)}</div>'
            f'{track}</div>')


#: Unter jeder Galerie, wie im Tagesbericht.
_LB_HINT = ('<p class="lb-hint">Bild anklicken f&uuml;r die Gro&szlig;ansicht '
            '&ndash; dort bl&auml;ttern mit &lsaquo; &rsaquo; oder den '
            'Pfeiltasten, schlie&szlig;en mit X oder Esc. Die Symbole zeigen '
            'die Metadaten, spielen die Aufnahme ab, laden sie als WAV '
            'herunter und laden das Bild herunter.</p>')


def _gallery(events: list[dict], root: Path) -> str:
    if not events:
        return '<p class="note">Noch keine Ereignisse.</p>'
    return ('<div class="gallery">' + "".join(_shot(e, root) for e in events)
            + "</div>" + _LB_HINT)


def stats_range(query: dict, station: "Station") -> tuple:
    """Zeitraum aus ``?von=&bis=``; ohne Angabe die letzten sieben Tage.

    Was nicht passt, wird zurechtgerueckt statt abgewiesen - mit einem
    Hinweis, damit niemand eine andere Zahl liest, als er gefragt hat.
    """
    today = datetime.now(timezone.utc).date()
    note = ""

    def day(name: str, default):
        nonlocal note
        raw = (query.get(name) or [""])[0].strip()
        if not raw:
            return default
        try:
            return date.fromisoformat(raw)
        except ValueError:
            note = f"Unlesbares Datum '{raw}' - stattdessen {default:%d.%m.%Y}."
            return default

    last = day("bis", today)
    first = day("von", last - timedelta(days=6))
    if first > last:
        first, last = last, first
    if (last - first).days + 1 > MAX_DAYS:
        first = last - timedelta(days=MAX_DAYS - 1)
        note = (f"Hoechstens {MAX_DAYS} Tage auf einmal - gezeigt ab "
                f"{first:%d.%m.%Y}.")
    return first, last, note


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
        # Logo und Favicon einmal beim Start einbetten: sie aendern sich
        # nicht, und jede Seite liefe sonst erneut durch base64 und PIL.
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
        except Exception:             # Icon ist Zierde, kein Grund zu sterben
            self.favicon = ""
        # Grossansicht samt Skript unveraendert aus dem Tagesbericht; ohne
        # Galerie auf der Seite kehrt das Skript sofort zurueck.
        self.lightbox = lightbox_markup()
        self.script = SCRIPT
        self.who = _station_block(cfg.station)
        # Diagramme der Statistik in der Grundpalette der Seite.  Bei
        # "auto" folgen sie nicht dem Hell/Dunkel-Wechsel - ein PNG kann
        # das nicht, und zwei Saetze je Abruf zu zeichnen lohnt nicht.
        self.charts = Charts(station.db_path,
                             station.archive_dir or station.root / "archive",
                             base, cfg.ui.colormap)
        st = cfg.station
        self.name = st.name or ""
        freq = f"{cfg.radio.signal_freq / 1e6:.3f}".replace(".", ",") + " MHz"
        self.bake = " ".join(t for t in (_esc(st.beacon or ""), freq) if t)

    def frame(self, active: str, title: str, sub: str, body: str,
              script: str = "") -> str:
        links = (("/", "Live"), ("/tage", "Tage"), ("/statistik", "Statistik"),
                 ("/berichte", "Berichte"))
        nav = "".join(f'<a href="{h}"{" class=on" if h == active else ""}>'
                      f"{t}</a>" for h, t in links)
        head = (f"<header>{self.logos}"
                f"<h1>Meteor-Scatter &middot; {title}<small>{sub}</small></h1>"
                + (f'<div class="who">{self.who}</div>' if self.who else "")
                + "</header>")
        page = f"Meteor-Scatter {title}" + (f" &middot; {_esc(self.name)}"
                                            if self.name else "")
        foot = ("<footer>meteorscan Weboberfl&auml;che &middot; liest nur, "
                "der Empfang l&auml;uft unabh&auml;ngig davon &middot; "
                "alle Zeiten UTC</footer>")
        return ("<!doctype html>\n<html lang=\"de\">\n<head>\n"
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
                + ("empf&auml;ngt" if s["live"] else "steht") + "</span>")
        chips = " ".join(_kind_chip(k, n)
                         for k, n in sorted(s["kinds_24h"].items())
                         if k in METEOR_KINDS)
        tiles = [
            _tile("Scanner", live,
                  (f'Archiv vor <span data-k="archive.age">{arch["age"]:.0f}'
                   f"</span> s geschrieben") if arch else "kein Archiv"),
            _tile("Meteore, letzte 24 h",
                  f'<span data-k="total_24h">{s["total_24h"]}</span>',
                  f'seit <span data-k="since_24h">{s["since_24h"]}</span> UTC'
                  + (f"<br>{chips}" if chips else ""), accent=True),
            _tile("Meteore, letzte Stunde",
                  f'<span data-k="last_hour">{s["last_hour"]}</span>',
                  f'seit <span data-k="since_1h">{s["since_1h"][-5:]}</span>'
                  " UTC"),
            _tile("Noise Floor",
                  f'<span data-k="noise.floor_db">'
                  f'{noise["floor_db"]:.1f}</span><em> dBFS</em>'
                  if noise else "&ndash;",
                  (f'Mittel der Minute <span data-k="noise.minute">'
                   f'{noise["minute"]}</span> UTC') if noise else ""),
            _tile("Watchdog", f'<span data-k="watchdog">{s["watchdog"]}</span>',
                  "Neustarts der Quelle seit Scannerstart"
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
            body += ("<h2>Meteore je Stunde, letzte 24 Stunden</h2><figure>"
                     f'<div class="bars">{bars}</div><figcaption>Stunden in '
                     f"UTC, von {_de_date(first[:10])} {first[11:13]}:00 bis "
                     "zur laufenden Stunde (rechts, hervorgehoben). Den "
                     "Tagesverlauf mit Messzeit zeigt der Tagesbericht."
                     "</figcaption></figure>")
            recent = self.station.events(
                limit=self.station.cfg.web.recent,
                since=(now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S"))
            shown = (f"die {len(recent)} neuesten" if len(recent) < s["total_24h"]
                     else "alle")
            body += ("<h2>Meteore der letzten 24 Stunden</h2>"
                     f'<p class="note">Seit {s["since_24h"]} UTC, {shown}, '
                     "neueste zuerst. &Auml;ltere Tage unter "
                     '<a href="/tage">Tage</a>.</p>'
                     + _gallery(recent, self.station.root))
        else:
            # Ein leeres Diagramm mit 24 Nullen sieht nach Messung aus, sagt
            # aber nichts - eine Zeile mit dem Zeitraum reicht.
            body += "<h2>Letzte 24 Stunden</h2>"
            text = f'Kein Meteor seit {s["since_24h"]} UTC.'
            last = self.station.events(limit=1)
            if last:
                ev = last[0]
                text += (f' Der letzte war am <a href="/tag/{_esc(ev["utc"][:10])}">'
                         f'{_de_date(ev["utc"][:10])}</a> um '
                         f'{ev["utc"][11:16]} UTC (#{ev["id"]}).')
            text += ' &Auml;ltere Tage unter <a href="/tage">Tage</a>.'
            body += f'<p class="note">{text}</p>'

        if s["log"]:
            title = ("Protokoll seit Scannerstart " + s["started"] + " UTC"
                     if s["started"] else "Protokoll seit dem letzten Start")
            body += (f"<h2>{title}</h2>"
                     '<pre class="log">' + _esc("\n".join(s["log"]))
                     + "</pre>")
        sub = (f'Stand <span data-k="utc">{_esc(s["utc"])}</span> UTC'
               + (f" &middot; {self.bake}" if self.bake else ""))
        return self.frame("/", "Live", sub, body, _STATUS_JS)

    def days(self) -> str:
        rows = self.station.days()
        reports = {p.name for p in self.station.reports()}
        body = ('<h2>Tage mit Ereignissen</h2><div class="panel"><table>'
                "<thead><tr><th>Tag (UTC)</th><th>Meteore</th>"
                "<th>aussortiert</th><th>Tagesbericht</th></tr></thead>"
                "<tbody>")
        for day, meteors, rejected in rows:
            rep = f"tagesbericht_{day}.html"
            link = (f'<a href="/datei/{_esc(self._rel(rep))}"'
                    f'{NEW_TAB}>&ouml;ffnen</a>'
                    if rep in reports else "&ndash;")
            body += (f'<tr><td><a href="/tag/{day}">{day}</a></td>'
                     f"<td>{meteors}</td><td>{rejected}</td><td>{link}</td></tr>")
        body += "</tbody></table></div>"
        sub = f"{len(rows)} Tage" + (f" &middot; {self.bake}" if self.bake
                                     else "")
        return self.frame("/tage", "Tage", sub, body)

    def day(self, day: str) -> str:
        from ..report.daily import KIND_LABELS, _kind_chip, _kind_var, _tile

        meteors = self.station.events(day=day, meteors=True)
        rejected = self.station.events(day=day, meteors=False)
        rep = f"tagesbericht_{day}.html"
        has_report = (self.station.reports_dir / rep).is_file()

        def chips(rows):
            kinds: dict[str, int] = {}
            for r in rows:
                kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
            return " ".join(_kind_chip(k, n) for k, n in sorted(kinds.items()))

        tiles = [_tile("Meteore", str(len(meteors)), chips(meteors),
                       accent=True)]
        if meteors:
            best = max(meteors, key=lambda e: e["peak_snr_db"])
            tiles.append(_tile("St&auml;rkstes Echo",
                               f'{best["peak_snr_db"]:.1f}<em> dB</em>',
                               f'{_clock(best["utc"])} UTC &middot; '
                               f'{best["duration"]:.2f} s'))
        if rejected:
            tiles.append(_tile("Aussortiert", str(len(rejected)),
                               chips(rejected)))
        body = f'<div class="tiles">{"".join(tiles)}</div>'
        if has_report:
            body += (f'<p class="note">Tagesbericht: <a href="/datei/'
                     f'{_esc(self._rel(rep))}"{NEW_TAB}>{rep}</a></p>')
        body += "<h2>Meteore</h2>" + _gallery(meteors, self.station.root)
        if rejected:
            # Wie im Bericht: aussortiert heisst nicht verschwiegen, aber
            # auch nicht in der Galerie - nur als Tabelle zum Nachpruefen.
            body += ("<h2>Aussortiert</h2><details class=\"panel\">"
                     f"<summary>{len(rejected)} Ereignisse, die keine Meteore "
                     "sind &ndash; anzeigen</summary><table><thead><tr>"
                     "<th>Nr.</th><th>UTC</th><th>Klasse</th><th>SNR</th>"
                     "<th>Dauer</th><th>Frequenz</th><th>Drift</th></tr>"
                     "</thead><tbody>")
            for r in sorted(rejected, key=lambda e: e["utc"]):
                body += (f'<tr><td class="eid">#{r["id"]}</td>'
                         f'<td>{_clock(r["utc"])}</td>'
                         f'<td style="color:{_kind_var(r["kind"])}">'
                         f'{_esc(KIND_LABELS.get(r["kind"], r["kind"]))}</td>'
                         f'<td>{r["peak_snr_db"]:.1f} dB</td>'
                         f'<td>{r["duration"]:.2f} s</td>'
                         f'<td>{r["peak_freq"]:+.1f} Hz</td>'
                         f'<td>{r["doppler_slope"]:+.1f} Hz/s</td></tr>')
            body += "</tbody></table></details>"
        try:
            label = datetime.fromisoformat(day).strftime("%d.%m.%Y")
        except ValueError:
            label = day
        sub = f"{label} (UTC)" + (f" &middot; {self.bake}" if self.bake else "")
        return self.frame("/tage", "Tag", sub, body)

    def _rel(self, name: str) -> str:
        path = self.station.reports_dir / name
        return str(path.relative_to(self.station.root))

    def reports(self, note: str = "") -> str:
        st = self.job.state()
        body = "<h2>Neuer Bericht</h2><div class=\"panel\" style=\"padding-bottom:14px\">"
        if note:
            body += f'<p class="note" style="margin:0 0 12px">{_esc(note)}</p>'
        body += ('<form class="make" method="post" action="/berichte">'
                 '<button class="main" name="tag" value="heute">heute</button>'
                 '<button name="tag" value="gestern">gestern</button>'
                 '<input name="tag" placeholder="JJJJ-MM-TT">'
                 "<button>erzeugen</button></form>")
        if st["running"]:
            body += (f'<p class="note">Bericht f&uuml;r {_esc(st["running"])} '
                     f'wird erzeugt (seit {st["since"]:.0f} s) &ndash; Seite '
                     "sp&auml;ter neu laden.</p>")
        elif st["last"]:
            last = st["last"]
            body += (f'<p class="note">Zuletzt {_esc(last["tag"])}: '
                     f'{"fertig" if last["ok"] else "FEHLER"} nach '
                     f'{last["seconds"]:.0f} s &middot; '
                     + _esc(" / ".join(last["text"])) + "</p>")
        cfg = self.station.cfg.web
        plan = []
        if cfg.daily_at:
            plan.append(f"Vortag automatisch ab {_esc(cfg.daily_at)} UTC")
        if cfg.report_every:
            plan.append(f"heute alle {cfg.report_every:g} min")
        body += ('<p class="note">' + ("; ".join(plan) or "Nur auf Knopfdruck")
                 + ". L&auml;uft mit niedriger Priorit&auml;t neben dem "
                 "Empfang; ein voller Tag braucht etwa eine Minute.</p></div>")
        items = self.station.reports()
        body += ('<h2>Vorhandene Berichte</h2><div class="panel"><table>'
                 "<thead><tr><th>Bericht</th><th>Gr&ouml;&szlig;e</th>"
                 "<th>erzeugt</th></tr></thead><tbody>")
        for p in items:
            stat = p.stat()
            when = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
            body += (f'<tr><td><a href="/datei/{_esc(self._rel(p.name))}"'
                     f'{NEW_TAB}>'
                     f"{_esc(p.name)}</a></td>"
                     f"<td>{stat.st_size / 1e6:.1f} MB</td>"
                     f"<td>{when:%Y-%m-%d %H:%M} UTC</td></tr>")
        body += "</tbody></table></div>"
        sub = f"{len(items)} Berichte" + (f" &middot; {self.bake}"
                                          if self.bake else "")
        return self.frame("/berichte", "Berichte", sub, body)

    def _rejected(self, first: date, last: date, figure) -> str:
        """Was der Klassifikator aussortiert hat - oder warum hier nichts steht."""
        from ..report.daily import _kind_chip

        head = "<h2>Aussortiert</h2>"
        rj = rejected(self.charts.db_path, first, last)
        if rj is None:
            return (head + '<p class="note">Aussortiertes wird erst erfasst, '
                    "seit der Scanner mit dem neuen Stand l&auml;uft - die "
                    "Tabelle <code>verworfen</code> legt er beim n&auml;chsten "
                    "Start an. Bis dahin verwirft er Flugzeuge, "
                    "St&ouml;rtr&auml;ger und Breitbandst&ouml;rungen, ohne "
                    "sie irgendwo festzuhalten.</p>")
        since = (f" Erfasst seit {_de(datetime.fromisoformat(rj['since']))} "
                 "UTC." if rj["since"] else "")
        if not len(rj["utc"]):
            return (head + '<p class="note">In diesem Zeitraum wurde nichts '
                    f"aussortiert.{since}</p>")
        kinds = {}
        for k in rj["kind"]:
            kinds[k] = kinds.get(k, 0) + 1
        chips = " ".join(_kind_chip(k, n) for k, n in kinds.items())
        q = f"von={first.isoformat()}&amp;bis={last.isoformat()}"
        stem = f"{first.isoformat()}_{last.isoformat()}"
        return figure(
            "verworfen", "Aussortiert",
            f"<b>{len(rj['utc'])} aussortiert</b> {chips}<br>Oben je Stunde nach Klasse, links unten summiert &uuml;ber die "
            "Tageszeit (Flugzeuge folgen dem Flugplan), rechts unten Dauer "
            "gegen SNR mit den Meteoren blass dahinter - dort sieht man, wo "
            "der Klassifikator knapp entscheidet. Erfasst werden nur "
            "Kennzahlen, kein Bild und kein Ton. Was unter der "
            "Ausl&ouml;seschwelle von 13 dB bleibt, wird gar nicht erst ein "
            f"Ereignis und steht auch hier nicht.{since} "
            f'<a href="/statistik/verworfen.csv?{q}" '
            f'download="meteor_verworfen_{stem}.csv">CSV</a>')

    def _compare(self, first: date, last: date, figure) -> str:
        """Jahresvergleich - oder ein Satz, warum es (noch) keinen gibt."""
        head = "<h2>Jahresvergleich</h2>"
        if (last - first).days + 1 > MAX_COMPARE:
            return (head + '<p class="note">Der Vergleich braucht einen '
                    f"Zeitraum von h&ouml;chstens {MAX_COMPARE} Tagen.</p>")
        years = [y for y, _ in self.charts.windows(first, last)]
        if len(years) < 2:
            return (head + '<p class="note">Derselbe Kalenderzeitraum '
                    "liegt bisher nur aus "
                    + (f"{years[0]}" if years else "keinem Jahr")
                    + " vor. Sobald es ihn aus einem zweiten Jahr gibt, "
                    "stehen die Jahre hier &uuml;bereinander.</p>")
        return figure(
            "jahre", "Jahresvergleich",
            f"Derselbe Kalenderzeitraum aus {len(years)} Jahren "
            f"({', '.join(map(str, years))}), das j&uuml;ngste im Akzent. "
            "Bis drei Tage Stundenraten, dar&uuml;ber Tagesraten, immer "
            "Meteore durch Messzeit; Tage unter einer Stunde Messzeit "
            "bleiben leer.")

    def _rmob(self, first: date, last: date) -> str:
        """Monatsdateien fuer jeden Monat, den der Zeitraum beruehrt."""
        months = []
        y, m = first.year, first.month
        while (y, m) <= (last.year, last.month):
            months.append((y, m))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        if len(months) > 24:
            months = months[-24:]
        links = " ".join(
            f'<a href="/statistik/rmob.txt?monat={y:04d}-{m:02d}" '
            f'download="RMOB{m:02d}{y:04d}.TXT">{m:02d}/{y:04d}</a>'
            for y, m in months)
        return ("<h2>RMOB-Monatsdatei</h2>"
                f'<p class="note">{links}<br>Tage als Zeilen, 24 Stunden '
                "als Spalten, Semikolon als Trenner, immer der volle Monat - "
                "dieselbe Datei wie <code>--report</code> auf der "
                "Kommandozeile. Nicht beobachtete Stunden stehen darin als "
                "0. rmob.org ver&ouml;ffentlicht keine Formatspezifikation: "
                "<b>vor einer Einreichung bitte gegen die aktuellen "
                "Anforderungen des RMOB pr&uuml;fen.</b></p>")

    def statistics(self, query: dict) -> str:
        from ..report.daily import _kind_chip, _tile

        first, last, note = stats_range(query, self.station)
        r = self.charts.range(first, last)
        total = r.total
        meteors = int(total.sum())
        hours = r.hours_observed
        q = f"von={first.isoformat()}&amp;bis={last.isoformat()}"
        stem = f"{first.isoformat()}_{last.isoformat()}"
        today = datetime.now(timezone.utc).date()

        def quick(label: str, a, b) -> str:
            on = " class=on" if (a, b) == (first, last) else ""
            return (f'<a{on} href="/statistik?von={a.isoformat()}'
                    f'&amp;bis={b.isoformat()}">{label}</a>')

        span = self.station.span()
        picks = [quick("Heute", today, today),
                 quick("7 Tage", today - timedelta(days=6), today),
                 quick("30 Tage", today - timedelta(days=29), today),
                 quick("Dieser Monat", today.replace(day=1), today)]
        if span:
            picks.append(quick("Alles", span[0], max(span[1], today)))
        body = (f'<form class="make" method="get" action="/statistik">'
                f'<label>von <input type="date" name="von" '
                f'value="{first.isoformat()}"></label>'
                f'<label>bis <input type="date" name="bis" '
                f'value="{last.isoformat()}"></label>'
                f'<button class="main" type="submit">Anzeigen</button>'
                f'<span class="quick">{"".join(picks)}</span></form>')
        if note:
            body += f'<p class="note">{_esc(note)}</p>'

        # Kennzahlen, jede mit ihrem Zeitraum
        observed_days = int(r.observed.any(axis=1).sum())
        rate = meteors / hours if hours > 0 else 0.0
        peak = ""
        if meteors:
            i, h = np.unravel_index(int(np.argmax(total)), total.shape)
            peak = (f"{int(total[i, h])}",
                    f"{r.days[i]:%d.%m.%Y}, {h:02d}–{h + 1:02d} Uhr UTC")
        chips = " ".join(_kind_chip(k, int(m.sum()))
                         for k, m in r.per_kind.items() if m.sum())
        tiles = [_tile("Meteore", f"{meteors}", chips, accent=True),
                 _tile("Messzeit", f"{hours:.1f} h",
                       f"an {observed_days} von {len(r.days)} Tagen"),
                 _tile("Mittlere Rate", f"{rate:.1f} /h",
                       "Meteore durch Messzeit")]
        if peak:
            tiles.append(_tile("Stärkste Stunde", peak[0], peak[1]))
        body += f'<div class="tiles">{"".join(tiles)}</div>'

        def figure(name: str, title: str, caption: str) -> str:
            src = f"/statistik/{name}.png?{q}"
            return (f"<h2>{title}</h2><figure>"
                    f'<a href="{src}"{NEW_TAB}><img src="{src}" alt="{title}"></a>'
                    f"<figcaption>{caption} "
                    f'<a class="dl" href="{src}&amp;dl=1" '
                    f'download="meteor_{name}_{stem}.png">PNG herunterladen</a>'
                    "</figcaption></figure>")

        if not meteors and not hours:
            body += ('<p class="note">In diesem Zeitraum wurde weder '
                     "beobachtet noch ein Meteor gez&auml;hlt.</p>")
        else:
            body += figure(
                "verlauf", "Verlauf",
                "Jede Stunde ein Balken, gestapelt nach Klasse, so wie "
                "gez&auml;hlt. Grau: nicht beobachtet (weniger als "
                f"{int(MIN_COVERAGE * 100)} % der Stunde im Archiv).")
            body += figure(
                "tage", "Tage &uuml;bereinander",
                "Eine Linie je beobachtetem Tag &uuml;ber der Tageszeit, "
                "auf die volle Stunde hochgerechnet. Die dicke Linie ist "
                "das Mittel: alle Meteore einer Stunde durch die gesamte "
                "Messzeit dieser Stunde.")
            body += figure(
                "colorgramm", "Colorgramm",
                "Tage senkrecht, Stunden waagerecht, Farbe = gez&auml;hlte "
                "Meteore. Grau: nicht beobachtet.")
            if meteors:
                body += figure(
                    "verteilung", "Verteilungen",
                    "SNR, Dauer und Spitzenfrequenz (der Dopplerversatz "
                    "gegen die Bake) als Histogramm, nach Klasse gestapelt, "
                    "mit Median; rechts unten Dauer gegen SNR, je Meteor "
                    "ein Kreis. Die Dauer z&auml;hlt in ganzen "
                    "Spektrogrammzeilen, darum bis 1 s eine Klasse je Zeile.")
            if meteors:
                body += figure(
                    "zeitreihe", "SNR und Dauer &uuml;ber die Zeit",
                    "Jeder Meteor ein Punkt, oben sein SNR, unten seine "
                    "Dauer (logarithmisch), nach Klasse gef&auml;rbt. Ein "
                    "Schauer zeigt sich als H&auml;ufung langer, heller "
                    "Echos; ein Band dicht an der Schwelle eher als "
                    "St&ouml;rung.")
            body += self._rejected(first, last, figure)
            minutes = self.charts.noise_minutes(first, last)
            if minutes:
                body += figure(
                    "rauschen", "Noise Floor",
                    "Oben der Noise Floor je Minute mit der Spanne von der "
                    "ruhigsten bis zur lautesten Zeile, darunter die "
                    "Impulse je Minute; ab zwei Tagen dazu das Raster Tage "
                    "&times; Stunden und der Tagesgang. Ein Einbruch der "
                    "Meteorrate bei gleichzeitig hohem Noise Floor oder "
                    "vielen Impulsen liegt am Empf&auml;nger, nicht am "
                    "Himmel.")
            else:
                body += ('<h2>Noise Floor</h2><p class="note">F&uuml;r '
                         "diesen Zeitraum ist keine Rauschreihe "
                         "gespeichert.</p>")
            body += self._compare(first, last, figure)
            body += self._rmob(first, last)
            body += ('<p class="note">Die Zahlen hinter den Diagrammen: '
                     f'<a href="/statistik/stunden.csv?{q}" '
                     f'download="meteor_stunden_{stem}.csv">je Stunde</a> '
                     "(Klasse, Messzeit, hochgerechnete Rate) und "
                     f'<a href="/statistik/ereignisse.csv?{q}" '
                     f'download="meteor_ereignisse_{stem}.csv">je '
                     "Meteor</a> (Zeit, Klasse, SNR, Dauer, Frequenz, "
                     "Drift, Bandbreite), jeweils als CSV.</p>")
        sub = (f"{first:%d.%m.%Y} – {last:%d.%m.%Y} (UTC)"
               if first != last else f"{first:%d.%m.%Y} (UTC)")
        return self.frame("/statistik", "Statistik", sub, body)


# -- HTTP ------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "meteorscan-web"
    pages: Pages
    lan_only = True

    def log_message(self, fmt, *args) -> None:
        # Kein Protokoll je Abruf: der Server laeuft wochenlang, und eine
        # Statusseite, die sich alle 15 s meldet, wuerde jedes Log fluten.
        pass

    def _allowed(self) -> bool:
        if not self.lan_only or lan_client(self.client_address[0]):
            return True
        self.send_error(HTTPStatus.FORBIDDEN, "nur aus dem Heimnetz")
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
            elif path == "/tage":
                self._send(self.pages.days())
            elif path.startswith("/tag/") and _DATE.match(path[5:]):
                self._send(self.pages.day(path[5:]))
            elif path == "/berichte":
                self._send(self.pages.reports())
            elif path == "/statistik":
                self._send(self.pages.statistics(parse_qs(query)))
            elif path.startswith("/statistik/"):
                self._stats_file(path[len("/statistik/"):], parse_qs(query))
            elif path.startswith("/datei/"):
                self._file(unquote(path[len("/datei/"):]))
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError):
            pass        # Browser hat die Seite verlassen
        except sqlite3.OperationalError as exc:
            self._send(f"Datenbank gerade nicht lesbar: {_esc(exc)}",
                       status=HTTPStatus.SERVICE_UNAVAILABLE)

    def do_POST(self) -> None:
        if not self._allowed():
            return
        if urlsplit(self.path).path != "/berichte":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        # Nur Formulare von dieser Seite selbst.  Sonst koennte jede fremde
        # Webseite, die jemand im Heimnetz aufruft, Berichte anstossen.
        own = f"http://{self.headers.get('Host', '')}"
        origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
        if not origin or not (origin == own or origin.startswith(own + "/")):
            self.send_error(HTTPStatus.FORBIDDEN, "fremde Herkunft")
            return
        size = min(int(self.headers.get("Content-Length") or 0), 4096)
        form = parse_qs(self.rfile.read(size).decode("utf-8", "replace"))
        # Mehrere Felder heissen "tag" (Knoepfe und Eingabefeld): das erste
        # nicht leere gewinnt.
        tag = next((t.strip() for t in form.get("tag", []) if t.strip()), "")
        note = self.pages.job.start(tag)
        self._send(self.pages.reports(f"{tag or '(leer)'}: {note}"))

    def _stats_file(self, name: str, query: dict) -> None:
        """Diagramm oder Stundentabelle der Statistik.

        ``dl=1`` schickt sie als Anhang: dann speichert auch ein Browser,
        der das ``download``-Attribut nicht kennt, statt anzuzeigen.
        """
        first, last, _ = stats_range(query, self.pages.station)
        stem = f"{first.isoformat()}_{last.isoformat()}"
        charts = self.pages.charts
        if name == "stunden.csv":
            data = charts.range(first, last).csv().encode("utf-8")
            ctype, fname = "text/csv; charset=utf-8", f"meteor_stunden_{stem}.csv"
        elif name == "rmob.txt":
            raw = (query.get("monat") or [""])[0]
            hit = re.fullmatch(r"(\d{4})-(\d{2})", raw)
            if not hit or not 1 <= int(hit[2]) <= 12:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            y, m = int(hit[1]), int(hit[2])
            data = charts.rmob(y, m).encode("ascii")
            ctype, fname = "text/plain; charset=ascii", f"RMOB{m:02d}{y:04d}.TXT"
        elif name == "verworfen.csv":
            rj = rejected(charts.db_path, first, last)
            data = rejected_csv(rj or {k: [] for k in (
                "utc", "kind", "grund", "snr", "duration", "freq", "slope",
                "bandwidth", "aircraft")}).encode("utf-8")
            ctype = "text/csv; charset=utf-8"
            fname = f"meteor_verworfen_{stem}.csv"
        elif name == "ereignisse.csv":
            data = events_csv(events(charts.db_path, first, last)).encode()
            ctype = "text/csv; charset=utf-8"
            fname = f"meteor_ereignisse_{stem}.csv"
        elif name.endswith(".png") and name[:-4] in CHARTS:
            try:
                data = charts.png(name[:-4], first, last)
            except KeyError:              # keine Rauschreihe im Zeitraum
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
        # Byte-Bereiche: Safari und iOS spielen Audio nur ab, wenn der
        # Server sie beherrscht - sonst bleibt der Player einfach grau.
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
    """Eigene Adresse im Heimnetz, fuer die Startmeldung.

    UDP-connect schickt kein Paket, es fragt nur die Routingtabelle.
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
        print(f"Hinweis: {station.db_path} gibt es (noch) nicht - die Seiten "
              "bleiben leer, bis der Scanner das erste Ereignis schreibt")
    host = cfg.web.host if host is None else host
    port = cfg.web.port if port is None else port
    job = ReportJob(daily_command(config, str(station.reports_dir)))
    try:
        server = make_server(station, job, host, port, cfg.web.lan_only)
    except OSError as exc:
        print(f"Port {port} auf {host or 'allen Adressen'} nicht frei: {exc}")
        return 1
    sched = Scheduler(station, job, cfg.web.daily_at, cfg.web.report_every)
    threading.Thread(target=sched.run_forever, daemon=True).start()
    shown = host if host not in ("", "0.0.0.0", "::") else _lan_address()
    print(f"WebUI: http://{shown or 'localhost'}:{port}/", flush=True)
    name = socket.gethostname()
    if shown and not name.endswith(".local"):
        name += ".local"
    print(f"       http://{name}:{port}/  (Bonjour-Name)", flush=True)
    if cfg.web.lan_only:
        print("Nur Abrufe aus dem Heimnetz werden beantwortet.", flush=True)
    plan = []
    if cfg.web.daily_at:
        plan.append(f"Vortag taeglich ab {cfg.web.daily_at} UTC")
    if cfg.web.report_every:
        plan.append(f"heute alle {cfg.web.report_every:g} min")
    print("Tagesbericht: " + (", ".join(plan) if plan else "nur auf Knopfdruck")
          + f" -> {station.reports_dir}", flush=True)
    print("Beenden mit Strg-C", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0

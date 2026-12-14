"""Startknopf fuer den Schreibtisch.

Aufgerufen wird der Scanner sonst als ``python -m meteorscan`` aus dem
Projektordner heraus - mit dem richtigen Interpreter, dem richtigen
Arbeitsverzeichnis und der richtigen Konfiguration.  Das ist drei Zeilen
Tipparbeit fuer etwas, das jeden Abend gleich ablaeuft.

Hier entsteht daraus ein Ding zum Anklicken: unter macOS ein Programmpaket
(``.app``), unter Linux eine ``.desktop``-Datei.  Beides sind Textdateien mit
einem Icon daneben - es wird nichts uebersetzt, nichts eingepackt und keine
Kopie des Codes angelegt.  Das Paket zeigt weiterhin auf genau diesen
Projektordner und diesen Interpreter; wird der Code geaendert, laeuft beim
naechsten Start der geaenderte Code.

Der Preis dieser Einfachheit: verschiebt man den Projektordner oder das
Environment, zeigt das Paket ins Leere.  Dann noch einmal ``--make-app``.
"""
from __future__ import annotations

import os
import plistlib
import shlex
import stat
import sys
from pathlib import Path

from . import __version__
from .ui.icon import write_icns, write_png

#: Vorgabename - auch der Name, der im Dock und im Menue erscheint.
APP_NAME = "Meteor-Scanner"


def _identifier(url: str = "") -> str:
    """Umgekehrter Domainname als Bundle-Kennung.

    Aus ``example.org`` wird ``org.example.meteorscan``.  Die Kennung muss nur
    eindeutig sein; macOS merkt sich daran Fensterlagen und Einstellungen.
    """
    host = url.split("://")[-1].strip("/").split("/")[0]
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return "org.meteorscan.scanner"
    return ".".join(reversed(parts)) + ".meteorscan"


def _interpreter(python: str | Path | None) -> Path:
    """Der Interpreter, der *dieses* Environment kennt.

    Bewusst ohne ``resolve()``: in einem venv ist ``bin/python`` ein
    Verweis auf den System-Interpreter, und wer dem Verweis folgt, startet
    Python ohne die Pakete des venv.  Das Startobjekt wuerde dann mit
    "No module named pyqtgraph" abbrechen - erst beim Anklicken, wo keiner
    die Meldung sieht.
    """
    return Path(python) if python else Path(sys.executable).absolute()


def _logfile(log: str | Path | None, workdir: Path) -> Path | None:
    """Protokollpfad absolut machen - relativ zum Arbeitsverzeichnis."""
    if not log:
        return None
    path = Path(log).expanduser()
    return path if path.is_absolute() else (workdir / path)


def _launcher(python: Path, workdir: Path, config: str | None,
              extra: tuple[str, ...], log: Path | None = None,
              awake: bool = False) -> str:
    """Das Startskript: Verzeichnis wechseln, Interpreter starten.

    ``exec`` statt Aufruf, damit kein zusaetzlicher Shell-Prozess stehen
    bleibt - das Programm soll die Prozess-Kennung behalten, an der macOS
    das Fenster dem Paket zuordnet.
    """
    call = [str(python), "-m", "meteorscan"]
    if config:
        call += ["--config", config]
    call += list(extra)

    lines = ["#!/bin/sh",
             "# Erzeugt von meteorscan --make-app; von Hand aenderbar.",
             f"cd {shlex.quote(str(workdir))} || exit 1"]

    if log is not None:
        quoted = shlex.quote(str(log))
        # Angehaengt, nicht ueberschrieben: wer zweimal startet, soll die
        # Nacht davor nicht verlieren.  Die Trennzeile macht die Laeufe im
        # Protokoll wieder auseinanderhaltbar.
        lines += [
            f"printf '\\n===== %s =====\\n' "
            f"\"$(date -u '+%Y-%m-%d %H:%M:%S UTC')\" >> {quoted}",
            f"exec >> {quoted} 2>&1",
        ]

    if awake:
        # -w $$ bindet den Wachhalter an *diesen* Prozess.  Das ``exec``
        # unten behaelt die Kennung, also endet die Sperre genau dann, wenn
        # der Scanner endet - auch beim Absturz.  Ein vorgeschaltetes
        # "caffeinate ... python" taete es auch, machte aber caffeinate zum
        # Hauptprozess und damit das Paket im Dock namenlos.
        lines += ["# Schlaf verhindern, solange der Scanner laeuft",
                  "caffeinate -is -w $$ &"]

    lines.append(f"exec {' '.join(shlex.quote(part) for part in call)} \"$@\"")
    return "\n".join(lines) + "\n"


def make_app(target: str | Path = ".", *, name: str = APP_NAME,
             config: str | None = None, workdir: str | Path | None = None,
             python: str | Path | None = None, url: str = "",
             icon: str | None = None, log: str | Path | None = None,
             awake: bool = False,
             extra: tuple[str, ...] = ()) -> Path:
    """macOS-Programmpaket bauen und den Pfad zurueckgeben."""
    root = Path(target).expanduser()
    if root.suffix != ".app":
        root = root / f"{name}.app"
    contents = root / "Contents"
    macos = contents / "MacOS"
    resources = contents / "Resources"
    for folder in (macos, resources):
        folder.mkdir(parents=True, exist_ok=True)

    workdir = Path(workdir or Path.cwd()).resolve()
    python = _interpreter(python)
    binary = name.lower().replace(" ", "-")

    script = macos / binary
    script.write_text(
        _launcher(python, workdir, config, extra,
                  _logfile(log, workdir), awake),
        encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP
                 | stat.S_IXOTH)

    write_icns(resources / "icon.icns", icon or None)

    plist = {
        "CFBundleName": name,
        "CFBundleDisplayName": name,
        "CFBundleExecutable": binary,
        "CFBundleIconFile": "icon",
        "CFBundleIdentifier": _identifier(url),
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSMinimumSystemVersion": "11.0",
        # Ohne diesen Schluessel zeichnet macOS das Fenster auf einem
        # Retina-Bildschirm doppelt so gross und halb so scharf.
        "NSHighResolutionCapable": True,
        # Der Scanner ist dunkel gehalten; er soll dem Systemthema folgen
        # duerfen und nicht in den hellen Aqua-Modus gezwungen werden.
        "NSRequiresAquaSystemAppearance": False,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    (contents / "PkgInfo").write_text("APPL????", encoding="utf-8")
    return root


def make_desktop_entry(target: str | Path = ".", *, name: str = APP_NAME,
                       config: str | None = None,
                       workdir: str | Path | None = None,
                       python: str | Path | None = None,
                       icon: str | None = None, log: str | Path | None = None,
                       awake: bool = False, comment: str = "",
                       extra: tuple[str, ...] = ()) -> Path:
    """Linux-Starter (``.desktop``) samt Icon danebenlegen.

    ``comment`` ist die Zeile, die der Dateimanager unter dem Namen zeigt.
    Sie kam frueher fest auf GRAVES - wer BRAMS empfaengt, bekam damit
    einen Starter, der etwas anderes behauptet, als er tut.
    """
    root = Path(target).expanduser()
    if root.suffix != ".desktop":
        root = root / f"{name.lower()}.desktop"
    root.parent.mkdir(parents=True, exist_ok=True)

    workdir = Path(workdir or Path.cwd()).resolve()
    python = _interpreter(python)
    image = write_png(root.parent / f"{name.lower()}.png", 256, icon or None)

    call = [str(python), "-m", "meteorscan"]
    if config:
        call += ["--config", config]
    call += list(extra)
    command = " ".join(shlex.quote(part) for part in call)
    logfile = _logfile(log, workdir)
    if logfile is not None:
        command = f"sh -c {shlex.quote(command + f' >> {shlex.quote(str(logfile))} 2>&1')}"
    if awake:
        # systemd-inhibit ist das Gegenstueck zu caffeinate; ohne systemd
        # bleibt der Schalter wirkungslos, darum die Meldung beim Bauen.
        command = ("systemd-inhibit --what=idle:sleep "
                   f"--why={shlex.quote(name)} " + command)
    root.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={name}\n"
        f"Comment={comment or 'Meteor-Scatter-Empfang'}\n"
        f"Exec={command}\n"
        f"Path={workdir}\n"
        f"Icon={image.resolve()}\n"
        "Terminal=false\n"
        "Categories=Science;HamRadio;\n", encoding="utf-8")
    root.chmod(root.stat().st_mode | stat.S_IXUSR)
    return root


def web_label(url: str = "") -> str:
    """Name des Hintergrunddienstes, aus derselben Kennung wie das Paket.

    So heisst der Dienst bei jedem Betreiber nach dessen eigener Domain
    und nicht nach der des Entwicklers - zwei Stationen auf einem Rechner
    kommen sich nicht in die Quere, solange ihre Adressen verschieden sind.
    """
    return _identifier(url) + ".web"


def make_web_service(target: str | Path | None = None, *,
                     config: str | None = None,
                     workdir: str | Path | None = None,
                     python: str | Path | None = None, url: str = "",
                     log: str | Path | None = "web.log") -> tuple[Path, str]:
    """Weboberflaeche als Hintergrunddienst, der mit der Anmeldung startet.

    Unter macOS ein LaunchAgent, unter Linux eine systemd-Benutzereinheit.
    Geschrieben wird nur die Datei - geladen wird sie nicht: das ist ein
    Eingriff ins System, und den soll der Betreiber selbst ausloesen.
    Zurueck kommen Pfad und Name des Dienstes.

    Der Dienst startet nach einem Absturz neu, aber gedrosselt (30 s),
    und laeuft mit niedriger Prioritaet: er liest nur, und der Empfang
    soll von ihm nichts merken.
    """
    workdir = Path(workdir or Path.cwd()).resolve()
    python = _interpreter(python)
    label = web_label(url)
    call = [str(python), "-m", "meteorscan"]
    if config:
        call += ["--config", config]
    call += ["--serve"]
    logfile = _logfile(log, workdir)

    if sys.platform == "darwin":
        out = (Path(target).expanduser() if target else
               Path.home() / "Library" / "LaunchAgents") / f"{label}.plist"
        payload = {"Label": label, "ProgramArguments": call,
                   "WorkingDirectory": str(workdir), "RunAtLoad": True,
                   "KeepAlive": True, "ThrottleInterval": 30, "Nice": 10}
        if logfile is not None:
            payload["StandardOutPath"] = str(logfile)
            payload["StandardErrorPath"] = str(logfile)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(plistlib.dumps(payload))
        return out, label

    out = (Path(target).expanduser() if target else
           Path.home() / ".config" / "systemd" / "user") / f"{label}.service"
    lines = ["[Unit]", "Description=meteorscan web UI", "",
             "[Service]", f"WorkingDirectory={workdir}",
             "ExecStart=" + " ".join(shlex.quote(c) for c in call),
             "Restart=always", "RestartSec=30", "Nice=10"]
    if logfile is not None:
        lines += [f"StandardOutput=append:{logfile}",
                  f"StandardError=append:{logfile}"]
    lines += ["", "[Install]", "WantedBy=default.target", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out, label


def make_launcher(target: str | Path = ".", **kwargs) -> Path:
    """Das zum System passende Startobjekt anlegen."""
    if sys.platform == "darwin":
        kwargs.pop("comment", None)      # ein .app-Bundle hat kein Comment
        return make_app(target, **kwargs)
    if os.name == "posix":
        kwargs.pop("url", None)
        return make_desktop_entry(target, **kwargs)
    kwargs.pop("comment", None)
    raise SystemExit("Startobjekte gibt es nur fuer macOS und Linux; "
                     "unter Windows legt man eine Verknuepfung auf "
                     "pythonw.exe -m meteorscan an und waehlt das mit "
                     "--make-icon erzeugte .ico aus.")

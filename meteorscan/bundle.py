"""Start button for the desktop.

Otherwise the scanner is called as ``python -m meteorscan`` from the project
folder - with the right interpreter, the right working directory and the
right configuration.  That is three lines of typing for something that goes
the same way every evening.

Here this becomes a thing to click: on macOS an application bundle
(``.app``), on Linux a ``.desktop`` file.  Both are text files with an icon
next to them - nothing is compiled, nothing is packed, and no copy of the
code is made.  The bundle keeps pointing to exactly this project folder and
this interpreter; if the code is changed, the changed code runs at the next
start.

The price of this simplicity: if the project folder or the environment is
moved, the bundle points nowhere.  Then run ``--make-app`` again.
"""
from __future__ import annotations

import os
import plistlib
import re
import shlex
import stat
import sys
from pathlib import Path

from . import __version__
from .ui.icon import write_icns, write_png

#: Default name - also the name that appears in the dock and the menu.
APP_NAME = "Meteor-Scanner"


def _identifier(url: str = "") -> str:
    """Reversed domain name as the bundle identifier.

    ``example.org`` becomes ``org.example.meteorscan``.  The identifier only
    has to be unique; macOS uses it to remember window positions and
    settings.
    """
    host = url.split("://")[-1].strip("/").split("/")[0]
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return "org.meteorscan.scanner"
    return ".".join(reversed(parts)) + ".meteorscan"


def _interpreter(python: str | Path | None) -> Path:
    """The interpreter that knows *this* environment.

    Deliberately without ``resolve()``: in a venv, ``bin/python`` is a link
    to the system interpreter, and whoever follows the link starts Python
    without the packages of the venv.  The launcher would then abort with
    "No module named pyqtgraph" - only when clicked, where nobody sees the
    message.
    """
    return Path(python) if python else Path(sys.executable).absolute()


def _logfile(log: str | Path | None, workdir: Path) -> Path | None:
    """Make the log path absolute - relative to the working directory."""
    if not log:
        return None
    path = Path(log).expanduser()
    return path if path.is_absolute() else (workdir / path)


def _launcher(python: Path, workdir: Path, config: str | None,
              extra: tuple[str, ...], log: Path | None = None,
              awake: bool = False) -> str:
    """The start script: change directory, start the interpreter.

    ``exec`` instead of a call, so that no additional shell process remains
    - the program should keep the process identifier by which macOS assigns
    the window to the bundle.
    """
    call = [str(python), "-m", "meteorscan"]
    if config:
        call += ["--config", config]
    call += list(extra)

    lines = ["#!/bin/sh",
             "# Created by meteorscan --make-app; may be edited by hand.",
             f"cd {shlex.quote(str(workdir))} || exit 1"]

    if log is not None:
        quoted = shlex.quote(str(log))
        # Appended, not overwritten: whoever starts twice should not lose
        # the night before.  The separator line keeps the runs in the log
        # apart.
        lines += [
            f"printf '\\n===== %s =====\\n' "
            f"\"$(date -u '+%Y-%m-%d %H:%M:%S UTC')\" >> {quoted}",
            f"exec >> {quoted} 2>&1",
        ]

    if awake:
        # -w $$ binds the wake lock to *this* process.  The ``exec`` below
        # keeps the identifier, so the lock ends exactly when the scanner
        # ends - even on a crash.  Putting "caffeinate ... python" in front
        # would work too, but it would make caffeinate the main process and
        # thus leave the bundle nameless in the dock.
        lines += ["# Prevent sleep while the scanner is running",
                  "caffeinate -is -w $$ &"]

    lines.append(f"exec {' '.join(shlex.quote(part) for part in call)} \"$@\"")
    return "\n".join(lines) + "\n"


def make_app(target: str | Path = ".", *, name: str = APP_NAME,
             config: str | None = None, workdir: str | Path | None = None,
             python: str | Path | None = None, url: str = "",
             icon: str | None = None, log: str | Path | None = None,
             awake: bool = False,
             extra: tuple[str, ...] = ()) -> Path:
    """Build the macOS application bundle and return its path."""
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
        # Without this key macOS draws the window twice as large and half as
        # sharp on a Retina display.
        "NSHighResolutionCapable": True,
        # The scanner is kept dark; it should be allowed to follow the
        # system theme and not be forced into the light Aqua mode.
        "NSRequiresAquaSystemAppearance": False,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    (contents / "PkgInfo").write_text("APPL????", encoding="utf-8")
    return root


def _exec_line(call: list[str]) -> str:
    """Write a command the way the ``Exec`` key of a .desktop file wants it.

    The desktop entry specification knows only double quotes.  The single
    quotes of ``shlex.quote`` happen to work with some desktops, but
    ``desktop-file-validate`` rejects them.  ``%`` introduces a placeholder
    there and has to be doubled, and a backslash is unescaped twice.
    """
    out = []
    for arg in call:
        if re.search(r"[^\w@+=:,./%-]", arg) or not arg:
            arg = '"' + re.sub(r'(["`$\\])', r"\\\1", arg) + '"'
        out.append(arg.replace("\\", "\\\\").replace("%", "%%"))
    return " ".join(out)


def make_desktop_entry(target: str | Path = ".", *, name: str = APP_NAME,
                       config: str | None = None,
                       workdir: str | Path | None = None,
                       python: str | Path | None = None,
                       icon: str | None = None, log: str | Path | None = None,
                       awake: bool = False, comment: str = "",
                       extra: tuple[str, ...] = ()) -> Path:
    """Put a Linux launcher (``.desktop``) with its icon in place.

    ``comment`` is the line the file manager shows below the name. It used
    to be fixed to GRAVES - whoever receives BRAMS got a launcher that
    claims something else than it does.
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
    logfile = _logfile(log, workdir)
    if logfile is not None:
        command = " ".join(shlex.quote(part) for part in call)
        call = ["sh", "-c",
                f"exec {command} >> {shlex.quote(str(logfile))} 2>&1"]
    if awake:
        # systemd-inhibit is the counterpart of caffeinate; without systemd
        # the option has no effect, hence the message when building.
        call = ["systemd-inhibit", "--what=idle:sleep", f"--why={name}",
                *call]
    root.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={name}\n"
        f"Comment={comment or 'Meteor scatter reception'}\n"
        f"Exec={_exec_line(call)}\n"
        f"Path={workdir}\n"
        f"Icon={image.resolve()}\n"
        "Terminal=false\n"
        "Categories=Science;HamRadio;\n", encoding="utf-8")
    root.chmod(root.stat().st_mode | stat.S_IXUSR)
    return root


def web_label(url: str = "") -> str:
    """Name of the background service, from the same identifier as the bundle.

    This way the service is named after each operator's own domain and not
    after that of the developer - two stations on one computer do not get in
    each other's way as long as their addresses differ.
    """
    return _identifier(url) + ".web"


def make_web_service(target: str | Path | None = None, *,
                     config: str | None = None,
                     workdir: str | Path | None = None,
                     python: str | Path | None = None, url: str = "",
                     log: str | Path | None = "web.log") -> tuple[Path, str]:
    """Web interface as a background service that starts at login.

    On macOS a LaunchAgent, on Linux a systemd user unit.  Only the file is
    written - it is not loaded: that is an intervention in the system, and
    the operator should trigger it themselves. Returned are the path and the
    name of the service.

    The service restarts after a crash, but throttled (30 s), and runs with
    low priority: it only reads, and the reception should not notice it.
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
    lines = ["[Unit]", "Description=Meteor-Scanner web UI", "",
             "[Service]", f"WorkingDirectory={workdir}",
             "ExecStart=" + " ".join(shlex.quote(c) for c in call)
             .replace("%", "%%"),
             "Restart=always", "RestartSec=30", "Nice=10"]
    if logfile is not None:
        lines += [f"StandardOutput=append:{logfile}",
                  f"StandardError=append:{logfile}"]
    lines += ["", "[Install]", "WantedBy=default.target", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out, label


def make_launcher(target: str | Path = ".", **kwargs) -> Path:
    """Create the launcher that fits the system."""
    if sys.platform == "darwin":
        kwargs.pop("comment", None)      # an .app bundle has no comment
        return make_app(target, **kwargs)
    if os.name == "posix":
        kwargs.pop("url", None)
        return make_desktop_entry(target, **kwargs)
    kwargs.pop("comment", None)
    raise SystemExit(("Launchers exist only for macOS and Linux; on Windows "
                     "create a shortcut to pythonw.exe -m meteorscan and "
                     "choose the .ico made with --make-icon."))

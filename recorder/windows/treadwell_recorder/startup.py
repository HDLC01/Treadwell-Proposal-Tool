"""Start at Windows login, with no admin rights: a shortcut in the person's own Startup folder
(%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup) that runs the recorder with pythonw.exe
(no console window). `--install` makes it, `--uninstall` removes it. Windows' own shortcut maker
(WScript.Shell) writes the .lnk, driven through PowerShell.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from . import APP_NAME


@dataclass(frozen=True)
class Shortcut:
    path: Path
    target: Path
    arguments: str
    workdir: Path
    description: str


def startup_dir(env: Mapping[str, str] = os.environ) -> Path:
    appdata = env.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def shortcut_spec(app_dir: Path, python_exe: Path, env: Mapping[str, str] = os.environ) -> Shortcut:
    python_exe = Path(python_exe)
    pythonw = python_exe.with_name("pythonw.exe") if python_exe.name.lower() == "python.exe" else python_exe
    return Shortcut(path=startup_dir(env) / (APP_NAME + ".lnk"), target=pythonw,
                    arguments="-m treadwell_recorder", workdir=Path(app_dir), description=APP_NAME)


def _q(value) -> str:
    """A PowerShell single-quoted string: nothing inside is expanded; ' is doubled."""
    return "'" + str(value).replace("'", "''") + "'"


def powershell_script(s: Shortcut) -> str:
    return "; ".join([
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut(%s)" % _q(s.path),
        "$s.TargetPath = %s" % _q(s.target),
        "$s.Arguments = %s" % _q(s.arguments),
        "$s.WorkingDirectory = %s" % _q(s.workdir),
        "$s.Description = %s" % _q(s.description),
        "$s.Save()",
    ])


def install(app_dir: Path, python_exe: Path) -> Path:
    import subprocess
    spec = shortcut_spec(app_dir, python_exe)
    spec.path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                    powershell_script(spec)], check=True, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return spec.path


def uninstall() -> Path:
    path = startup_dir() / (APP_NAME + ".lnk")
    path.unlink(missing_ok=True)
    return path

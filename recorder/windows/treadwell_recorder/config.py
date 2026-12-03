"""The recorder's settings: one JSON file on this PC, %LOCALAPPDATA%\\Treadwell Call Recorder\\config.json,
opened in Notepad from the tray's Settings. It holds the CRM address, the recorder key (never in the
repo, never in the log) and the device choices. The recorder re-reads it when it is saved.

The `_outputs_on_this_pc` / `_microphones_on_this_pc` lists are refreshed each time Settings opens,
so the person can copy a device name from them; "" means "follow Windows' call device".
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from . import APP_NAME, api
from .machine import Timing
from .outbox import write_json

HELP = ("Fill in crm_url (the CRM's address, e.g. https://staging.proposals.wetreadwell.com) and "
        "recorder_key (made on the BD Admin page, shown once). Leave output_device and microphone empty "
        "to follow Windows' call device, or copy a name from the lists at the bottom. Save the file: the "
        "recorder picks it up within a few seconds.")
DEFAULT_PROGRAMS = ["svchost.exe"]          # plays a Phone Link call (proven 2026-12-01)
ADVANCED = {"poll_seconds": 3, "quiet_seconds": 4, "no_call_sound_seconds": 60, "dead_air_seconds": 120,
            "max_call_minutes": 90, "sound_db": -45, "model": "small"}


def data_dir(env: Mapping[str, str] = os.environ) -> Path:
    return Path(env.get("LOCALAPPDATA") or Path.home()) / APP_NAME


@dataclass
class Config:
    crm_url: str = ""
    recorder_key: str = field(default="", repr=False)
    output_device: str = ""
    microphone: str = ""
    call_programs: list = field(default_factory=lambda: list(DEFAULT_PROGRAMS))
    advanced: dict = field(default_factory=lambda: dict(ADVANCED))

    @property
    def model(self) -> str:
        m = self.advanced.get("model")
        return m if isinstance(m, str) and m.strip() else ADVANCED["model"]

    def _num(self, name: str, low: float, high: float) -> float:
        v = self.advanced.get(name)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not (low <= v <= high):
            return float(ADVANCED[name])
        return float(v)

    def timing(self) -> Timing:
        return Timing(poll_s=self._num("poll_seconds", 1, 30), quiet_s=self._num("quiet_seconds", 1, 60),
                      no_sound_s=self._num("no_call_sound_seconds", 10, 600),
                      dead_air_s=self._num("dead_air_seconds", 30, 3600),
                      max_call_s=self._num("max_call_minutes", 1, 600) * 60,
                      sound_db=self._num("sound_db", -90, -5))


def _defaults() -> dict:
    return {"_help": HELP, "crm_url": "", "recorder_key": "", "output_device": "", "microphone": "",
            "call_programs": list(DEFAULT_PROGRAMS), "advanced": dict(ADVANCED),
            "_outputs_on_this_pc": [], "_microphones_on_this_pc": []}


def _text(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def load(path: Path) -> tuple[Config, str]:
    """The settings, and what is missing in plain words ("" when ready). The first run writes a file
    to fill in; a file that is not valid JSON is left alone for the person to fix."""
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, _defaults(), indent=2)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        return Config(), "The settings file is not readable (a missing comma or quote?). Open Settings and fix it."
    programs = data.get("call_programs")
    programs = [p for p in programs if isinstance(p, str) and p.strip()] if isinstance(programs, list) else []
    advanced = dict(ADVANCED)
    if isinstance(data.get("advanced"), dict):
        advanced.update(data["advanced"])
    cfg = Config(crm_url=_text(data.get("crm_url")), recorder_key=_text(data.get("recorder_key")),
                 output_device=_text(data.get("output_device")), microphone=_text(data.get("microphone")),
                 call_programs=programs or list(DEFAULT_PROGRAMS), advanced=advanced)
    if not cfg.crm_url:
        return cfg, "Not set up: open Settings and add the CRM address."
    try:
        cfg.crm_url = api.base_url(cfg.crm_url)
    except ValueError:
        return cfg, "The CRM address must start with https:// (open Settings)."
    if not cfg.recorder_key:
        return cfg, "Not set up: open Settings and paste the recorder key from the BD Admin page."
    return cfg, ""


def note_devices(path: Path, outputs: list[str], microphones: list[str]) -> None:
    """Write the PC's current device names into the settings file, keeping everything else."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return
    except (OSError, ValueError):
        return                                           # broken: leave it for the person to fix
    data["_outputs_on_this_pc"] = list(outputs)
    data["_microphones_on_this_pc"] = list(microphones)
    write_json(path, data, indent=2)

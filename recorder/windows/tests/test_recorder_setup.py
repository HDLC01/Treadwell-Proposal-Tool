"""The recorder's settings file, its log (never the key, never a word of a call), the start-at-login
shortcut, and that the logic imports nothing Windows-only (CI runs these tests on Linux)."""
from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from treadwell_recorder import config, logs, startup

KEY = "twrec_FAKEfakeFAKEfake0123456789"


# ── settings ─────────────────────────────────────────────────────────────────────────────────────
def test_the_first_run_writes_a_settings_file_to_fill_in(tmp_path):
    path = tmp_path / "config.json"
    cfg, problem = config.load(path)
    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["crm_url"] == "" and data["recorder_key"] == ""
    assert "_help" in data
    assert "CRM address" in problem


def test_settings_are_read_back(tmp_path):
    path = tmp_path / "config.json"
    config.load(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(crm_url="https://crm.example.com/", recorder_key="  %s " % KEY, microphone="Headset Mic")
    data["advanced"]["quiet_seconds"] = 6
    path.write_text(json.dumps(data), encoding="utf-8")
    cfg, problem = config.load(path)
    assert problem == ""
    assert cfg.crm_url == "https://crm.example.com"
    assert cfg.recorder_key == KEY
    assert cfg.microphone == "Headset Mic" and cfg.output_device == ""
    assert cfg.timing().quiet_s == 6
    assert cfg.timing().max_call_s == 90 * 60
    assert cfg.model == "small"
    assert KEY not in repr(cfg)


def test_a_missing_key_is_named(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"crm_url": "https://crm.example.com"}), encoding="utf-8")
    _, problem = config.load(path)
    assert "recorder key" in problem


def test_a_bad_address_is_named(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"crm_url": "http://crm.example.com", "recorder_key": KEY}), encoding="utf-8")
    _, problem = config.load(path)
    assert "https://" in problem


def test_a_broken_settings_file_is_not_overwritten(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"crm_url": "https://crm.example.com",', encoding="utf-8")
    cfg, problem = config.load(path)
    assert "not readable" in problem
    assert path.read_text(encoding="utf-8") == '{"crm_url": "https://crm.example.com",'


def test_odd_advanced_values_fall_back_to_the_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"advanced": {"quiet_seconds": "soon", "max_call_minutes": -5}}), encoding="utf-8")
    cfg, _ = config.load(path)
    assert cfg.timing().quiet_s == 4
    assert cfg.timing().max_call_s == 90 * 60


def test_the_device_lists_are_written_for_the_person_to_copy_from(tmp_path):
    path = tmp_path / "config.json"
    config.load(path)
    config.note_devices(path, ["Headset Earphone", "Speakers"], ["Headset Microphone"])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["_outputs_on_this_pc"] == ["Headset Earphone", "Speakers"]
    assert data["_microphones_on_this_pc"] == ["Headset Microphone"]
    assert data["recorder_key"] == ""


def test_the_files_live_in_local_app_data(tmp_path):
    assert config.data_dir({"LOCALAPPDATA": str(tmp_path)}) == tmp_path / "Treadwell Call Recorder"


# ── the log ──────────────────────────────────────────────────────────────────────────────────────
def test_the_log_never_holds_a_recorder_key(tmp_path):
    log = logs.setup(tmp_path / "recorder.log", secrets=lambda: [KEY], name="t-redact")
    log.info("poll failed for %s", KEY)
    log.warning("odd header Bearer twrec_SomeOtherKey_123-abc")
    try:
        raise RuntimeError("bad key " + KEY)
    except RuntimeError:
        log.exception("boom")
    for h in log.handlers:
        h.flush()
    text = (tmp_path / "recorder.log").read_text(encoding="utf-8")
    assert KEY not in text
    assert "twrec_SomeOtherKey" not in text
    assert text.count("[recorder key]") >= 3
    logs.close(log)


# ── start at login ───────────────────────────────────────────────────────────────────────────────
def test_the_shortcut_goes_in_the_persons_startup_folder_and_runs_quietly(tmp_path):
    env = {"APPDATA": str(tmp_path / "Roaming")}
    app = tmp_path / "recorder" / "windows"
    spec = startup.shortcut_spec(app, app / ".venv" / "Scripts" / "python.exe", env)
    assert spec.path == tmp_path / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" \
        / "Treadwell Call Recorder.lnk"
    assert spec.target == app / ".venv" / "Scripts" / "pythonw.exe"
    assert spec.arguments == "-m treadwell_recorder"
    assert spec.workdir == app


def test_the_shortcut_script_quotes_odd_folder_names(tmp_path):
    spec = startup.Shortcut(path=Path(r"C:\Users\O'Neil\Startup\Treadwell Call Recorder.lnk"),
                            target=Path(r"C:\Apps\O'Neil\pythonw.exe"), arguments="-m treadwell_recorder",
                            workdir=Path(r"C:\Apps\O'Neil"), description="Treadwell Call Recorder")
    script = startup.powershell_script(spec)
    assert "'C:\\Users\\O''Neil\\Startup\\Treadwell Call Recorder.lnk'" in script
    assert "'C:\\Apps\\O''Neil\\pythonw.exe'" in script
    assert "$s.Save()" in script


# ── CI safety ────────────────────────────────────────────────────────────────────────────────────
def test_the_logic_imports_nothing_windows_only():
    code = ("import sys; import treadwell_recorder.machine, treadwell_recorder.payload, treadwell_recorder.outbox,"
            " treadwell_recorder.api, treadwell_recorder.config, treadwell_recorder.logs, treadwell_recorder.startup;"
            " bad = {'pyaudiowpatch', 'pycaw', 'comtypes', 'faster_whisper', 'ctranslate2', 'pystray', 'PIL',"
            " 'numpy', 'psutil', 'winsound'} & set(sys.modules); print(sorted(bad))")
    app_dir = str(Path(config.__file__).resolve().parents[1])
    out = subprocess.run([sys.executable, "-c", code], cwd=app_dir, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"

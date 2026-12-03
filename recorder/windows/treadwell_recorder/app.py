"""The running recorder: the tray icon on the main thread, the Controller stepped twice a second on a
worker thread (polling, recording, deciding), Whisper on its own single worker so the heartbeat never
stops. Everything lives in %LOCALAPPDATA%\\Treadwell Call Recorder:

  config.json    the settings (Settings in the tray menu opens it in Notepad)
  recorder.log   what happened, never the key or a word of a call (Open log)
  calls\\         audio of the call being recorded or turned into words; deleted once the words exist
  outbox\\        finished calls (words only) waiting to reach the CRM
  models\\        the Whisper model, downloaded on the first run

Only one recorder runs at a time (a second start says so and exits), so a Call click is never
recorded twice.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import APP_NAME, __version__, api, config, logs
from .machine import Controller, Phase
from .outbox import Outbox, PendingCalls

LOOP_S = 0.5
SETTINGS_CHECK_S = 2.0


def paths() -> dict[str, Path]:
    base = config.data_dir()
    return {"base": base, "config": base / "config.json", "log": base / "recorder.log", "calls": base / "calls",
            "outbox": base / "outbox", "models": base / "models", "lock": base / "recorder.lock"}


def message_box(text: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, APP_NAME, 0x40)
    except Exception:  # noqa: BLE001
        print(text)


def single_instance(lock_path: Path):
    """An open, locked file while this recorder runs; None when another one holds it."""
    import msvcrt
    f = open(lock_path, "a+")
    f.seek(0)
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return None
    return f


def open_in_notepad(path: Path) -> None:
    subprocess.Popen(["notepad.exe", str(path)])


def client_for(cfg: config.Config, problem: str):
    return None if problem else api.CrmClient(cfg.crm_url, cfg.recorder_key)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def run() -> None:
    from . import audio
    from .transcribe import Transcriber
    from .tray import Tray

    p = paths()
    p["base"].mkdir(parents=True, exist_ok=True)
    lock = single_instance(p["lock"])
    if lock is None:
        message_box("The Call recorder is already running. Look for its icon by the clock.")
        return
    cfg, problem = config.load(p["config"])
    state = {"cfg": cfg}
    log = logs.setup(p["log"], secrets=lambda: [state["cfg"].recorder_key])
    v = sys.getwindowsversion()
    d = audio.default_devices()
    log.info("%s %s started on Windows %d.%d. For calls: output '%s', microphone '%s'", APP_NAME, __version__,
             v.major, v.build, d.get("call_speakers") or "?", d.get("call_mic") or "none")
    if problem:
        log.info("settings: %s", problem)

    transcriber = Transcriber(cfg.model, p["models"])
    whisper = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper")
    controller = Controller(timing=cfg.timing(), api=client_for(cfg, problem),
                            capture=audio.Capture(str(p["calls"]), lambda: state["cfg"]),
                            transcriber=transcriber,
                            outbox=Outbox(p["outbox"], wall=lambda: dt.datetime.now(dt.timezone.utc)),
                            pending=PendingCalls(p["calls"]), run_async=whisper.submit)
    if problem:
        controller.configure(api=None, problem=problem)
    controller.recover()

    def warm_up():
        try:
            transcriber.ensure_model()
        except Exception as e:  # noqa: BLE001 - offline on the first run: tried again with the first call
            log.warning("the speech model is not ready yet (%s); it is fetched again with the first call",
                        e.__class__.__name__)
    whisper.submit(warm_up)

    stop = threading.Event()

    def on_settings():
        if controller.phase is Phase.IDLE:
            try:
                outs, mics = audio.list_devices()
                config.note_devices(p["config"], outs, mics)
            except Exception as e:  # noqa: BLE001
                log.warning("could not list the devices: %s", e)
        open_in_notepad(p["config"])

    def worker():
        audio.com_init()
        seen = _mtime(p["config"])
        next_check = 0.0
        last = None
        while not stop.is_set():
            now = time.monotonic()
            if now >= next_check:
                next_check = now + SETTINGS_CHECK_S
                m = _mtime(p["config"])
                if m != seen:
                    seen = m
                    new, why = config.load(p["config"])
                    state["cfg"] = new
                    transcriber.model = new.model
                    controller.configure(timing=new.timing(), api=client_for(new, why), problem=why)
                    log.info("settings re-read%s", ": " + why if why else "")
            try:
                controller.step()
            except Exception:  # noqa: BLE001 - the recorder must keep running
                log.exception("a recorder step failed")
            s = controller.status()
            if s != last:
                last = s
                tray.show(s)
            stop.wait(LOOP_S)
        controller.shutdown()

    thread = threading.Thread(target=worker, name="recorder", daemon=True)

    def on_quit():
        stop.set()
        thread.join(timeout=15)
        whisper.shutdown(wait=False, cancel_futures=True)
        log.info("quit")

    tray = Tray(on_settings=on_settings, on_open_log=lambda: open_in_notepad(p["log"]), on_quit=on_quit)

    def setup(icon):
        icon.visible = True
        thread.start()
        if problem:
            on_settings()

    try:
        tray.run(setup)
    finally:
        logging.shutdown()
        lock.close()
        os._exit(0)          # never wait for a Whisper run in progress: its call is redone at the next start

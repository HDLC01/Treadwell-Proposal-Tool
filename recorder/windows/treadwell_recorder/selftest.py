"""`python -m treadwell_recorder --selftest`: checks this PC end to end without a real call, and prints
what it found (never the key). Run it with the Call recorder quit (the tray's Quit).

  1. the settings, and one poll of the CRM (is the key good, whose is it)
  2. Windows' call devices, the devices the recorder can use, the programs playing sound now
  3. records 3 seconds of both sides while playing a test beep: the beep must be heard on the call
     output (the beep plays on Windows' default speakers, so a different call device stays quiet)
  4. loads the speech model (downloads it on the first run) and turns the 3 seconds into words
The test audio is deleted at the end. `--no-model` skips step 4.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
import wave

from . import api, config
from .app import client_for, paths


def run(with_model: bool = True) -> int:
    from . import audio
    from .transcribe import Transcriber

    audio.com_init()
    p = paths()
    cfg, problem = config.load(p["config"])
    print("1. Settings:", p["config"])
    print("   CRM address:", cfg.crm_url or "(none)", "| recorder key:", "set" if cfg.recorder_key else "(none)")
    if problem:
        print("   ", problem)
    else:
        try:
            answer = client_for(cfg, problem).poll_intent()
            intent = answer.get("call_intent")
            print("   Connected as", (answer.get("user") or {}).get("name"),
                  "| a Call click waiting:", "yes" if intent else "no")
        except api.Offline as e:
            print("   Can't reach the CRM:", e)
        except api.ApiError as e:
            print("   The CRM said:", e.status, e.message)

    d = audio.default_devices()
    print("2. Windows' devices: speakers '%s', mic '%s'; for calls: output '%s', mic '%s'"
          % (d["speakers"], d["mic"], d["call_speakers"], d["call_mic"]))
    outs, mics = audio.list_devices()
    print("   Outputs:", outs)
    print("   Microphones:", mics)
    print("   Picked in the settings: output '%s', microphone '%s' (empty = automatic)"
          % (cfg.output_device, cfg.microphone))
    print("   Programs playing now:", audio.playing_programs() or "(none, or Windows can't say)")

    folder = tempfile.mkdtemp(prefix="recorder-selftest-")
    ok = True
    try:
        cap = audio.Capture(folder, lambda: cfg)
        cap.start("selftest")
        print("3. Recording 3 s: call output '%s', microphone '%s'" % (cap.them.device, cap.me.device or "none"))
        threading.Thread(target=audio.play_tone, daemon=True).start()
        loud = {"them": -120.0, "me": -120.0}
        session = None
        t_end = time.monotonic() + 3.0
        while time.monotonic() < t_end:
            r = cap.read()
            loud["them"] = max(loud["them"], r.them_db)
            loud["me"] = max(loud["me"], r.me_db)
            session = session or r.call_session
            time.sleep(0.1)
        parts = cap.stop()
        heard = loud["them"] > -40
        ok = ok and heard
        print("   Beep on the call output: %s (loudest %.0f dB); microphone loudest %.0f dB; a call program "
              "playing: %s" % ("HEARD" if heard else "NOT heard", loud["them"], loud["me"], session))
        for part in parts:
            with wave.open(part["path"]) as w:
                print("   %s: %.1f s at %d Hz" % (os.path.basename(part["path"]), w.getnframes() / w.getframerate(),
                                                 w.getframerate()))
        if with_model:
            print("4. Speech model '%s' (the first run downloads about 500 MB)..." % cfg.model)
            t0 = time.monotonic()
            words = Transcriber(cfg.model, p["models"]).transcribe(parts, ["Treadwell"])
            print("   Ready: %d segment(s) from the test in %.0f s (a beep has no words, so 0 is right)"
                  % (len(words), time.monotonic() - t0))
    except Exception as e:  # noqa: BLE001 - say what broke, plainly
        ok = False
        print("   FAILED:", e)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print("Self-test", "passed." if ok else "found a problem (see above).")
    return 0 if ok else 1

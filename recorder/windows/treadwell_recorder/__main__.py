"""python -m treadwell_recorder [--install | --uninstall | --selftest [--no-model] | --settings | --devices]

  (nothing)     run the recorder with its tray icon
  --install     start it at every Windows login (a shortcut in your Startup folder; no admin rights)
  --uninstall   stop starting it at login
  --selftest    check this PC end to end without a real call
  --settings    open the settings file
  --devices     list the outputs and microphones the recorder can use
"""
from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    app_dir = Path(__file__).resolve().parents[1]
    if "--install" in args:
        from . import startup
        print("Starts at login:", startup.install(app_dir, Path(sys.executable)))
        return 0
    if "--uninstall" in args:
        from . import startup
        print("Removed:", startup.uninstall())
        return 0
    if "--selftest" in args:
        from . import selftest
        return selftest.run(with_model="--no-model" not in args)
    if "--settings" in args:
        from . import app, config
        config.load(app.paths()["config"])
        app.open_in_notepad(app.paths()["config"])
        return 0
    if "--devices" in args:
        from . import audio
        outs, mics = audio.list_devices()
        print("Outputs:", *outs, sep="\n  ")
        print("Microphones:", *mics, sep="\n  ")
        return 0
    if any(a.startswith("-") for a in args):
        print(__doc__)
        return 2
    from . import app
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())

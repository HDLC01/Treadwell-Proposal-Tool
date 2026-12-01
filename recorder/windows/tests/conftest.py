"""Puts recorder/windows on the import path, so `python -m pytest recorder/windows/tests` runs from
the repo root (or from anywhere). The tests need no audio device, no network beyond 127.0.0.1 and no
Windows: they check the recorder's logic, not its capture. backend/tests/test_call_recorder_logic.py
runs these same tests in CI."""
import sys
from pathlib import Path

APP_DIR = str(Path(__file__).resolve().parents[1])
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

"""The Windows Call recorder's logic tests (recorder/windows/tests, #847), run in CI.

CI collects backend/tests only, so this one test runs that folder's suite in its own pytest process
(its own rootdir and conftest, none of this suite's fixtures) and fails with its output when any of
it fails. Those tests need no audio device, no Windows and no network beyond 127.0.0.1: the
recorder's logic imports nothing Windows-only (test_the_logic_imports_nothing_windows_only there
checks it). Locally: `python -m pytest recorder/windows/tests` from the repo root.
"""
import subprocess
import sys
from pathlib import Path

RECORDER = Path(__file__).resolve().parents[2] / "recorder" / "windows"


def test_the_windows_call_recorders_logic_passes():
    tests = RECORDER / "tests"
    assert sorted(p.name for p in tests.glob("test_recorder_*.py")), "the recorder's tests are missing"
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tests)],
                         cwd=str(RECORDER), capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stdout[-6000:] + run.stderr[-2000:]
    assert " passed" in run.stdout

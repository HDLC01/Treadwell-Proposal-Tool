"""The log-leak tests' timestamp filter (tests/_log_text.py) removes clock readings and nothing else."""
from _log_text import without_timestamps


def test_a_whole_timestamp_is_taken_out():
    line = '{"ts": "2026-12-14T18:34:06.432128+00:00", "evt": "audit"}'
    assert "4321" in line, "the CI flake: a figure inside the audit line's clock reading"
    assert without_timestamps(line) == '{"ts": "<timestamp>", "evt": "audit"}'
    assert "26.501" not in without_timestamps("at 2026-12-14T19:07:26.501545Z")
    assert "26.501" not in without_timestamps("at 2026-12-14 19:07:26,501 INFO")


def test_a_secret_outside_a_timestamp_is_still_seen():
    for line in ("job 26.501 matched", "man-hours 4321", "draft d-1", "26.501 4321 d-1 2026-12-14",
                 "at 2026-12-14T18:34:06.1+00:00 then 26.501 4321 d-1"):
        cleaned = without_timestamps(line)
        for secret in ("26.501", "4321", "d-1"):
            assert (secret in cleaned) == (secret in line), (line, cleaned)

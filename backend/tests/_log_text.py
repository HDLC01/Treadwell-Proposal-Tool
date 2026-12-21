"""What a "never reaches the log" test reads: the log with its clock readings taken out.

The audit line (main._audit_log) carries "ts": "2026-12-14T18:34:06.432128+00:00" on every POST, and
a short made-up figure or Job number can sit inside those digits by chance: "4321" in
".432128", "26.501" in ":26.501xxx". CI flaked on exactly that. Only a WHOLE ISO-8601 timestamp is
replaced, so a secret written anywhere else in a line, a bare "26.501" or "4321" included, is still
seen; test_log_text.py proves both halves.
"""
import re

ISO_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?")


def without_timestamps(text: str) -> str:
    return ISO_TIMESTAMP.sub("<timestamp>", text)

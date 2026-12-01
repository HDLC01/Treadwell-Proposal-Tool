"""Two small on-disk stores, one JSON file per call, written atomically (temp file, then replace):

* Outbox: finished calls (the upload body) waiting to reach the CRM. Sent oldest first, each until
  the CRM has it; the CRM files a call once however often it is sent (idempotent on the recorder's
  call id), so a retry after a lost answer is safe. Offline or a refusal that may pass later: wait
  5 s, 10 s, 20 s ... up to 10 minutes; a PC clock running ahead of the CRM's waits the same way
  (the same call is taken once the clock is right). A call the CRM can never take (400, 413) is never
  retried: its words are deleted and `rejected/` keeps a note (its ids, times, segment count and the
  reason) for REJECTED_KEEP_S, so nothing of the call's words stays on the PC.
* PendingCalls: calls recorded but not yet turned into words, so a crash or a reboot never leaves
  audio behind (the recorder finishes or deletes it on its next start).

The words of a call sit in these files only until they are sent; no audio is ever put here.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .api import ApiError, Offline

BACKOFF_FIRST_S = 5.0
BACKOFF_MAX_S = 600.0
REJECTED_KEEP_S = 30 * 86400.0


def write_json(path: Path, data: dict, indent: int | None = None) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _safe_name(call_id: str) -> str:
    keep = "".join(ch for ch in call_id if ch.isalnum() or ch in "-_")
    return keep[:120] or "call"


@dataclass
class Result:
    call_id: str
    state: str            # "sent" | "waiting" | "rejected"
    message: str = ""
    answer: dict | None = None
    clock_ahead: bool = False     # waiting because this PC's clock is ahead of the CRM's


class Outbox:
    def __init__(self, folder: Path, wall: Callable[[], dt.datetime]) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.wall = wall
        self._prune_rejected()

    def _now(self) -> float:
        return self.wall().timestamp()

    def _set_aside(self, path: Path, reason: str, item: dict | None = None) -> None:
        """Delete a call that can never be sent, keeping only a note of it (never its words)."""
        rejected = self.folder / "rejected"
        rejected.mkdir(exist_ok=True)
        b = (item or {}).get("body") or {}
        note = {k: b.get(k) for k in ("recorder_call_id", "intent_id", "started_at", "ended_at")}
        note.update(segments=len(b.get("segments") or []), reason=reason, set_aside_at=self._now())
        write_json(rejected / path.name, note)
        path.unlink(missing_ok=True)

    def _prune_rejected(self) -> None:
        """Notes older than REJECTED_KEEP_S go, and so does anything else in rejected/."""
        rejected = self.folder / "rejected"
        if not rejected.is_dir():
            return
        for path in rejected.iterdir():
            try:
                note = json.loads(path.read_text(encoding="utf-8"))
                keep = (isinstance(note, dict) and "body" not in note
                        and self._now() - float(note["set_aside_at"]) < REJECTED_KEEP_S)
            except (OSError, ValueError, KeyError, TypeError):
                keep = False
            if not keep:
                try:
                    path.unlink()
                except OSError:
                    pass

    def _load(self) -> list[tuple[Path, dict]]:
        out = []
        for path in self.folder.glob("*.json"):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(item, dict) or not isinstance(item.get("body"), dict):
                    raise ValueError("not a queued call")
            except (OSError, ValueError):
                self._set_aside(path, "the queued file was damaged")
                continue
            out.append((path, item))
        out.sort(key=lambda pi: (pi[1].get("queued_at", 0), pi[0].name))
        return out

    def add(self, body: dict) -> Path:
        path = self.folder / (_safe_name(body["recorder_call_id"]) + ".json")
        write_json(path, {"body": body, "queued_at": self._now(), "attempts": 0, "next_try": 0})
        return path

    def count(self) -> int:
        return len(self._load())

    def intent_ids(self) -> set[int]:
        return {item["body"].get("intent_id") for _, item in self._load()} - {None}

    def drain(self, send: Callable[[dict], dict]) -> list[Result]:
        """Send every call that is due, oldest first. Offline ends the round: the rest wait too."""
        results = []
        for path, item in self._load():
            now = self._now()
            if item.get("next_try", 0) > now:
                continue
            call_id = item["body"].get("recorder_call_id", path.stem)
            try:
                answer = send(item["body"])
            except ApiError as e:
                if e.never_taken:
                    self._set_aside(path, e.message, item)
                    self._prune_rejected()
                    results.append(Result(call_id, "rejected", e.message))
                    continue
                self._wait(path, item, now)
                results.append(Result(call_id, "waiting", e.message, clock_ahead=e.clock_ahead))
                continue
            except Offline as e:
                self._wait(path, item, now)
                results.append(Result(call_id, "waiting", str(e)))
                break
            path.unlink(missing_ok=True)
            results.append(Result(call_id, "sent", answer=answer))
        return results

    def _wait(self, path: Path, item: dict, now: float) -> None:
        item["attempts"] = int(item.get("attempts", 0)) + 1
        item["next_try"] = now + min(BACKOFF_MAX_S, BACKOFF_FIRST_S * 2 ** (item["attempts"] - 1))
        write_json(path, item)


class PendingCalls:
    """Recorded calls waiting for their words, one `<call id>.json` beside the call's audio files."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def path(self, call_id: str) -> Path:
        return self.folder / (_safe_name(call_id) + ".json")

    def save(self, record: dict) -> None:
        write_json(self.path(record["call_id"]), record)

    def remove(self, call_id: str) -> None:
        self.path(call_id).unlink(missing_ok=True)

    def load_all(self) -> list[dict]:
        out = []
        for path in sorted(self.folder.glob("*.json")):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                path.unlink(missing_ok=True)
                continue
            if isinstance(rec, dict) and rec.get("call_id"):
                out.append(rec)
            else:
                path.unlink(missing_ok=True)
        return out

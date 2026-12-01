"""What the recorder sends: the body of POST /api/bd/recorder/calls (docs/bd/api-contract.md), built
from Whisper's segments, and the names Whisper is told to listen for.

The CRM takes at most SEGMENTS_MAX segments of at most TEXT_MAX characters each. A longer segment is
split on its words (its time shared out by length); too many segments are first joined into turns
(same speaker in a row), then cut at the limit.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Iterable

SPEAKERS = ("me", "them")
SEGMENTS_MAX = 2000
TEXT_MAX = 1000
COMPANY = "Treadwell"


def iso_utc(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def _time(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or math.isnan(v) or math.isinf(v):
        return None
    return round(max(0.0, float(v)), 3)


def _split(s: dict) -> list[dict]:
    """A segment over TEXT_MAX characters as pieces of whole words, each with its share of the time."""
    text = s["text"]
    if len(text) <= TEXT_MAX:
        return [s]
    pieces, current = [], ""
    for word in text.split(" "):
        while len(word) > TEXT_MAX:                     # one absurd "word": cut it
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:TEXT_MAX])
            word = word[TEXT_MAX:]
        candidate = word if not current else current + " " + word
        if len(candidate) > TEXT_MAX:
            pieces.append(current)
            current = word
        else:
            current = candidate
    if current:
        pieces.append(current)
    total = sum(len(p) for p in pieces) or 1
    span = s["end"] - s["start"]
    out, done = [], 0
    for i, p in enumerate(pieces):
        start = round(s["start"] + span * done / total, 3)
        done += len(p)
        end = s["end"] if i == len(pieces) - 1 else round(s["start"] + span * done / total, 3)
        out.append({"speaker": s["speaker"], "start": start, "end": end, "text": p})
    return out


def _turns(segs: list[dict]) -> list[dict]:
    """Same speaker in a row joined into one segment, while the text fits."""
    out: list[dict] = []
    for s in segs:
        last = out[-1] if out else None
        if last and last["speaker"] == s["speaker"] and len(last["text"]) + 1 + len(s["text"]) <= TEXT_MAX:
            last["text"] += " " + s["text"]
            last["end"] = max(last["end"], s["end"])
        else:
            out.append(dict(s))
    return out


def clean_segments(raw: Iterable[dict]) -> list[dict]:
    """Whisper's segments as the CRM takes them: known speaker, trimmed text, sane times, in time order
    (the salesperson first on a tie), within the CRM's limits."""
    kept = []
    for i, s in enumerate(raw):
        if not isinstance(s, dict) or s.get("speaker") not in SPEAKERS:
            continue
        text = " ".join(str(s.get("text") or "").split())
        start, end = _time(s.get("start")), _time(s.get("end"))
        if not text or start is None or end is None:
            continue
        if end < start:
            start, end = end, start
        kept.append((start, 0 if s["speaker"] == "me" else 1, i,
                     {"speaker": s["speaker"], "start": start, "end": end, "text": text}))
    kept.sort(key=lambda k: k[:3])
    segs = [piece for *_, s in kept for piece in _split(s)]
    if len(segs) > SEGMENTS_MAX:
        segs = _turns(segs)
    return segs[:SEGMENTS_MAX]


def speech_seconds(segments: Iterable[dict]) -> dict:
    total = {k: 0.0 for k in SPEAKERS}
    for s in segments:
        total[s["speaker"]] += max(0.0, s["end"] - s["start"])
    return {k: round(v, 1) for k, v in total.items()}


def offset_segments(speaker: str, offset_s: float, segs: Iterable[dict]) -> list[dict]:
    """One recorded part's segments (seconds from the part's start) on the call's clock."""
    return [{"speaker": speaker, "start": round(offset_s + s["start"], 3), "end": round(offset_s + s["end"], 3),
             "text": s["text"]} for s in segs]


def build_upload(call_id: str, intent_id: int | None, started_at: dt.datetime, ended_at: dt.datetime,
                 segments: Iterable[dict]) -> dict:
    segs = clean_segments(segments)
    return {"recorder_call_id": call_id, "intent_id": intent_id, "started_at": iso_utc(started_at),
            "ended_at": iso_utc(ended_at), "segments": segs, "speech_seconds": speech_seconds(segs)}


def vocabulary_hints(intent: dict | None, person: str | None) -> list[str]:
    """Names Whisper should expect: the contact, their company, the salesperson, and Treadwell."""
    contact = (intent or {}).get("contact") or {}
    company = contact.get("company") or {}
    out: list[str] = []
    for name in (contact.get("name"), company.get("name"), person, COMPANY):
        name = " ".join(str(name or "").split())
        if name and name.lower() not in {n.lower() for n in out}:
            out.append(name)
    return out


def prompt_from_hints(hints: list[str]) -> str:
    return "A phone call." + (" " + ", ".join(hints) + "." if hints else "")

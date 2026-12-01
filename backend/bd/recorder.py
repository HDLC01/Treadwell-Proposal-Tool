"""The Call recorder's half in the BD CRM (#845, #846): recorder keys, call intents, the heartbeat, and
filing a recorded call. bd/routers/recorder.py checks who is calling and shapes the answers; the rules
are here, so the routes stay thin and the pure parts are tested alone (tests/test_bd_recorder_rules.py).

THE FLOW. A salesperson clicks Call in the CRM. The page records a CALL INTENT ("this person is calling
this contact now") and the tel: link dials as before. The Call recorder on their computer polls
GET /api/bd/recorder/intent with its RECORDER KEY every few seconds; the poll is also its heartbeat.
On a fresh intent (the person's latest unused one from the last INTENT_WINDOW_SECONDS) it records both
sides of the call, transcribes them on the computer, deletes the audio and uploads the transcript to
POST /api/bd/recorder/calls. file_upload() files that RECORDED CALL on the intent's contact as a call
with its transcript, duration and automatic outcome, and uses the intent up; a call without a usable
intent goes to unmatched_calls. Audio never reaches the CRM.

RECORDER KEYS. new_key() is 32 random bytes behind KEY_PREFIX; only hash_key(key), its SHA-256, is
stored (the key is random, so a slow password hash would add nothing), and it is looked up by that
hash with an index, never compared character by character. A key acts as its person on the recorder
routes only: the tool's sign-in gate opens exactly those two paths without a Google sign-in
(main._AUTH_PUBLIC_PATHS), and any other route reads the key as a bad sign-in. Nothing here logs a key
or a word of a call.

HOW A RECORDED CALL WENT (call_outcome) is decided from the seconds of speech on the other side and
their words, and a person can change it later with the usual entry edit:
  * a voicemail greeting on their side (GREETING) while they spoke under MACHINE_MAX_THEM_SECONDS:
    voicemail when the salesperson spoke after it (they left a message), else no_answer;
  * the phone network saying the call did not get through (NOT_REACHED): no_answer;
  * otherwise answered when they spoke ANSWER_MIN_THEM_SECONDS or more, else no_answer (a call that
    drops after a "Hello?", or nobody at all).
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets

from . import interactions_service, serialize

PROVIDER = "treadwell-recorder"
EVENT_TYPE = "recorded_call"
KEY_PREFIX = "twrec_"
INTENT_WINDOW_SECONDS = 120          # a Call click older than this is never recorded
SEEN_SECONDS = 30                    # a recorder not seen for longer is off (the Call button warns)

ANSWER_MIN_THEM_SECONDS = 3.0
MACHINE_MAX_THEM_SECONDS = 45.0
GREETING = re.compile(r"\bleave (?:me |us )?(?:a |your )?(?:brief |short |quick )?message\b|\bafter the (?:tone|beep)\b"
                      r"|\bvoice ?mail\b|\bmailbox\b|\brecord your message\b", re.I)
NOT_REACHED = re.compile(r"\bnot available\b|\bnot in service\b|\bbeen disconnected\b|\bcannot be completed\b"
                         r"|\bcan ?not be reached\b|\bis not reachable\b|\btry (?:your call )?again later\b", re.I)

SPEAKERS = ("me", "them")
THEM_WORD = "Them"                   # the other side of an unmatched call: no contact, no name
CUT = "\n[The rest of the transcript was cut.]"

_BEARER = re.compile(r"^\s*bearer\s+(\S+)\s*$", re.I)


# ── keys ─────────────────────────────────────────────────────────────────────────────────────────
def new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(str(key).encode("utf-8")).hexdigest()


def key_hint(key: str) -> str:
    """The first characters, shown in the key list to tell two keys apart (never enough to use)."""
    return str(key)[:len(KEY_PREFIX) + 4]


def key_from_header(header) -> str | None:
    """The key in an "Authorization: Bearer <key>" header, else None."""
    m = _BEARER.match(str(header or ""))
    return m.group(1) if m else None


# ── how the call went, and its transcript ────────────────────────────────────────────────────────
def _words(segments, speaker) -> str:
    return " ".join(str(s.get("text") or "").strip() for s in segments if s.get("speaker") == speaker)


def _left_a_message(segments) -> bool:
    """The salesperson spoke after the other side's last words (after the greeting)."""
    theirs = [s for s in segments if s.get("speaker") == "them" and str(s.get("text") or "").strip()]
    if not theirs:
        return False
    last = max(float(s["end"]) for s in theirs)
    return any(s.get("speaker") == "me" and str(s.get("text") or "").strip() and float(s["start"]) >= last - 0.5
               for s in segments)


def call_outcome(segments, them_seconds) -> str:
    """answered | voicemail | no_answer (the module docstring has the rule)."""
    them = float(them_seconds or 0)
    if them < MACHINE_MAX_THEM_SECONDS:
        theirs = _words(segments, "them")
        if GREETING.search(theirs):
            return "voicemail" if _left_a_message(segments) else "no_answer"
        if NOT_REACHED.search(theirs):
            return "no_answer"
    return "answered" if them >= ANSWER_MIN_THEM_SECONDS else "no_answer"


def first_name(name) -> str:
    return interactions_service.first_name(name)


def transcript_text(segments, me_name, them_name) -> str | None:
    """The transcript as the contact page shows it: one line per turn, "Name: words", in time order,
    a speaker's segments in a row joined into one line. None when nobody said anything. Cut to the
    interactions' TRANSCRIPT_MAX."""
    labels = {"me": first_name(me_name) or "Me", "them": first_name(them_name) or THEM_WORD}
    lines: list = []
    last = None
    for s in sorted(segments, key=lambda s: (float(s["start"]), float(s["end"]))):
        text = re.sub(r"\s+", " ", str(s.get("text") or "")).strip()
        if not text:
            continue
        if s["speaker"] == last:
            lines[-1] += " " + text
        else:
            lines.append("%s: %s" % (labels[s["speaker"]], text))
            last = s["speaker"]
    if not lines:
        return None
    out = "\n".join(lines)
    limit = interactions_service.TRANSCRIPT_MAX
    if len(out) > limit:
        out = out[:limit - len(CUT)].rstrip() + CUT
    return out


def speech_seconds(segments) -> dict:
    """Seconds of speech on each side, read from the segments (when the recorder sent none)."""
    out = {"me": 0.0, "them": 0.0}
    for s in segments:
        if str(s.get("text") or "").strip():
            out[s["speaker"]] += max(0.0, float(s["end"]) - float(s["start"]))
    return out


# ── the heartbeat and the intents ────────────────────────────────────────────────────────────────
def recorder_state(conn, user_id) -> dict:
    """{state, last_seen_at} of the person's recorder: "none" without a key that is on, "on" when one
    of their keys was seen in the last SEEN_SECONDS, else "off" (the Call button warns)."""
    row = conn.execute(
        "select count(*)::integer as n, max(last_seen_at) as seen,"
        " coalesce(bool_or(last_seen_at >= bd_now() - make_interval(secs => %s)), false) as fresh"
        " from recorder_keys where user_id = %s and turned_off_at is null", (SEEN_SECONDS, user_id)).fetchone()
    if not row["n"]:
        return {"state": "none", "last_seen_at": None}
    return {"state": "on" if row["fresh"] else "off", "last_seen_at": serialize.ts(row["seen"])}


def fetch_intent(conn, intent_id):
    row = conn.execute(serialize.CALL_INTENT_SELECT + " where ci.id = %s", (intent_id,)).fetchone()
    return serialize.call_intent(row) if row else None


def latest_intent(conn, user_id):
    """The person's latest unused call intent from the last INTENT_WINDOW_SECONDS, or None."""
    row = conn.execute(
        serialize.CALL_INTENT_SELECT + " where ci.user_id = %s and ci.used_at is null"
        " and ci.created_at > bd_now() - make_interval(secs => %s)"
        " order by ci.created_at desc, ci.id desc limit 1", (user_id, INTENT_WINDOW_SECONDS)).fetchone()
    return serialize.call_intent(row) if row else None


# ── filing an upload ─────────────────────────────────────────────────────────────────────────────
def _answer(result, duplicate, outcome, interaction_id=None, unmatched_call_id=None) -> dict:
    return {"result": result, "duplicate": duplicate, "outcome": outcome,
            "interaction_id": interaction_id, "unmatched_call_id": unmatched_call_id}


def file_upload(conn, person: dict, up: dict) -> dict:
    """File one checked upload (see the router's _upload for its keys) in the caller's transaction.
    Idempotent on (PROVIDER, the recorder's call id) through integration_events: the same call sent
    again answers what the first one did, with duplicate true."""
    call_id = up["recorder_call_id"]
    segments = up["segments"]
    seconds = up["speech_seconds"] or speech_seconds(segments)
    outcome = call_outcome(segments, seconds["them"])
    payload = {"user_id": person["id"], "intent_id": up["intent_id"], "started_at": up["started_at"].isoformat(),
               "ended_at": up["ended_at"].isoformat(), "duration_s": up["duration_s"], "segments": len(segments),
               "speech_seconds": seconds, "outcome": outcome}     # never a word of the call
    fresh = conn.execute(
        "insert into integration_events (provider, event_id, event_type, payload) values (%s, %s, %s, %s::jsonb)"
        " on conflict (provider, event_id) do nothing returning event_id",
        (PROVIDER, call_id, EVENT_TYPE, json.dumps(payload))).fetchone()
    if fresh is None:
        ev = conn.execute("select result, interaction_id, payload from integration_events"
                          " where provider = %s and event_id = %s", (PROVIDER, call_id)).fetchone()
        um = conn.execute("select id from unmatched_calls where provider = %s and external_id = %s",
                          (PROVIDER, call_id)).fetchone()
        return _answer(ev["result"], True, (ev["payload"] or {}).get("outcome"), ev["interaction_id"],
                       um["id"] if um else None)

    intent = None
    if up["intent_id"] is not None:
        intent = conn.execute("select * from call_intents where id = %s and user_id = %s and used_at is null"
                              " for update", (up["intent_id"], person["id"])).fetchone()
    contact = None
    if intent is not None:
        contact = conn.execute("select id, name from contacts where id = %s for update",
                               (intent["contact_id"],)).fetchone()

    if contact is None:
        row = conn.execute(
            "insert into unmatched_calls (provider, external_id, kind, direction, occurred_at, duration_s, transcript)"
            " values (%s, %s, 'call', 'out', %s, %s, %s) returning id",
            (PROVIDER, call_id, up["started_at"], up["duration_s"],
             transcript_text(segments, person["name"], None))).fetchone()
        conn.execute("update integration_events set result = 'unmatched' where provider = %s and event_id = %s",
                     (PROVIDER, call_id))
        return _answer("unmatched", False, outcome, unmatched_call_id=row["id"])

    # Filed like a call the person logged: this week's row closes, a touch meets a promise. No next
    # step is suggested here: the call summary (#848) writes it from the transcript.
    logged = interactions_service.log_interaction(
        conn, contact["id"], person, kind="call", outcome=outcome, occurred_at=up["started_at"], direction="out",
        duration_s=up["duration_s"], summary=None, transcript=transcript_text(segments, person["name"], contact["name"]),
        provider=PROVIDER, external_id=call_id, close_task=True, recommend=False)
    iid = logged["interaction"]["id"]
    conn.execute("update call_intents set used_at = bd_now(), recorder_call_id = %s, interaction_id = %s where id = %s",
                 (call_id, iid, intent["id"]))
    conn.execute("update integration_events set result = 'interaction_created', interaction_id = %s"
                 " where provider = %s and event_id = %s", (iid, PROVIDER, call_id))
    return _answer("interaction_created", False, outcome, interaction_id=iid)

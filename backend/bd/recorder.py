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
intent goes to unmatched_calls, with the person, the number of their intent when it was theirs, and
the automatic outcome (kept in its integration event) so it can be told apart and attached. Audio
never reaches the CRM.

WHICH CLICK IS RECORDED (latest_intent, new_intent). A double click (the same person, contact and
number within DOUBLE_CLICK_SECONDS) is one intent. An intent made before one of the person's
recordings was filed is never handed out afterwards, so a leftover click (the first of two, or one
made while the recorder was busy) cannot arm the recorder for a later personal or incoming call.

ONE CALL CLICK, ONE CALL (#845 story 8). The after-a-call sheet still opens on a Call click, and the
person may save it before or after the recording arrives. Whichever comes second joins the first,
once per intent (call_intents.merged_at), so the timeline and the weekly count see one call:
  * the recording arrives second (file_upload): the person's own call logged on that contact since
    the click gets the transcript, the duration and the recording's ids; their outcome and words stay;
  * the sheet is saved second (join_own_log, from POST /api/bd/contacts/{id}/interactions): the
    recorded call filed in the last MERGE_WINDOW_SECONDS takes the person's outcome and words.
A person's word beats the automatic outcome. An entry dated before the click is another call.

THE RECORDER'S CALL ID is unique per person: the event and the interaction's external id are
"<user id>:<recorder_call_id>" (event_key), so two recorders that pick the same id never meet.

RECORDER KEYS. new_key() is 32 random bytes behind KEY_PREFIX; only hash_key(key), its SHA-256, is
stored (the key is random, so a slow password hash would add nothing), and it is looked up by that
hash with an index, never compared character by character. A key acts as its person on the recorder
routes only: the tool's sign-in gate opens exactly those two paths without a Google sign-in
(main._AUTH_PUBLIC_PATHS), and any other route reads the key as a bad sign-in. Nothing here logs a key
or a word of a call.

THE RECORDER STATUS (#852). Each check-in may carry the computer's name (COMPUTER_HEADER); the key
keeps the latest one that computer_name() accepts (a short, printable name; anything else is ignored
and the check-in counts all the same). This module owns the one "is it fresh" rule (FRESH_SQL, with
SEEN_SECONDS passed as a query parameter) and the one status rule (key_status: turned_off,
never_connected, connected, not_running); serialize only formats. recorder_state() is the signed-in
person's: "on" (connected) when one of their keys that is on is connected, "off" (not connected) when
they have a key that is on but none is, "none" (not set up) without one; the names are the computers
it runs on, or, when off, the newest one that reported a name. BD Admin reads each key's own status
(key_rows, formatted by serialize.recorder_key). The name is never logged.

HOW A RECORDED CALL WENT (call_outcome) is decided from the seconds of speech on the other side and
their OPENING words (opening(): what they said before the salesperson first spoke, or their first
turn when the salesperson said "Hello?" first; a "voicemail" or "not available" said later in a
back-and-forth is the talk, never a greeting), and a person can change it later with the usual
entry edit:
  * a voicemail greeting in their opening (GREETING) while they spoke under MACHINE_MAX_THEM_SECONDS:
    voicemail when the salesperson spoke after it (they left a message), else no_answer;
  * the phone network in their opening saying the call did not get through (NOT_REACHED): no_answer;
  * otherwise answered when they spoke ANSWER_MIN_THEM_SECONDS or more, else no_answer (a call that
    drops after a "Hello?", or nobody at all).
Record a Call (#885) reads its one voice track through this same rule (recordings.heard_outcome): its
opening is its first sentences up to a pause, a sound, a question or a greeting, and since that track
cannot tell the two voices apart, all its speech is what counts as someone talking (call_outcome's
spoke_seconds) and "voicemail" alone is a greeting only as the first thing heard (its `greeting`).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import secrets

from . import call_check, company_facts, interactions_service, serialize
from .contacts_service import COMPANY_DELETED_KIND, CONTACT_DELETED_KIND
from .phone import to_e164

PROVIDER = "treadwell-recorder"
EVENT_TYPE = "recorded_call"
KEY_PREFIX = "twrec_"
INTENT_WINDOW_SECONDS = 120          # a Call click older than this is never recorded
SEEN_SECONDS = 30                    # a recorder not seen for longer is off (the Call button warns)
COMPUTER_HEADER = "x-recorder-computer"   # the computer's name, sent by the recorder on each check-in (#852)
COMPUTER_NAME_MAX = 64
DOUBLE_CLICK_SECONDS = 3             # the same Call clicked again this soon is the same click
MERGE_WINDOW_SECONDS = 30 * 60       # the sheet saved this long after the recording is still that call
BEFORE_CLICK = _dt.timedelta(minutes=5)   # an entry dated earlier than the click (less this) is another call
JOIN_KINDS = ("call", "voicemail")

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


_PRINTABLE = re.compile(r"[\x20-\x7e]+")


def computer_name(header) -> str | None:
    """The computer's name from a check-in's COMPUTER_HEADER, trimmed: kept only when it is 1 to
    COMPUTER_NAME_MAX plain printable characters (ASCII; a header arrives as latin-1), else None,
    which leaves the name the key has. Never an error: a bad name never fails the check-in."""
    if not isinstance(header, str):
        return None
    name = header.strip()
    if not name or len(name) > COMPUTER_NAME_MAX or not _PRINTABLE.fullmatch(name):
        return None
    return name


# ── how the call went, and its transcript ────────────────────────────────────────────────────────
def _spoken(segments, speaker) -> list:
    return sorted((s for s in segments if s.get("speaker") == speaker and str(s.get("text") or "").strip()),
                  key=lambda s: (float(s["start"]), float(s["end"])))


def opening(segments) -> list:
    """The other side's OPENING: their segments that start before the salesperson's first words
    after the other side began, i.e. what they said before the salesperson spoke, or their whole
    first turn when the salesperson said "Hello?" first. A greeting or the network's message is
    always here; a word said later in a back-and-forth never is."""
    theirs = _spoken(segments, "them")
    if not theirs:
        return []
    began = float(theirs[0]["start"])
    replies = [float(s["start"]) for s in _spoken(segments, "me") if float(s["start"]) > began]
    cut = min(replies) if replies else float("inf")
    return [s for s in theirs if float(s["start"]) < cut]


def _left_a_message(segments, opened) -> bool:
    """The salesperson spoke after the opening ended (after the greeting)."""
    end = max(float(s["end"]) for s in opened)
    return any(float(s["start"]) >= end - 0.5 for s in _spoken(segments, "me"))


def call_outcome(segments, them_seconds, spoke_seconds=None, greeting=GREETING) -> str:
    """answered | voicemail | no_answer (the module docstring has the rule). `spoke_seconds`, the speech
    that counts as the other side answering, is `them_seconds` unless given: a one-voice-track
    recording (Record a Call) gives all its speech, since it cannot tell whose it is. `greeting`, the
    voicemail words, is GREETING unless given: the one track gives its own (recordings.ONE_TRACK_GREETING),
    since a word the salesperson says may be in its opening."""
    them = float(them_seconds or 0)
    spoke = them if spoke_seconds is None else float(spoke_seconds or 0)
    if them < MACHINE_MAX_THEM_SECONDS:
        opened = opening(segments)
        words = " ".join(str(s["text"]).strip() for s in opened)
        if greeting.search(words):
            return "voicemail" if _left_a_message(segments, opened) else "no_answer"
        if NOT_REACHED.search(words):
            return "no_answer"
    return "answered" if spoke >= ANSWER_MIN_THEM_SECONDS else "no_answer"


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


# ── the heartbeat, the recorder status and the intents ──────────────────────────────────────────
# A key seen in the last SEEN_SECONDS, as a `fresh` column of a query on recorder_keys k. Its one
# placeholder is SEEN_SECONDS, passed as the query's FIRST parameter, never pasted into the text.
FRESH_SQL = "coalesce(k.last_seen_at >= bd_now() - make_interval(secs => %s), false) as fresh"

# BD Admin's rows (serialize.recorder_key formats them): read through key_rows, which passes SEEN_SECONDS.
KEY_SELECT = (
    "select k.id, k.user_id, u.name as user_name, k.label, k.hint, k.created_at, k.last_seen_at,"
    " k.turned_off_at, k.computer_name, " + FRESH_SQL +
    " from recorder_keys k join users u on u.id = k.user_id"
)


def key_status(row) -> str:
    """How a key's recorder is doing (#852), from a row with turned_off_at, last_seen_at and fresh
    (FRESH_SQL): turned_off (the key is off, whenever it was seen), never_connected (never seen: not
    installed yet), connected (seen in the last SEEN_SECONDS) or not_running (seen before, not
    lately: installed, not running)."""
    if row["turned_off_at"] is not None:
        return "turned_off"
    if row["last_seen_at"] is None:
        return "never_connected"
    return "connected" if row["fresh"] else "not_running"


def key_rows(conn, tail="", params=()) -> list:
    """KEY_SELECT rows, `tail` (a where and/or order clause) and its `params` added, each with its
    `status` (key_status)."""
    rows = conn.execute(KEY_SELECT + tail, (SEEN_SECONDS, *params)).fetchall()
    return [dict(r, status=key_status(r)) for r in rows]


def _computer_names(rows) -> list:
    """The computer names of these rows, in their order, each once; a key that never sent one adds none."""
    names: list = []
    for r in rows:
        if r["computer_name"] and r["computer_name"] not in names:
            names.append(r["computer_name"])
    return names


def recorder_state(conn, user_id) -> dict:
    """{state, last_seen_at, computer_names} of the person's recorder, from their keys that are on:
    "none" without one; "on" when one of them is connected (key_status), else "off" (the Call button
    warns). last_seen_at is the latest check-in of any of them. computer_names: when on, the names
    of the computers it runs on (the connected keys), latest first; when off, the name of the newest
    key that reported one (the computer it last checked in from that we can name)."""
    rows = conn.execute(
        "select k.last_seen_at, k.turned_off_at, k.computer_name, " + FRESH_SQL + " from recorder_keys k"
        " where k.user_id = %s and k.turned_off_at is null order by k.last_seen_at desc nulls last, k.id desc",
        (SEEN_SECONDS, user_id)).fetchall()
    if not rows:
        return {"state": "none", "last_seen_at": None, "computer_names": []}
    running = [r for r in rows if key_status(r) == "connected"]
    if running:
        # Connected: name only the computers it is running on now, never one it ran on before.
        state, names = "on", _computer_names(running)
    else:
        # Not connected: the newest computer that named itself, even when a newer key never did.
        state, names = "off", _computer_names(rows)[:1]
    return {"state": state, "last_seen_at": serialize.ts(rows[0]["last_seen_at"]), "computer_names": names}


def fetch_intent(conn, intent_id):
    row = conn.execute(serialize.CALL_INTENT_SELECT + " where ci.id = %s", (intent_id,)).fetchone()
    return serialize.call_intent(row) if row else None


def new_intent(conn, user_id, contact_id, phone) -> int:
    """A Call click's intent id. The same person clicking the same number of the same contact again
    within DOUBLE_CLICK_SECONDS gets the intent the first click made: a double click is one call."""
    again = conn.execute(
        "select id from call_intents where user_id = %s and contact_id = %s and phone is not distinct from %s"
        " and used_at is null and created_at > bd_now() - make_interval(secs => %s)"
        " order by created_at desc, id desc limit 1", (user_id, contact_id, phone, DOUBLE_CLICK_SECONDS)).fetchone()
    if again is not None:
        return again["id"]
    return conn.execute("insert into call_intents (user_id, contact_id, phone) values (%s, %s, %s) returning id",
                        (user_id, contact_id, phone)).fetchone()["id"]


def latest_intent(conn, user_id):
    """The person's latest unused call intent from the last INTENT_WINDOW_SECONDS, or None. One made
    before any of their recordings was filed (used_at) is retired: the first of a double click, or a
    click made while the recorder was busy, never arms it afterwards."""
    row = conn.execute(
        serialize.CALL_INTENT_SELECT + " where ci.user_id = %s and ci.used_at is null"
        " and ci.created_at > bd_now() - make_interval(secs => %s)"
        " and not exists (select 1 from call_intents u where u.user_id = ci.user_id"
        "                 and u.used_at is not null and u.used_at >= ci.created_at)"
        " order by ci.created_at desc, ci.id desc limit 1", (user_id, INTENT_WINDOW_SECONDS)).fetchone()
    return serialize.call_intent(row) if row else None


# ── filing an upload ─────────────────────────────────────────────────────────────────────────────
def event_key(user_id, call_id) -> str:
    """The integration event's id and the interaction's external id of a recorded call: the person's
    id and the recorder's own call id, so one person's id never meets another's."""
    return "%s:%s" % (user_id, call_id)


def _answer(result, duplicate, outcome, interaction_id=None, unmatched_call_id=None) -> dict:
    return {"result": result, "duplicate": duplicate, "outcome": outcome,
            "interaction_id": interaction_id, "unmatched_call_id": unmatched_call_id}


def _own_log(conn, contact_id, user_id, clicked_at):
    """The person's own call on the contact logged (from the after-a-call sheet) since the click and
    not dated before it, not yet joined to a recording (still provider manual), locked; else None."""
    return conn.execute(
        "select * from interactions where contact_id = %s and user_id = %s and provider = 'manual'"
        " and kind in ('call', 'voicemail') and coalesce(direction, 'out') = 'out'"
        " and created_at >= %s and occurred_at >= %s"
        " order by created_at desc, id desc limit 1 for update",
        (contact_id, user_id, clicked_at, clicked_at - BEFORE_CLICK)).fetchone()


def _of_a_deleted_contact(conn, intent_id) -> bool:
    """Was this a Call click, not used yet, on a contact since deleted for good, on their own (#853) or
    with their account (#904)? The delete's one audit line keeps those clicks' ids (ids only) in
    data.call_intents."""
    return conn.execute("select 1 from events where kind = any(%s)"
                        " and data->'call_intents' @> jsonb_build_array(%s::bigint) limit 1",
                        ([CONTACT_DELETED_KIND, COMPANY_DELETED_KIND], intent_id)).fetchone() is not None


def file_upload(conn, person: dict, up: dict) -> dict:
    """File one checked upload (see the router's _upload for its keys) in the caller's transaction.
    Idempotent on (PROVIDER, event_key(person, the recorder's call id)) through integration_events:
    the same call sent again by the same person answers what the first one did, with duplicate true."""
    key = event_key(person["id"], up["recorder_call_id"])
    segments = up["segments"]
    seconds = up["speech_seconds"] or speech_seconds(segments)
    outcome = call_outcome(segments, seconds["them"])
    payload = {"user_id": person["id"], "intent_id": up["intent_id"], "started_at": up["started_at"].isoformat(),
               "ended_at": up["ended_at"].isoformat(), "duration_s": up["duration_s"], "segments": len(segments),
               "speech_seconds": seconds, "outcome": outcome}     # never a word of the call
    fresh = conn.execute(
        "insert into integration_events (provider, event_id, event_type, payload) values (%s, %s, %s, %s::jsonb)"
        " on conflict (provider, event_id) do nothing returning event_id",
        (PROVIDER, key, EVENT_TYPE, json.dumps(payload))).fetchone()
    if fresh is None:
        ev = conn.execute("select result, interaction_id, payload from integration_events"
                          " where provider = %s and event_id = %s", (PROVIDER, key)).fetchone()
        um = conn.execute("select id from unmatched_calls where provider = %s and external_id = %s",
                          (PROVIDER, key)).fetchone()
        return _answer(ev["result"], True, (ev["payload"] or {}).get("outcome"), ev["interaction_id"],
                       um["id"] if um else None)

    intent, named = None, None
    if up["intent_id"] is not None:
        named = conn.execute("select * from call_intents where id = %s and user_id = %s for update",
                             (up["intent_id"], person["id"])).fetchone()
        intent = named if named is not None and named["used_at"] is None else None
    if named is None and up["intent_id"] is not None and _of_a_deleted_contact(conn, up["intent_id"]):
        # The Call click was on a contact deleted for good since (#853): the call is theirs, and
        # nothing about them is kept, so it is dropped rather than kept as an unknown call.
        conn.execute("update integration_events set result = 'ignored' where provider = %s and event_id = %s",
                     (PROVIDER, key))
        return _answer("ignored", False, outcome)
    contact = None
    if intent is not None:
        contact = conn.execute("select id, name from contacts where id = %s for update",
                               (intent["contact_id"],)).fetchone()

    if contact is None:
        # Something to tell it by on the Admin page: the number of the person's own intent (used up or
        # too old), and who recorded it and how it went (its integration event's user_id and outcome).
        row = conn.execute(
            "insert into unmatched_calls (provider, external_id, kind, direction, from_e164, occurred_at, duration_s,"
            " transcript) values (%s, %s, 'call', 'out', %s, %s, %s, %s) returning id",
            (PROVIDER, key, to_e164(named["phone"]) if named is not None else None, up["started_at"],
             up["duration_s"], transcript_text(segments, person["name"], None))).fetchone()
        conn.execute("update integration_events set result = 'unmatched' where provider = %s and event_id = %s",
                     (PROVIDER, key))
        return _answer("unmatched", False, outcome, unmatched_call_id=row["id"])

    transcript = transcript_text(segments, person["name"], contact["name"])
    own = _own_log(conn, contact["id"], person["id"], intent["created_at"])
    if own is not None:
        # The person saved the sheet first: their entry is this call. It gains the transcript, the
        # measured length and the recording's ids; their outcome and words stay, and nothing that
        # followed from their log (the touch, the next step) happens twice.
        conn.execute("update interactions set transcript = %s, duration_s = %s, provider = %s, external_id = %s"
                     " where id = %s", (transcript, up["duration_s"], PROVIDER, key, own["id"]))
        conn.execute("update call_intents set used_at = bd_now(), recorder_call_id = %s, interaction_id = %s,"
                     " merged_at = bd_now() where id = %s", (up["recorder_call_id"], own["id"], intent["id"]))
        conn.execute("update integration_events set result = 'interaction_updated', interaction_id = %s,"
                     " payload = payload || jsonb_build_object('outcome', %s::text)"
                     " where provider = %s and event_id = %s", (own["id"], own["outcome"], PROVIDER, key))
        # It is a Recorded call now, and waits for the person's check (#1096); with their own words as its
        # summary (or no speech) there is nothing of Claude's to check.
        call_check.start(conn, own["id"], speech=bool(transcript) and not (own["summary"] or "").strip())
        return _answer("interaction_updated", False, own["outcome"], interaction_id=own["id"])

    # Filed like a call the person logged: a touch meets a promise, and this week's row stays open (only
    # Done closes it, #1011). No next step is suggested here: the call summary (#848) writes it from the
    # transcript.
    logged = interactions_service.log_interaction(
        conn, contact["id"], person, kind="call", outcome=outcome, occurred_at=up["started_at"], direction="out",
        duration_s=up["duration_s"], summary=None, transcript=transcript,
        provider=PROVIDER, external_id=key, recommend=False)
    iid = logged["interaction"]["id"]
    call_check.start(conn, iid, speech=bool(transcript))          # it waits for the person's check (#1096)
    conn.execute("update call_intents set used_at = bd_now(), recorder_call_id = %s, interaction_id = %s where id = %s",
                 (up["recorder_call_id"], iid, intent["id"]))
    conn.execute("update integration_events set result = 'interaction_created', interaction_id = %s"
                 " where provider = %s and event_id = %s", (iid, PROVIDER, key))
    return _answer("interaction_created", False, outcome, interaction_id=iid)


def join_own_log(conn, contact_id, person, *, kind, outcome, occurred_at=None, direction=None, summary=""):
    """The after-a-call sheet saved AFTER the recording arrived: the person's call on this contact is
    the recorded one their latest Call click filed in the last MERGE_WINDOW_SECONDS, not yet joined.
    It takes their outcome (and their words, when they wrote some) and gets the next step to confirm a
    logged call gets. Returns log_interaction's shape, or None when there is nothing to join (another
    kind, an incoming call, an entry dated before the click): the caller logs a new row then.
    `kind`/`outcome` are already normalised; `occurred_at` is the parsed time or None (now)."""
    if kind not in JOIN_KINDS or (direction or "out") != "out":
        return None
    row = conn.execute(
        "select i.*, ci.id as intent_id, ci.created_at as clicked_at from call_intents ci"
        " join interactions i on i.id = ci.interaction_id"
        " where ci.user_id = %s and ci.contact_id = %s and ci.used_at is not null and ci.merged_at is null"
        " and ci.used_at >= bd_now() - make_interval(secs => %s) and i.provider = %s"
        " order by ci.used_at desc, ci.id desc limit 1 for update of ci, i",
        (person["id"], contact_id, MERGE_WINDOW_SECONDS, PROVIDER)).fetchone()
    if row is None or (occurred_at is not None and occurred_at < row["clicked_at"] - BEFORE_CLICK):
        return None
    changes = {"kind": kind, "outcome": outcome}
    if summary:
        changes["summary"] = summary
        call_check.mark_checked(conn, row["id"])     # the person's words are its summary: nothing of Claude's (#1096)
    irow = interactions_service.update_interaction(conn, row, changes)
    conn.execute("update call_intents set merged_at = bd_now() where id = %s", (row["intent_id"],))
    crow = interactions_service.recompute_contact(conn, contact_id)
    rec = interactions_service.make_recommendation(conn, crow, irow)
    return {"interaction": irow, "contact": crow, "recommendation": rec,
            "missed_call": company_facts.is_miss(irow["kind"], irow["outcome"])}

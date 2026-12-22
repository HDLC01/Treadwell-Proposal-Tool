"""Record a Call's audio (#883, #884; GLOSSARY.md "Record a Call", "Recorded call"). The rules and the
files are here; bd/routers/recordings.py checks who is calling and shapes the answers.

THE FLOW. On a BD contact a salesperson presses Record a Call, makes the call on their own phone held
on speaker, and presses Stop Recording. The page uploads the audio FIRST, as the raw body of
POST /api/bd/contacts/{id}/recordings. The router checks who is calling, the fields and the contact
before it reads a byte of the body; then Upload streams the body into a part file in folder(), counting
it against MAX_BYTES and checking it starts like the format it claims. Only a whole, checked file is
filed: file_call() logs the call on the contact as a Recorded call (kind call, provider PROVIDER, owned
by the caller, with its length, no transcript yet) and adds its call_recordings row, and the part file
is renamed to <interaction id>.<format> in the same transaction (os.replace, after an fsync, so the
name only ever points at a complete file).

HOW IT WENT. A call must have an outcome, and nobody knows it yet: it is filed as no_answer, so it
never counts as a live talk or moves Last connection before anyone has heard it. The transcript
(#885) decides it with the Call recorder's opening-words rule, and what the person picks in the
after-a-call box wins. Like any call, it leaves the company's row on this week's lists open: only Done
closes a row (#1011).

THE TRANSCRIPT (#885). After the upload the page runs Whisper in the browser and sends its segments
({start, end, text}, seconds into the recording) to POST /api/bd/interactions/{id}/transcript.
save_transcript() keeps them on the call as ONE voice track (the phone was on speaker, so who said what
is not known): one line per turn (transcript_text), Whisper's notes on sounds dropped ([BLANK_AUDIO],
(phone ringing), *beep*: strip_notes). It decides how the call went (heard_outcome) with the Call recorder's
own rule, recorder.call_outcome, read through the one track:
  * the speech is read a SENTENCE at a time (sentences()): Whisper's segments come at sentence level,
    ignore who is speaking and usually run on from each other (the next starts where the last ended),
    so a segment, or a pause between segments, cannot say where one voice stopped;
  * the other side's OPENING (on a call the salesperson places, the other side speaks first: "Hello?",
    a voicemail greeting, the network) is the first sentences, up to and including the first that is
    followed by a pause of TURN_GAP_S or more or by a sound (Whisper's note on the beep), asks a
    question ("Hello?"), or holds a greeting (ONE_TRACK_GREETING) or the network's words
    (recorder.NOT_REACHED). Every later sentence is the salesperson's, so a message left straight after
    the greeting is one, and a "voicemail" or "not available" said after the "Hello?" is the talk;
  * the opening's seconds are how long the other side spoke (a greeting or the network decides only
    while that is short), and ALL the speech is what counts as someone talking (spoke_seconds), since
    one track cannot tell the two voices apart. A live talk also needs more than one sentence: one
    sentence alone is one side ("Nobody's picking up, I'll try tomorrow");
  * the greeting words are the Call recorder's, but "voicemail" alone counts only as the first thing
    heard ("This is Dana's voicemail"): later in the opening it may be the salesperson's ("Did you get
    my voicemail?").
It is a reading of one voice, and can be wrong (a greeting with none of the words, a talk with no
pause or question at the start): the after-a-call box opens on it for the person to confirm or change.
A recording with no speech at all is no_answer, with no transcript; its audio stays. The outcome is
written as a person's edit would be (interactions_service.update_interaction: a live talk moves Last
connection and meets the next step it reaches), unless a person already picked one
(call_recordings.outcome_picked_at, set by mark_picked from PATCH /api/bd/interactions/{id}): what they
picked wins. The transcript is made once: sent again, it changes nothing. The call summary worker
(call_summary.py) then summarises it like a Call recorder's call.

SENT TWICE. The page names each recording (recording_id, made in the browser) and sends it again
after a failed answer. The call's external id is "<user id>:<recording_id>" (event_key), unique with
the provider, so the same recording is filed once and the second copy is thrown away; the same id on
another contact is a conflict.

NEVER LOGGED: a byte of the audio, a word of the transcript, or the contact. The router logs one line
per call filed (its id, the caller's id, the format, the size and the length) and one per transcript
(the call's id, the caller's id, the number of segments, the seconds of speech and how it went).

THE BODY LIMIT IN FRONT. BD is served on the tool's own host (/api/bd/), so an upload passes the
tool's nginx block first. nginx's default body limit is 1 MB (about 6 minutes of a call), so that
block must allow more than MAX_BYTES: deploy/install-vps.sh sets client_max_body_size 25M, and the
staging and prod blocks on the VPS must say the same (`sudo nginx -T | grep client_max_body_size`;
tests/test_bd_record_a_call_api.py holds the script to it). Past nginx's limit the answer is nginx's
own HTML 413; the page treats it like this module's 413 and offers the recording as a download.

ON DISK. BD_RECORDINGS_DIR (bd/config.py), a folder on the tool's data volume, outside the repo, made
when the first recording arrives. Part files start with ".part-" and are removed on any failure. When
a call is deleted (DELETE /api/bd/interactions/{id}) or its contact is deleted for good, its file is
removed after the delete commits (remove()). #887 copies each file to Dropbox and deletes the server
copy after 90 days (call_recordings.audio_deleted_at).
"""
from __future__ import annotations

import logging
import os
import pathlib
import re
import secrets
from typing import NamedTuple

from . import call_check, config, interactions_service, recorder

log = logging.getLogger("bd.recordings")

PROVIDER = "record-a-call"
MAX_BYTES = 24 * 1024 * 1024          # about 2 hours at the page's 24 kbit/s; the tool's nginx allows 25 MB
LONGEST_CALL_S = 24 * 60 * 60
RECORDING_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PART_PREFIX = ".part-"


class Format(NamedTuple):
    """A format a browser's MediaRecorder makes: its Content-Type (without the codecs) and the bytes
    every such file has at `at`."""
    media_type: str
    at: int
    magic: bytes


# The one list of formats. The table's check (migration 013) and the page's TYPES (bd-record.js) say
# the same; tests/test_bd_record_a_call_api.py holds them to it.
FORMATS = {
    "webm": Format("audio/webm", 0, b"\x1a\x45\xdf\xa3"),    # the EBML signature (Chrome, Edge, Firefox)
    "ogg": Format("audio/ogg", 0, b"OggS"),                  # Firefox
    "mp4": Format("audio/mp4", 4, b"ftyp"),                  # an "ftyp" box first (Safari)
}
SNIFF_BYTES = max(f.at + len(f.magic) for f in FORMATS.values())

TOO_BIG = "That recording is too big to save. The limit is 24 MB, about 2 hours."
BAD_FORMAT = "That recording's format can't be saved. Record it in Chrome, Edge, Firefox or Safari."
EMPTY = "The recording is empty."
NO_RECORDING = "That call has no recording."
GONE = "This recording is no longer on the server."
ON_ANOTHER_CONTACT = "That recording was already saved on another contact."


class TooBig(Exception):
    """The body passed MAX_BYTES."""


class BadFormat(Exception):
    """The body does not start like the format it claims, or is too short to be one."""


class Empty(Exception):
    """No body at all."""


def format_of(content_type) -> str | None:
    """"audio/webm;codecs=opus" -> "webm"; None for anything a browser's recorder does not make."""
    base = str(content_type or "").split(";", 1)[0].strip().lower()
    return next((fmt for fmt, f in FORMATS.items() if f.media_type == base), None)


def looks_like(fmt: str, head: bytes) -> bool:
    """Does a file start the way `fmt` always starts (its Format's magic bytes, at their place)?"""
    f = FORMATS.get(fmt)
    return f is not None and head[f.at:f.at + len(f.magic)] == f.magic


def folder() -> pathlib.Path:
    return pathlib.Path(config.BD_RECORDINGS_DIR)


def file_name(interaction_id: int, fmt: str) -> str:
    return "%d.%s" % (int(interaction_id), fmt)


def event_key(user_id, recording_id) -> str:
    return "%s:%s" % (user_id, recording_id)


class Upload:
    """One body being saved: written to a part file in folder(), counted against MAX_BYTES, and
    checked to start like `fmt`. place() renames it to its call's name; discard() removes it."""

    def __init__(self, fmt: str):
        self.fmt = fmt
        self.size = 0
        self._head = b""
        where = folder()
        where.mkdir(parents=True, exist_ok=True)
        self.path = where / (PART_PREFIX + secrets.token_hex(8))
        self._f = open(self.path, "xb")

    def write(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.size += len(chunk)
        if self.size > MAX_BYTES:
            raise TooBig()
        if len(self._head) < SNIFF_BYTES:
            self._head += chunk[:SNIFF_BYTES - len(self._head)]
        self._f.write(chunk)

    def finish(self) -> None:
        """The body is all here: flushed to disk, and checked."""
        self._f.flush()
        os.fsync(self._f.fileno())
        self._f.close()
        if self.size == 0:
            raise Empty()
        if not looks_like(self.fmt, self._head):
            raise BadFormat()

    def discard(self) -> None:
        try:
            self._f.close()
        except OSError:
            pass
        _unlink(self.path)

    def place(self, interaction_id: int) -> pathlib.Path:
        """Rename the checked file to its call's name (atomic within the folder)."""
        final = self.path.parent / file_name(interaction_id, self.fmt)
        os.replace(self.path, final)
        self.path = final
        return final


def _unlink(path: pathlib.Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("could not remove a recording file: %s", exc.__class__.__name__)


# ── filing ───────────────────────────────────────────────────────────────────────────────────────
def existing_call(conn, user_id, recording_id):
    """The call this person's recording was already filed as, or None."""
    return conn.execute("select id, contact_id from interactions where provider = %s and external_id = %s",
                        (PROVIDER, event_key(user_id, recording_id))).fetchone()


def file_call(conn, person: dict, contact_id: int, *, recording_id: str, started_at, duration_s: int,
              upload: Upload) -> int:
    """File the recorded call and its recording row in the caller's transaction, and give the saved file
    its name. Returns the interaction id. The caller has locked the contact and checked existing_call."""
    logged = interactions_service.log_interaction(
        conn, contact_id, person, kind="call", outcome="no_answer", occurred_at=started_at, direction="out",
        duration_s=duration_s, summary=None, transcript=None, provider=PROVIDER,
        external_id=event_key(person["id"], recording_id), recommend=False)
    iid = logged["interaction"]["id"]
    call_check.start(conn, iid)                 # it waits for the person's check (#1096)
    conn.execute("insert into call_recordings (interaction_id, file_name, format, size_bytes, duration_s)"
                 " values (%s, %s, %s, %s, %s)",
                 (iid, file_name(iid, upload.fmt), upload.fmt, upload.size, duration_s))
    upload.place(iid)
    return iid


# ── reading and removing ─────────────────────────────────────────────────────────────────────────
def recording_of(conn, interaction_id):
    """The call_recordings row of a call, or None."""
    return conn.execute("select * from call_recordings where interaction_id = %s", (interaction_id,)).fetchone()


def path_of(row) -> pathlib.Path:
    """The file of a call_recordings row (its name is always "<id>.<format>", the table's check)."""
    return folder() / file_name(row["interaction_id"], row["format"])


def files_of_call(conn, interaction_id) -> list:
    row = recording_of(conn, interaction_id)
    return [path_of(row)] if row else []


def files_of_contact(conn, contact_id) -> list:
    rows = conn.execute("select r.interaction_id, r.format from call_recordings r"
                        " join interactions i on i.id = r.interaction_id where i.contact_id = %s",
                        (contact_id,)).fetchall()
    return [path_of(r) for r in rows]


def remove(paths) -> None:
    """Remove these recording files (after the delete that orphaned them has committed)."""
    for p in paths:
        _unlink(pathlib.Path(p))


# ── the transcript (#885) ────────────────────────────────────────────────────────────────────────
TURN_GAP_S = 1.0                   # a pause this long or longer ends a turn (and the opening)
MAX_SEGMENTS = 10000               # about one every second of a 2-hour call, and more
SEGMENT_TEXT_MAX = 2000
# Whisper's notes on what it heard that is not speech: [BLANK_AUDIO], [ Silence ], (phone ringing), *beep*.
# A note runs from its opening mark to the first closing one after it (strip_notes).
NOTE_CLOSE = {"[": "]", "(": ")", "*": "*"}
NOTE_OPEN = re.compile(r"[\[(*]")
SENTENCE_END = re.compile(r"(?<=[.?!])\s+")
ASKS = re.compile(r"\?[\"')\]]*$")
# The Call recorder's voicemail words, read on one track (the module docstring): "voicemail" alone only in
# the first sentence heard (the opening's words are joined from its start, so ^ is its first word).
ONE_TRACK_GREETING = re.compile(
    r"\bleave (?:me |us )?(?:a |your )?(?:brief |short |quick )?message\b|\bafter the (?:tone|beep)\b"
    r"|\bvoice ?mail ?box\b|\bmailbox\b|\brecord your message\b|^[^.?!]*\bvoice ?mail\b", re.I)


def strip_notes(text: str) -> tuple:
    """(text with each of Whisper's notes on sounds replaced by a space, whether there was one). Read left
    to right: an opening mark with a closing one after it is a note up to that first closing mark, and the
    text goes on after it; an opening mark with none after it is kept as text. The same as the expression
    \\[[^\\]]*\\]|\\([^)]*\\)|\\*[^*]*\\* replaced everywhere, but in time that grows with the text's
    length, where that expression's grew with its square on a text of "[" with no "]" (each looked to the
    end): the next closing mark of each kind is looked for once and kept until it is passed."""
    out, found, at, n = [], False, 0, len(text)
    close_at: dict = {}            # a closing mark -> where it next is, from the last look (n: nowhere)
    m = NOTE_OPEN.search(text)
    while m:
        i = m.start()
        close = NOTE_CLOSE[text[i]]
        j = close_at.get(close, -1)
        if j <= i:
            j = text.find(close, i + 1)
            close_at[close] = j = n if j < 0 else j
        if j < n:
            out.append(text[at:i])
            out.append(" ")
            found, at = True, j + 1
            m = NOTE_OPEN.search(text, at)
        else:
            m = NOTE_OPEN.search(text, i + 1)
    out.append(text[at:])
    return "".join(out), found


def clean_segments(segments) -> list:
    """The segments that hold speech, in time order, as {start, end, text}: Whisper's notes on sounds
    removed and the spaces tidied; a segment left with no words is dropped."""
    out = []
    for s in segments or ():
        text = re.sub(r"\s+", " ", strip_notes(str(s.get("text") or ""))[0]).strip()
        if text:
            out.append({"start": float(s["start"]), "end": float(s["end"]), "text": text})
    return sorted(out, key=lambda s: (s["start"], s["end"]))


def _speech(segments) -> list:
    """clean_segments, each marked `broken` when a pause of TURN_GAP_S or more, or a sound (a segment
    that was only Whisper's notes, such as *beep*), comes before it."""
    out: list = []
    sound = False
    for s in sorted(segments or (), key=lambda s: (float(s["start"]), float(s["end"]))):
        raw = str(s.get("text") or "")
        bare, noted = strip_notes(raw)
        text = re.sub(r"\s+", " ", bare).strip()
        if not text:
            sound = sound or noted
            continue
        start, end = float(s["start"]), float(s["end"])
        broken = bool(out) and (sound or start - out[-1]["end"] >= TURN_GAP_S)
        out.append({"start": start, "end": end, "text": text, "broken": broken})
        sound = False
    return out


def turns(segments) -> list:
    """The speech, cleaned, in turns: a list of lists of segments, a new one after each pause of
    TURN_GAP_S or more, or a sound."""
    out: list = []
    for s in _speech(segments):
        if out and not s["broken"]:
            out[-1].append(s)
        else:
            out.append([s])
    return [[{k: s[k] for k in ("start", "end", "text")} for s in t] for t in out]


def sentences(segments) -> list:
    """The speech, cleaned, a sentence at a time, as {start, end, text, broken}: a segment's sentences
    share its time by their length, in order; `broken` as in _speech, on a segment's first sentence."""
    out: list = []
    for s in _speech(segments):
        parts = [p for p in SENTENCE_END.split(s["text"]) if p.strip()]
        total = sum(len(p) for p in parts) or 1
        span, done = s["end"] - s["start"], 0
        for k, p in enumerate(parts):
            start = s["start"] + span * done / total
            done += len(p)
            end = s["end"] if k == len(parts) - 1 else s["start"] + span * done / total
            out.append({"start": start, "end": end, "text": p.strip(), "broken": s["broken"] and k == 0})
    return out


def _opening_length(said) -> int:
    """How many of the first sentences are the other side's opening (the module docstring)."""
    for k, s in enumerate(said):
        ends = k + 1 == len(said) or said[k + 1]["broken"] or ASKS.search(s["text"])
        words = " ".join(x["text"] for x in said[:k + 1])
        if ends or ONE_TRACK_GREETING.search(words) or recorder.NOT_REACHED.search(s["text"]):
            return k + 1
    return len(said)


def heard_outcome(segments) -> str:
    """How a one-voice-track call went: answered | voicemail | no_answer, by the Call recorder's rule
    (recorder.call_outcome) with the opening's sentences as the other side's and the later ones as the
    salesperson's; all the speech counts as someone talking, in more than one sentence (the module
    docstring)."""
    said = sentences(segments)
    if not said:
        return "no_answer"
    n = _opening_length(said)
    labelled = [dict(s, speaker="them") for s in said[:n]] + [dict(s, speaker="me") for s in said[n:]]
    seconds = recorder.speech_seconds(labelled)
    heard = recorder.call_outcome(labelled, seconds["them"], spoke_seconds=seconds["them"] + seconds["me"],
                                  greeting=ONE_TRACK_GREETING)
    return "no_answer" if heard == "answered" and len(said) < 2 else heard


def transcript_text(segments) -> str | None:
    """The transcript as the contact page shows it: one voice track, one line per turn. None when
    nothing was said. Cut to the interactions' TRANSCRIPT_MAX."""
    lines = [" ".join(s["text"] for s in t) for t in turns(segments)]
    if not lines:
        return None
    out = "\n".join(lines)
    limit = interactions_service.TRANSCRIPT_MAX
    if len(out) > limit:
        out = out[:limit - len(recorder.CUT)].rstrip() + recorder.CUT
    return out


def speech_seconds(segments) -> float:
    return sum(max(0.0, s["end"] - s["start"]) for s in clean_segments(segments))


def step_of(conn, contact_id) -> dict:
    """The contact's next step, as the after-a-call box gives it back (S15)."""
    row = conn.execute("select next_step, next_step_date, promised_date from contacts where id = %s",
                       (contact_id,)).fetchone()
    return {"next_step": row["next_step"], "next_step_date": row["next_step_date"],
            "promised_date": row["promised_date"]}


def save_transcript(conn, call, rec_row, segments) -> dict:
    """Keep the transcript on the call and file how it went, in the caller's transaction. `call` is
    the locked interactions row, `rec_row` its locked call_recordings row, not transcribed yet.
    Returns {"heard", "interaction": the fresh INTERACTION_SELECT row, "step_before"}."""
    heard = heard_outcome(segments)
    step_before = step_of(conn, call["contact_id"])
    changes = {"transcript": transcript_text(segments)}
    if changes["transcript"] is None:
        call_check.mark_checked(conn, call["id"])        # no speech: nothing to check (#1096)
    if rec_row["outcome_picked_at"] is None:
        changes["kind"], changes["outcome"] = interactions_service.normalize_kind("call", heard)
    interactions_service.update_interaction(conn, call, changes)
    conn.execute("update call_recordings set transcribed_at = bd_now(), heard_outcome = %s where interaction_id = %s",
                 (heard, call["id"]))
    return {"heard": heard, "interaction": interactions_service.fetch_interaction_row(conn, call["id"]),
            "step_before": step_before}


def mark_picked(conn, interaction_id) -> None:
    """A person picked this call's outcome (PATCH /api/bd/interactions/{id}): a transcript made later
    never changes it. A call with no recording has no row, and nothing happens."""
    conn.execute("update call_recordings set outcome_picked_at = bd_now() where interaction_id = %s",
                 (interaction_id,))

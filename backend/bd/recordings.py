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
after-a-call box wins. Like any call, it closes the company's row on this week's lists.

SENT TWICE. The page names each recording (recording_id, made in the browser) and sends it again
after a failed answer. The call's external id is "<user id>:<recording_id>" (event_key), unique with
the provider, so the same recording is filed once and the second copy is thrown away; the same id on
another contact is a conflict.

NEVER LOGGED: a byte of the audio, or the contact. The router logs one line per call filed (its
id, the caller's id, the format, the size and the length).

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

from . import config, interactions_service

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
        external_id=event_key(person["id"], recording_id), close_task=True, recommend=False)
    iid = logged["interaction"]["id"]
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

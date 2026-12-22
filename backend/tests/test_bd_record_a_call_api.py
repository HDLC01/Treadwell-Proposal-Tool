"""Record a Call (#884), seam 1: the upload API and Play, against the real app and a real Postgres.

    POST /api/bd/contacts/{id}/recordings?recording_id=&duration_s=&started_at=     salesperson, admin
         the body is the audio itself (Content-Type audio/webm, audio/ogg or audio/mp4)
    GET  /api/bd/interactions/{id}/recording                                          any BD role

The audio is saved first, on the data volume (BD_RECORDINGS_DIR, a temporary folder here) as
<interaction id>.<format>, and the call is filed on the contact as a Recorded call: kind call, owned by
the caller, with its length, no transcript yet, provider record-a-call. Until the transcript says how it
went (#885) it is filed as No answer, so it never counts as a live talk or moves Last connection.

The fixture seed (bd/ops/fixture_seed.py), its business day pinned to Wed 2026-11-04:
    users     1 Avery Quill (salesperson)  2 Blair Fenn (salesperson)  3 Casey Moret (assistant)
              4 Devon Hale (manager)  5 Emery Stoll (admin)  6 Frankie Oduya (super admin)
              7 Gale Ward (login turned off)
    contacts  21 Dana Whitlow (Avery's), task 302 open on Avery's week
Everything is made up. The "audio" is a few bytes behind each format's real signature.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import pathlib

import pytest

from _bd_conftest import bd_token_headers
from bd import bizdate
from bd import config as bd_config

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE, GALE = 1, 2, 3, 4, 5, 6, 7
DANA, MARISA = 21, 23
DANA_TASK = 302
MB = 1024 * 1024
MARK = b"SECRET-AUDIO-MARKER"          # never in a log line
WEBM = b"\x1aE\xdf\xa3" + MARK * 50    # the EBML signature every WebM starts with
OGG = b"OggS" + MARK * 10
MP4 = b"\x00\x00\x00\x18ftypmp42" + MARK * 10


def upload_path(contact_id, recording_id="rec-0001", duration_s=192, started_at=None):
    started_at = started_at or at(-200)
    q = "recording_id=%s&duration_s=%s&started_at=%s" % (recording_id, duration_s, started_at.replace("+", "%2B"))
    return "/api/bd/contacts/%s/recordings?%s" % (contact_id, q)


def play_path(interaction_id):
    return "/api/bd/interactions/%s/recording" % interaction_id


def at(seconds_from_now):
    return (bizdate.now_central() + dt.timedelta(seconds=seconds_from_now)).replace(microsecond=0).isoformat()


def envelope(r, status, code, message=None):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is False and body["error"] == code, body
    if message is not None:
        assert body["message"] == message, body
    return body


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def count(db, sql, params=()):
    return db.execute("select count(*) as n from " + sql, params).fetchone()["n"]


@pytest.fixture
def rec_dir(bd_app):
    """The folder the recordings land in: the test's own (bd_app points BD_RECORDINGS_DIR there)."""
    return pathlib.Path(bd_config.BD_RECORDINGS_DIR)


def files(folder):
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def send(who, path, body=WEBM, kind="audio/webm;codecs=opus", **kw):
    headers = {"Content-Type": kind} if kind is not None else {}
    return who.post(path, content=body, headers=headers, **kw)


# ── filing ───────────────────────────────────────────────────────────────────────────────────────
def test_stop_saves_the_audio_first_and_files_a_recorded_call(bd_seeded, bd_as_user, bd_db, rec_dir):
    before = bd_db.execute("select last_connection_at from bd.contacts_summary where id = %s", (DANA,)).fetchone()
    started = at(-200)
    got = ok(send(bd_as_user(AVERY), upload_path(DANA, "rec-0001", 192, started)))
    assert got["duplicate"] is False
    i = got["interaction"]
    iid = i["id"]
    assert i["contact_id"] == DANA and i["kind"] == "call" and i["direction"] == "out"
    assert i["outcome"] == "no_answer" and i["counts_as_touch"] is False, "how it went waits for the transcript"
    assert i["duration_s"] == 192 and i["transcript"] is None and i["summary"] is None
    assert i["provider"] == "record-a-call" and i["external_id"] == "1:rec-0001"
    assert i["user"] == {"id": AVERY, "name": "Avery Quill"}
    assert i["occurred_at"] == started
    assert i["recording"] == {"url": play_path(iid), "format": "webm", "duration_s": 192,
                              "size_bytes": len(WEBM), "transcribed_at": None, "outcome_picked_at": None}
    # The audio is on the data volume, named by the call, byte for byte; nothing else is left there.
    assert files(rec_dir) == ["%d.webm" % iid]
    assert (rec_dir / ("%d.webm" % iid)).read_bytes() == WEBM
    row = bd_db.execute("select * from bd.call_recordings where interaction_id = %s", (iid,)).fetchone()
    assert (row["file_name"], row["format"], row["size_bytes"], row["duration_s"]) == ("%d.webm" % iid, "webm",
                                                                                         len(WEBM), 192)
    assert row["dropbox_path"] is None and row["dropbox_copied_at"] is None and row["audio_deleted_at"] is None
    # A recorded call leaves the company's row open on this week's list (#1011: only Done closes a row);
    # a no answer is no live talk.
    assert bd_db.execute("select status from bd.tasks where id = %s", (DANA_TASK,)).fetchone()["status"] == "open"
    after = bd_db.execute("select last_connection_at from bd.contacts_summary where id = %s", (DANA,)).fetchone()
    assert after == before
    # It is in the contact's History, with its recording.
    items = ok(bd_as_user(CASEY).get("/api/bd/contacts/%d/interactions" % DANA))["items"]
    mine = [x["interaction"] for x in items if x["type"] == "interaction" and x["interaction"]["id"] == iid]
    assert mine and mine[0]["recording"]["url"] == play_path(iid)
    # Every other entry says it has no recording.
    assert all(x["interaction"]["recording"] is None for x in items
               if x["type"] == "interaction" and x["interaction"]["id"] != iid)


@pytest.mark.parametrize("kind,body,fmt", [
    ("audio/webm", WEBM, "webm"),
    ("audio/ogg;codecs=opus", OGG, "ogg"),
    ("audio/mp4", MP4, "mp4"),                           # Safari records MP4 (AAC)
    ("AUDIO/MP4; codecs=mp4a.40.2", MP4, "mp4"),
])
def test_each_format_a_browser_records_is_kept_as_itself(bd_seeded, bd_as_user, rec_dir, kind, body, fmt):
    i = ok(send(bd_as_user(AVERY), upload_path(DANA), body=body, kind=kind))["interaction"]
    assert files(rec_dir) == ["%d.%s" % (i["id"], fmt)] and i["recording"]["format"] == fmt


def test_an_admin_records_too(bd_seeded, bd_as_user, rec_dir):
    for who in (EMERY, FRANKIE):
        i = ok(send(bd_as_user(who), upload_path(DANA, "rec-%d" % who)))["interaction"]
        assert i["user"]["id"] == who
    assert len(files(rec_dir)) == 2


@pytest.mark.parametrize("who", [CASEY, DEVON])
def test_an_assistant_or_a_manager_is_refused_and_nothing_is_saved(bd_seeded, bd_as_user, bd_db, rec_dir, who):
    envelope(send(bd_as_user(who), upload_path(DANA)), 403, "forbidden")
    assert files(rec_dir) == [] and count(bd_db, "bd.interactions where provider = 'record-a-call'") == 0


def test_a_turned_off_login_or_no_sign_in_is_refused(bd_seeded, bd_client, rec_dir):
    r = bd_client.post(upload_path(DANA), content=WEBM,
                       headers=dict(bd_token_headers("gale.ward@example.com"), **{"Content-Type": "audio/webm"}))
    assert r.status_code == 403
    r = bd_client.post(upload_path(DANA), content=WEBM, headers={"Content-Type": "audio/webm"})
    assert r.status_code == 401
    assert files(rec_dir) == []


@pytest.mark.parametrize("contact", ["999999", "abc", "0"])
def test_an_unknown_contact_is_404_and_nothing_is_saved(bd_seeded, bd_as_user, bd_db, rec_dir, contact):
    envelope(send(bd_as_user(AVERY), upload_path(contact)), 404, "not_found", "That contact does not exist.")
    assert files(rec_dir) == [] and count(bd_db, "bd.interactions where provider = 'record-a-call'") == 0


def test_a_contact_deleted_for_good_is_404(bd_seeded, bd_as_user, rec_dir):
    ok(bd_as_user(AVERY).delete("/api/bd/contacts/%d" % DANA))
    envelope(send(bd_as_user(AVERY), upload_path(DANA)), 404, "not_found")
    assert files(rec_dir) == []


# ── the body is read only after the permission check, and only so much ──────────────────────────
def asgi_post(path, headers, chunks):
    """POST straight into the app, counting the body chunks it takes: (status, chunks taken)."""
    import main

    todo = list(chunks)
    taken = []

    async def receive():
        if todo:
            chunk = todo.pop(0)
            taken.append(len(chunk))
            return {"type": "http.request", "body": chunk, "more_body": bool(todo)}
        return {"type": "http.disconnect"}

    sent = []

    async def send_(message):
        sent.append(message)

    raw, _, query = path.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
             "scheme": "http", "path": raw, "raw_path": raw.encode(), "query_string": query.encode(),
             "root_path": "", "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    asyncio.run(asyncio.wait_for(main.app(scope, receive, send_), 60))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status, taken


def _headers(email, kind="audio/webm", length=None):
    out = dict(bd_token_headers(email), **{"Content-Type": kind})
    if length is not None:
        out["Content-Length"] = str(length)
    return out


@pytest.mark.parametrize("email,contact,recording_id,status", [
    ("casey.moret@example.com", DANA, "r1", 403),              # a role that may not record
    ("avery.quill@example.com", 999999, "r1", 404),            # a contact nobody can see
    ("gale.ward@example.com", DANA, "r1", 403),                # a turned-off login
    ("avery.quill@example.com", DANA, "", 400),                # a bad field
])
def test_the_body_is_not_read_before_the_permission_and_contact_checks(bd_seeded, bd_client, rec_dir,
                                                                       email, contact, recording_id, status):
    got, taken = asgi_post(upload_path(contact, recording_id), _headers(email), [WEBM, WEBM])
    assert (got, taken) == (status, [])
    assert files(rec_dir) == []


def test_without_a_sign_in_the_body_is_not_read(bd_seeded, bd_client, rec_dir):
    got, taken = asgi_post(upload_path(DANA), {"Content-Type": "audio/webm"}, [WEBM])
    assert (got, taken) == (401, [])


def test_a_declared_length_over_24_mb_is_refused_before_a_byte_is_read(bd_seeded, bd_client, bd_db, rec_dir):
    got, taken = asgi_post(upload_path(DANA), _headers("avery.quill@example.com", length=24 * MB + 1), [WEBM])
    assert (got, taken) == (413, [])
    got, taken = asgi_post(upload_path(DANA, "rec-at-cap"), _headers("avery.quill@example.com", length=len(WEBM)),
                           [WEBM])
    assert got == 200 and taken == [len(WEBM)]


def test_the_tools_nginx_lets_a_full_recording_through():
    """BD is served on the tool's own host (/api/bd/), behind the tool's nginx block. nginx's own
    default body limit is 1 MB, which would refuse every call over about 6 minutes, so the block must
    allow more than the cap (the staging and prod blocks on the VPS are checked against this one)."""
    import re
    from bd import recordings
    script = (pathlib.Path(__file__).resolve().parents[2] / "deploy" / "install-vps.sh").read_text(encoding="utf-8")
    limits = re.findall(r"client_max_body_size\s+(\d+)M;", script)
    assert limits and all(int(m) * MB > recordings.MAX_BYTES for m in limits), limits


def test_the_formats_agree_in_the_table_the_page_and_the_check():
    """One list of formats, kept in three places that cannot share code: recordings.FORMATS, the
    table's check (migration 013) and the page's TYPES (bd-record.js)."""
    import re
    from bd import recordings
    root = pathlib.Path(__file__).resolve().parents[2]
    sql = (root / "backend" / "bd" / "migrations" / "013_call_recordings.sql").read_text(encoding="utf-8")
    js = (root / "frontend" / "bd" / "js" / "bd-record.js").read_text(encoding="utf-8")
    checked = re.search(r"check \(format in \(([^)]*)\)\)", sql).group(1)
    assert sorted(re.findall(r"'(\w+)'", checked)) == sorted(recordings.FORMATS)
    types = re.search(r"var TYPES = \[([^\]]*)\]", js).group(1)
    offered = {t.split(";")[0] for t in re.findall(r'"([^"]+)"', types)}
    assert offered == {f.media_type for f in recordings.FORMATS.values()}
    assert re.search(r"var MAX_BYTES = 24 \* 1024 \* 1024;", js) and recordings.MAX_BYTES == 24 * MB, \
        "the page checks the server's own cap"


def test_the_cap_is_24_mb(bd_app):
    from bd import recordings

    assert recordings.MAX_BYTES == 24 * MB


def test_a_body_with_no_length_is_counted_as_it_streams_and_cut_off_past_the_cap(bd_seeded, bd_as_user, bd_db,
                                                                                 rec_dir, monkeypatch):
    from bd import recordings

    monkeypatch.setattr(recordings, "MAX_BYTES", 1000)
    avery = bd_as_user(AVERY)

    def chunks(n):                          # a generator: sent chunked, with no Content-Length
        body = WEBM + b"x" * (n - len(WEBM))
        for k in range(0, n, 300):
            yield body[k:k + 300]

    envelope(avery.post(upload_path(DANA, "big"), content=chunks(1001), headers={"Content-Type": "audio/webm"}),
             413, "bad_request")
    assert files(rec_dir) == [], "the part written so far is removed"
    assert count(bd_db, "bd.interactions where provider = 'record-a-call'") == 0
    i = ok(avery.post(upload_path(DANA, "exact"), content=chunks(1000), headers={"Content-Type": "audio/webm"}))
    assert i["interaction"]["recording"]["size_bytes"] == 1000


def test_too_big_says_the_limit(bd_seeded, bd_as_user):
    r = bd_as_user(AVERY).post(upload_path(DANA), content=WEBM,
                               headers={"Content-Type": "audio/webm", "Content-Length": str(25 * MB)})
    envelope(r, 413, "bad_request", "That recording is too big to save. The limit is 24 MB, about 2 hours.")


@pytest.mark.parametrize("kind,body", [
    ("text/plain", WEBM),
    ("audio/wav", b"RIFF" + MARK),
    ("application/octet-stream", WEBM),
    (None, WEBM),
    ("audio/webm", b"hello, not audio at all"),          # says WebM, is not
    ("audio/mp4", WEBM),                                  # says MP4, is WebM
    ("audio/ogg", b"Og"),                                 # too short to be anything
])
def test_an_unknown_format_is_refused_and_nothing_is_saved(bd_seeded, bd_as_user, bd_db, rec_dir, kind, body):
    envelope(send(bd_as_user(AVERY), upload_path(DANA), body=body, kind=kind), 415, "bad_request",
             "That recording's format can't be saved. Record it in Chrome, Edge, Firefox or Safari.")
    assert files(rec_dir) == [] and count(bd_db, "bd.interactions where provider = 'record-a-call'") == 0


def test_an_empty_recording_is_refused(bd_seeded, bd_as_user, rec_dir):
    envelope(send(bd_as_user(AVERY), upload_path(DANA), body=b""), 400, "bad_request", "The recording is empty.")
    assert files(rec_dir) == []


@pytest.mark.parametrize("query,field", [
    ("duration_s=192&started_at=%s", "recording_id"),
    ("recording_id=&duration_s=192&started_at=%s", "recording_id"),
    ("recording_id=a/b&duration_s=192&started_at=%s", "recording_id"),
    ("recording_id=" + "a" * 65 + "&duration_s=192&started_at=%s", "recording_id"),
    ("recording_id=r1&started_at=%s", "duration_s"),
    ("recording_id=r1&duration_s=-1&started_at=%s", "duration_s"),
    ("recording_id=r1&duration_s=1.5&started_at=%s", "duration_s"),
    ("recording_id=r1&duration_s=86401&started_at=%s", "duration_s"),
    ("recording_id=r1&duration_s=192", "started_at"),
    ("recording_id=r1&duration_s=192&started_at=yesterday", "started_at"),
    ("recording_id=r1&duration_s=192&started_at=1980-01-01T10:00:00-06:00", "started_at"),
])
def test_bad_fields_are_400_and_nothing_is_saved(bd_seeded, bd_as_user, bd_db, rec_dir, query, field):
    q = query % at(-200).replace("+", "%2B") if "%s" in query else query
    got = envelope(send(bd_as_user(AVERY), "/api/bd/contacts/%d/recordings?%s" % (DANA, q)), 400, "bad_request")
    assert set(got["fields"]) == {field}
    assert files(rec_dir) == [] and count(bd_db, "bd.interactions where provider = 'record-a-call'") == 0


def test_a_computer_clock_ahead_never_loses_the_call(bd_seeded, bd_as_user, monkeypatch):
    """The audio is the point: a computer whose clock runs ahead still saves its call. A start up to 5
    minutes ahead is kept as sent; one further ahead is taken as the CRM's now less the call's length."""
    monkeypatch.setenv("BD_NOW", "2026-11-04T10:00:00-06:00")
    avery = bd_as_user(AVERY)
    i = ok(send(avery, upload_path(DANA, "rec-ahead", 192, "2026-11-04T11:00:00-06:00")))["interaction"]
    assert i["occurred_at"] == "2026-11-04T09:56:48-06:00"                 # 10:00:00 less 3 min 12 s
    i = ok(send(avery, upload_path(DANA, "rec-close", 192, "2026-11-04T10:04:00-06:00")))["interaction"]
    assert i["occurred_at"] == "2026-11-04T10:04:00-06:00"


# ── sent twice ───────────────────────────────────────────────────────────────────────────────────
def test_the_same_recording_sent_again_files_it_once(bd_seeded, bd_as_user, bd_db, rec_dir):
    """Try again after an answer that never arrived: the call is filed once, and the copy is not kept."""
    avery = bd_as_user(AVERY)
    first = ok(send(avery, upload_path(DANA, "rec-again")))
    again = ok(send(avery, upload_path(DANA, "rec-again")))
    assert again["duplicate"] is True and again["interaction"]["id"] == first["interaction"]["id"]
    assert files(rec_dir) == ["%d.webm" % first["interaction"]["id"]]
    assert count(bd_db, "bd.interactions where provider = 'record-a-call'") == 1
    # Another person's recording with the same id is their own call.
    other = ok(send(bd_as_user(BLAIR), upload_path(DANA, "rec-again")))
    assert other["duplicate"] is False and other["interaction"]["external_id"] == "2:rec-again"


def test_the_same_recording_id_on_another_contact_is_409(bd_seeded, bd_as_user, rec_dir):
    avery = bd_as_user(AVERY)
    ok(send(avery, upload_path(DANA, "rec-one")))
    envelope(send(avery, upload_path(MARISA, "rec-one")), 409, "conflict",
             "That recording was already saved on another contact.")
    assert len(files(rec_dir)) == 1


# ── Play ─────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def filed(bd_seeded, bd_as_user):
    return ok(send(bd_as_user(AVERY), upload_path(DANA, "rec-play")))["interaction"]["id"]


@pytest.mark.parametrize("who", [AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE])
def test_anyone_who_sees_the_history_plays_it(filed, bd_as_user, who):
    r = bd_as_user(who).get(play_path(filed))
    assert r.status_code == 200, r.text
    assert r.content == WEBM
    assert r.headers["content-type"] == "audio/webm"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["accept-ranges"] == "bytes"


def test_play_streams_a_range_for_seeking(filed, bd_as_user):
    r = bd_as_user(DEVON).get(play_path(filed), headers={"Range": "bytes=4-22"})
    assert r.status_code == 206, r.text
    assert r.content == WEBM[4:23] == MARK
    assert r.headers["content-range"] == "bytes 4-22/%d" % len(WEBM)


def test_play_needs_a_sign_in_and_a_bd_login_that_is_on(filed, bd_client):
    assert bd_client.get(play_path(filed)).status_code == 401
    assert bd_client.get(play_path(filed), headers=bd_token_headers("gale.ward@example.com")).status_code == 403


def test_play_is_404_without_a_recording(filed, bd_as_user, bd_db, rec_dir):
    plain = bd_db.execute("select id from bd.interactions where provider <> 'record-a-call' order by id limit 1").fetchone()
    envelope(bd_as_user(AVERY).get(play_path(plain["id"])), 404, "not_found", "That call has no recording.")
    envelope(bd_as_user(AVERY).get(play_path(999999)), 404, "not_found", "That call has no recording.")
    envelope(bd_as_user(AVERY).get(play_path("abc")), 404, "not_found")
    # The server copy deleted (#887's cleanup marks it), or the file gone from the volume.
    bd_db.execute("update bd.call_recordings set audio_deleted_at = now() where interaction_id = %s", (filed,))
    envelope(bd_as_user(AVERY).get(play_path(filed)), 404, "not_found",
             "This recording is no longer on the server.")
    bd_db.execute("update bd.call_recordings set audio_deleted_at = null where interaction_id = %s", (filed,))
    (rec_dir / ("%d.webm" % filed)).unlink()
    envelope(bd_as_user(AVERY).get(play_path(filed)), 404, "not_found",
             "This recording is no longer on the server.")


def test_a_recording_goes_when_its_call_is_deleted(filed, bd_as_user, bd_db, rec_dir):
    ok(bd_as_user(EMERY).delete("/api/bd/interactions/%d" % filed))
    assert files(rec_dir) == []
    assert count(bd_db, "bd.call_recordings") == 0


def test_a_recording_goes_when_its_contact_is_deleted_for_good(filed, bd_as_user, bd_db, rec_dir):
    ok(bd_as_user(AVERY).delete("/api/bd/contacts/%d" % DANA))
    assert files(rec_dir) == []
    assert count(bd_db, "bd.call_recordings") == 0


# ── nothing about the call in the logs ───────────────────────────────────────────────────────────
def test_no_audio_or_contact_words_reach_a_log(bd_seeded, bd_as_user, caplog):
    caplog.set_level(logging.DEBUG)
    iid = ok(send(bd_as_user(AVERY), upload_path(DANA, "rec-log")))["interaction"]["id"]
    assert bd_as_user(CASEY).get(play_path(iid)).status_code == 200
    send(bd_as_user(AVERY), upload_path(DANA, "rec-bad"), body=b"not audio " + MARK)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert MARK.decode() not in text and "not audio" not in text
    assert "Dana" not in text and "Whitlow" not in text and "Prairie" not in text
    lines = [r.getMessage() for r in caplog.records if r.name == "bd.recordings"]
    assert lines == ["recorded call %d filed by user %d: webm, %d bytes, 192 s" % (iid, AVERY, len(WEBM))]

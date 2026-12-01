"""The on-disk queue of finished calls: kept across restarts, sent with backoff, each sent until the CRM
has it, a call the CRM can never take set aside."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from treadwell_recorder import api
from treadwell_recorder.outbox import Outbox, PendingCalls


class Wall:
    def __init__(self):
        self.now = dt.datetime(2026, 11, 4, 16, 0, tzinfo=dt.timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, s):
        self.now += dt.timedelta(seconds=s)


def body(call_id="a1", intent_id=41):
    return {"recorder_call_id": call_id, "intent_id": intent_id, "started_at": "2026-11-04T16:00:00+00:00",
            "ended_at": "2026-11-04T16:01:00+00:00", "segments": [], "speech_seconds": {"me": 0.0, "them": 0.0}}


class Sender:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.sent = []

    def __call__(self, b):
        self.sent.append(b["recorder_call_id"])
        out = self.outcomes.pop(0) if self.outcomes else {"ok": True, "result": "interaction_created"}
        if isinstance(out, Exception):
            raise out
        return out


@pytest.fixture
def wall():
    return Wall()


def test_a_call_is_kept_on_disk_and_seen_after_a_restart(tmp_path, wall):
    Outbox(tmp_path, wall=wall).add(body("a1"))
    box = Outbox(tmp_path, wall=wall)
    assert box.count() == 1
    assert box.intent_ids() == {41}
    assert json.loads((tmp_path / "a1.json").read_text(encoding="utf-8"))["body"] == body("a1")
    assert not list(tmp_path.glob("*.tmp"))


def test_a_sent_call_leaves_the_queue(tmp_path, wall):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("a1"))
    results = box.drain(Sender())
    assert [(r.call_id, r.state) for r in results] == [("a1", "sent")]
    assert box.count() == 0


def test_offline_it_waits_longer_each_time_and_sends_once_back(tmp_path, wall):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("a1"))
    send = Sender(api.Offline("down"), api.Offline("down"))
    assert box.drain(send)[0].state == "waiting"
    wall.advance(4)
    assert box.drain(send) == []
    wall.advance(1)
    assert box.drain(send)[0].state == "waiting"           # second failure: now 10 s
    wall.advance(9)
    assert box.drain(send) == []
    wall.advance(1)
    assert box.drain(send)[0].state == "sent"
    assert send.sent == ["a1", "a1", "a1"]
    wall.advance(3600)
    assert box.drain(send) == []


def test_the_wait_tops_out_at_ten_minutes(tmp_path, wall):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("a1"))
    send = Sender(*[api.Offline("down")] * 20)
    for _ in range(15):
        box.drain(send)
        wall.advance(600)
    assert len(send.sent) == 15


def test_offline_stops_the_round_so_the_rest_wait_too(tmp_path, wall):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("a1"))
    wall.advance(1)
    box.add(body("a2"))
    send = Sender(api.Offline("down"))
    box.drain(send)
    assert send.sent == ["a1"]


@pytest.mark.parametrize("status", [400, 413])
def test_a_call_the_crm_can_never_take_is_set_aside_not_retried(tmp_path, wall, status):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("a1"))
    r = box.drain(Sender(api.ApiError(status, "That time is in the future. Check the computer's clock.")))
    assert r[0].state == "rejected"
    assert "future" in r[0].message
    assert box.count() == 0
    assert (tmp_path / "rejected" / "a1.json").exists()


@pytest.mark.parametrize("status", [401, 403, 404, 500, 503])
def test_a_refused_key_or_a_server_hiccup_keeps_the_call(tmp_path, wall, status):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("a1"))
    assert box.drain(Sender(api.ApiError(status, "nope")))[0].state == "waiting"
    assert box.count() == 1


def test_the_oldest_call_goes_first(tmp_path, wall):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("zz"))
    wall.advance(1)
    box.add(body("aa"))
    send = Sender()
    box.drain(send)
    assert send.sent == ["zz", "aa"]


def test_a_damaged_file_is_set_aside(tmp_path, wall):
    (tmp_path).mkdir(exist_ok=True)
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    box = Outbox(tmp_path, wall=wall)
    assert box.count() == 0
    assert (tmp_path / "rejected" / "bad.json").exists()


def test_adding_the_same_call_twice_keeps_one(tmp_path, wall):
    box = Outbox(tmp_path, wall=wall)
    box.add(body("a1"))
    box.add(body("a1"))
    assert box.count() == 1


def test_pending_calls_round_trip_and_go(tmp_path):
    shelf = PendingCalls(tmp_path)
    rec = {"call_id": "c1", "intent": None, "ended_at": None, "parts": []}
    shelf.save(rec)
    assert PendingCalls(tmp_path).load_all() == [rec]
    shelf.remove("c1")
    assert shelf.load_all() == []

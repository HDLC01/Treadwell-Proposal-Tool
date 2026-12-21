"""A fake Basisboard API, answered at the HTTP layer (#973), so the real basisboard_client runs:
its paging, its caches, its breaker and its request counter. Every request it answers is counted,
which is how the bell's tests prove how many Basisboard requests a day of the server makes.

The caches are put on the test's clock (`now`), so a fake day expires them the way a real day
would: a test that left them on the real clock would find them warm all day and count too few.

Sizes are the production ones: 300 opportunities on the board (6 pages of ids, 6 of details) and
200 inbox messages (4 pages), with 20 users (2 pages). PUBLIC REPO: every name below is made up.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List

import cachetools

import basisboard_client as bb


class _Resp:
    def __init__(self, payload: Dict[str, Any], code: int = 200):
        self.status_code = code
        self._payload = payload
        self.headers: Dict[str, str] = {}
        self.request = None

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %d" % self.status_code)


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class FakeBasisboard:
    def __init__(self, opportunities: int = 300, messages: int = 200, users: int = 20):
        self.requests: List[Any] = []              # every request: (path, offset), in order
        self.down = False
        self.stages = [{"id": "s1", "name": "Bidding", "order": 1},
                       {"id": "s2", "name": "Submitted", "order": 2},
                       {"id": "s3", "name": "Won", "order": 3}]
        self.users = [{"id": "u%d" % i, "firstName": "User", "lastName": str(i)}
                      for i in range(users)]
        self.opps: Dict[str, Dict[str, Any]] = {}
        self.invites: Dict[str, Dict[str, Any]] = {}
        for i in range(opportunities):
            self.opportunity("o%d" % i, "Old bid %d" % i)
        self.messages: List[Dict[str, Any]] = []
        for i in range(messages):
            self.lead("m%d" % i, "Old lead %d" % i)

    # ── the account, as a test changes it ──
    def opportunity(self, oid: str, name: str, stage: str = "s1", deadline: Any = None,
                    **flags: Any) -> Dict[str, Any]:
        invite_ids = []
        if deadline is not None:
            iid = "inv-" + oid
            self.invites[iid] = {"companyId": "c1", "bidDeadlineAt": _iso(deadline)}
            invite_ids.append(iid)
        row = {"id": oid, "name": name, "stageId": stage, "estimatorIds": [],
               "bidInviteIds": invite_ids}
        row.update(flags)
        self.opps[oid] = row
        return row

    def move(self, oid: str, stage: str) -> None:
        self.opps[oid]["stageId"] = stage

    def award(self, oid: str, when: datetime) -> None:
        self.opps[oid]["awardedAt"] = _iso(when)

    def lead(self, mid: str, name: str, company: str = "Acme Builders") -> Dict[str, Any]:
        msg = {"id": mid, "subject": "Invitation to bid: " + name, "isSpam": False,
               "communicationType": "bid_invite", "createdAt": "2026-12-01T15:00:00.000Z",
               "project": {"name": name}, "company": {"name": company}}
        self.messages.insert(0, msg)
        return msg

    # ── the API ──
    def get(self, url: str, params: Any = None):
        path = url.split("/v1", 1)[-1] if "/v1" in url else url
        p = dict(params or {})
        off, lim = int(p.get("offset") or 0), int(p.get("limit") or 50)
        self.requests.append((path, off))
        if self.down:
            return _Resp({}, 503)
        if path == "/stages":
            return _Resp({"stages": self.stages})
        if path == "/users":
            return _Resp({"users": self.users[off:off + 13]})
        if path == "/projects/ids":
            ids = list(reversed(list(self.opps)))       # the newest bids first, as sorted there
            return _Resp({"projectIds": ids[off:off + lim], "paging": {"total": len(ids)}})
        if path == "/projects":
            want = p.get("filter[projectIds][]") or []
            rows = [self.opps[i] for i in want if i in self.opps]
            inv = {k: v for r in rows for k in r.get("bidInviteIds") or []
                   for v in [self.invites.get(k)] if v}
            return _Resp({"projects": rows, "bidInvitesMap": inv, "companiesMap": {}})
        if path == "/messages":
            return _Resp({"messages": self.messages[off:off + lim],
                          "paging": {"total": len(self.messages)}})
        if path == "/messages/stats":
            return _Resp({"received": len(self.messages)})
        raise AssertionError("the fake Basisboard does not answer " + path)

    def close(self):
        pass

    # ── counting ──
    def count(self) -> int:
        return len(self.requests)

    def builds(self, what: str) -> int:
        """How many full reads: a board read asks for the first page of ids once, an inbox read
        the first page of messages once."""
        first = {"pipeline": "/projects/ids", "inbox": "/messages"}[what]
        return sum(1 for path, off in self.requests if path == first and off == 0)


def install(monkeypatch, clock: Callable[[], datetime], fake: FakeBasisboard) -> FakeBasisboard:
    """Answer basisboard_client's HTTP with `fake`, with its caches on the test's clock."""
    timer = lambda: clock().timestamp()                      # noqa: E731
    monkeypatch.setenv("BASISBOARD_API_KEY", "test-key")
    monkeypatch.setattr(bb, "is_configured", lambda: True)
    monkeypatch.setattr(bb, "_meta_cache", cachetools.TTLCache(maxsize=8, ttl=300, timer=timer))
    monkeypatch.setattr(bb, "_pipeline_cache", cachetools.TTLCache(maxsize=1, ttl=60, timer=timer))
    monkeypatch.setattr(bb, "_inbox_cache", cachetools.TTLCache(maxsize=4, ttl=60, timer=timer))
    monkeypatch.setattr(bb, "_last_good", {})
    monkeypatch.setattr(bb._PACER, "wait", lambda: None)
    monkeypatch.setattr(bb.time, "sleep", lambda s: None)
    bb._BREAKER.ok()

    @contextmanager
    def session():
        yield fake
    monkeypatch.setattr(bb, "_session", session)
    return fake

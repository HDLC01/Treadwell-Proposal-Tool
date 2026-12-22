"""Add to BD on a sent project's drawer (frontend/js/bd-drawer-add.js, #1031, spec #1022): the head action
and its pop-up, run under node with a small fake document and fetch standing in for the browser, the way
test_gmail_connect_js.py runs the Gmail button.

What a person must see:

  * the head action only for a person whose BD login has `review_potential` (from the shared /api/bd/me
    answer auth.js fetches): never for a BD manager (decided 13), a tool user with no BD login (403), or
    while BD is off; portal.js decides sent / not Test (tests/test_drawer_renders.py runs that);
  * the pop-up lists everyone the proposal went to, in the order the server gives (the portal's), each with
    their BD state in words: In BD (a link to their BD page), Added by <name> (a link), Not a BD contact
    (Move back), Not a person (no button), or ready to add with editable name and company, Add to BD and
    Not a BD contact;
  * every press calls the page's own BD routes with the email in the BODY and the project id beside it,
    never an email in an address; Add sends a changed name or company first (the edit route), then adds;
  * an admin's and an assistant's pop-up picks the owner, starting on the first active salesperson by id
    for both (#1090); a salesperson's never does;
  * Escape closes the pop-up and nothing else; no inline style or handler (CSP).

Made-up people only (example.com); this repo is public. Skipped when node isn't installed.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
SCRIPT = FRONTEND / "js" / "bd-drawer-add.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

PID = "00000000-0000-4000-8000-000000000910"
LIST = "/api/bd/review/candidates"

ME = {
    "salesperson": {"id": 1, "name": "Avery Quill", "role": "salesperson"},
    "assistant": {"id": 3, "name": "Casey Moret", "role": "assistant"},
    "manager": {"id": 4, "name": "Devon Hale", "role": "manager"},
    "admin": {"id": 5, "name": "Emery Stoll", "role": "admin"},
}
USERS = [{"id": 1, "name": "Avery Quill", "role": "salesperson"}, {"id": 2, "name": "Blair Fenn", "role": "salesperson"},
         {"id": 3, "name": "Casey Moret", "role": "assistant"}, {"id": 5, "name": "Emery Stoll", "role": "admin"}]


def person(email, state, **kw):
    out = {"email": email, "name": None, "company": None, "company_source": "none", "company_note": None,
           "phone": None, "state": state, "added_by": None, "set_aside_by": None, "decided_at": None,
           "contact": None, "proposals": []}
    out.update(kw)
    return out


# The server's answer, in the portal's order (the primary first).
ITEMS = [
    person("mia.thornton@switchgrass.example.com", "to_review", name="Mia Thornton", company="Switchgrass Holdings",
           company_source="intake"),
    person("dana.whitlow@prairieridge.example.com", "in_bd", contact={"id": 21, "name": "Dana Whitlow"}),
    person("bids@buildingconnected.com", "not_a_person"),
    person("jo.park@bluestem.example.com", "added", name="Jo Park", added_by={"id": 2, "name": "Blair Fenn"},
           decided_at="2026-11-03T10:00:00-06:00", contact={"id": 37, "name": "Jo Park"}),
    person("eli.marchetti@brightwater.example.com", "not_a_bd_contact", name="Eli Marchetti",
           set_aside_by={"id": 3, "name": "Casey Moret"}, decided_at="2026-11-02T10:00:00-06:00"),
    person("ann.roe@kawriver.example.com", "to_review", company="Kaw River", company_source="email",
           company_note="Kaw River is already in BD"),
]

HARNESS = r"""
const M = require(%s);
function world(opts) {
  const calls = [];
  const body = { kids: [], appendChild(n) { this.kids.push(n); n.parentNode = this; return n; },
                 removeChild(n) { this.kids = this.kids.filter((k) => k !== n); n.parentNode = null; return n; } };
  const focused = [];
  const nodes = {};                // an element asked for by id: the same one each time, so a repaint shows
  const opener = { focus() { focused.push("opener"); } };
  const head = { innerHTML: "",
                 querySelector: (sel) => (sel === ".bda-open" && /bda-open/.test(head.innerHTML) ? opener : null) };
  const listeners = {};
  const responses = opts.responses || {};
  const env = {
    document: {
      body,
      createElement: (tag) => ({ tag, innerHTML: "", className: "", id: "" }),
      getElementById: (id) => (id === "bda-head" ? (opts.head !== false ? head : null)
        : (nodes[id] = nodes[id] || { id, innerHTML: "", focus() { focused.push(id); } })),
      addEventListener: (n, f) => { listeners[n] = f; },
    },
    fetch: async (url, o) => {
      calls.push({ url, method: (o && o.method) || "GET", body: o && o.body ? JSON.parse(o.body) : null,
                   headers: (o && o.headers) || {} });
      const key = ((o && o.method) || "GET") + " " + url;
      let r = responses[key];
      if (Array.isArray(r)) r = r.length > 1 ? r.shift() : r[0];
      if (r === "throw") throw new Error("offline");
      const got = r || { status: 200, body: { ok: true } };
      return { ok: got.status >= 200 && got.status < 300, status: got.status, json: async () => got.body };
    },
    base: () => "",
    authHeaders: () => ({ Authorization: "Bearer made-up" }),
    bdMe: async () => opts.me,
  };
  return { env, body, head, calls, listeners, focused, nodes };
}
const tick = () => new Promise((r) => setImmediate(r));
async function settle() { for (let i = 0; i < 12; i++) await tick(); }
const pop = (w) => w.body.kids.map((k) => k.innerHTML).join("");
/** A press on an element the pop-up drew: its data-bda-* attributes as the browser's dataset. */
function el(attrs) {
  const dataset = {};
  for (const [k, v] of Object.entries(attrs)) dataset[k] = v;
  const node = { dataset, value: attrs.value };
  node.closest = (sel) => (sel === "[data-bda-act]" && dataset.bdaAct ? node : null);
  return node;
}
const out = (v) => console.log(JSON.stringify(v));
"""


def run(script: str):
    proc = subprocess.run(["node", "-e", (HARNESS % json.dumps(str(SCRIPT))) + script],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def me(role, review=None):
    if role is None:
        return {"status": 403, "body": {"ok": False, "error": "forbidden", "message": "You don't have a BD role."}}
    can = {"review_potential": role != "manager" if review is None else review}
    return {"status": 200, "body": {"ok": True, "user": ME[role], "can": can}}


def listed(items=ITEMS, freshness="live"):
    return {"status": 200, "body": {"ok": True, "items": items, "total": len(items), "freshness": freshness,
                                    "since": None, "project_id": PID}}


GET_LIST = "GET " + LIST + "?project_id=" + PID
USERS_URL = "/api/bd/users?limit=500"         # every active login on one page (the route's largest page)
GET_USERS = "GET " + USERS_URL


def opened(role="salesperson", items=ITEMS, freshness="live", responses=None, then=""):
    """Boot with /api/bd/me answering as `role`, open the pop-up on PID, run `then`, and answer what the
    pop-up shows and every call it made."""
    r = {GET_LIST: listed(items, freshness), GET_USERS: {"status": 200, "body": {"ok": True, "items": USERS}}}
    r.update(responses or {})
    return run("""
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml(%s, "Old Mill Retrofit");
  await settle();
  await g.open(%s, "Old Mill Retrofit");
  await settle();
  const first = pop(w);
  %s
  await settle();
  out({ first, html: pop(w), calls: w.calls, open: w.body.kids.length, head: w.head.innerHTML,
        focused: w.focused, during: typeof during === "undefined" ? null : during, nodes: w.nodes });
})();
""" % (json.dumps({"me": me(role), "responses": r}), json.dumps(PID), json.dumps(PID), then))


def rows(html):
    """Each row of the pop-up's list, in order, as its text (tags out)."""
    import re

    out = []
    for m in re.finditer(r'<li class="bda-row[^"]*"[^>]*>([\s\S]*?)</li>', html):
        text = re.sub(r"<[^>]*>", " ", m.group(1))
        out.append(" ".join(text.replace("&amp;", "&").replace("&#39;", "'").split()))
    return out


def row_html(html, i):
    import re

    return re.findall(r'<li class="bda-row[^"]*"[^>]*>[\s\S]*?</li>', html)[i]


# ── people at an Archived account (#1029) ─────────────────────────────────────────────────────────
COTTON = {"id": 12, "name": "Cottonwood & Sons Paving", "owner": {"id": 1, "name": "Avery Quill"}}
ASLEEP = [
    person("marisa@cottonwoodpaving.example.com", "to_review", name="Marisa Cole", company="Cottonwood & Sons Paving",
           company_source="bd", company_note="Cottonwood & Sons Paving is archived in BD", archived_account=COTTON,
           archived_contact={"id": 23, "name": "Marisa Cole"}),
    person("ivy.ruiz@cottonwoodpaving.example.com", "to_review", name="Ivy Ruiz", company="Cottonwood & Sons Paving",
           company_source="bd", company_note="Cottonwood & Sons Paving is archived in BD", archived_account=COTTON),
]
RESTORE_LINK = 'href="/bd/contacts.html?tab=archived&amp;company=12"'


def opened_as(role, can, items=ASLEEP):
    """opened(), with /api/bd/me's `can` as given (archive_company and admin decide the Restore link)."""
    who = me(role)
    who["body"]["can"] = dict(who["body"]["can"], **can)
    r = {GET_LIST: listed(items), GET_USERS: {"status": 200, "body": {"ok": True, "items": USERS}}}
    return run("""
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml(%s, "Yard Resurface");
  await settle();
  await g.open(%s, "Yard Resurface");
  await settle();
  out({ html: pop(w) });
})();
""" % (json.dumps({"me": who, "responses": r}), json.dumps(PID), json.dumps(PID)))


def test_the_accounts_owner_sees_the_note_and_restore_first_in_place_of_add():
    html = opened_as("salesperson", {"archive_company": True, "admin": False})["html"]
    contact, new = row_html(html, 0), row_html(html, 1)
    for r in (contact, new):
        assert "Cottonwood &amp; Sons Paving is archived in BD" in r
        assert RESTORE_LINK in r and "Restore Cottonwood &amp; Sons Paving first" in r
        assert 'data-bda-act="add"' not in r
        # spec decision 1 replaces Add to BD only: the boxes and Not a BD contact stay
        assert 'data-bda-act="set-aside"' in r and 'data-bda-field="company"' in r


def test_a_bd_contact_at_an_archived_account_reads_archived_in_bd_not_not_in_bd_yet():
    got = rows(opened_as("salesperson", {"archive_company": True, "admin": False})["html"])
    assert "Archived in BD" in got[0] and "Not in BD yet" not in got[0]
    assert "Not in BD yet" in got[1], "a new person there is not in BD"


ARCHIVED_PRESS = """
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml(%s, "Yard Resurface");
  await settle();
  await g.open(%s, "Yard Resurface");
  await settle();
  %s
  await settle();
  out({ html: pop(w), calls: w.calls, nodes: w.nodes });
})();
"""


def archived_press(then, responses=None):
    r = {GET_LIST: listed(ASLEEP), GET_USERS: {"status": 200, "body": {"ok": True, "items": USERS}}}
    r.update(responses or {})
    who = me("salesperson")
    who["body"]["can"] = dict(who["body"]["can"], archive_company=True, admin=False)
    return run(ARCHIVED_PRESS % (json.dumps({"me": who, "responses": r}), json.dumps(PID), json.dumps(PID), then))


def test_add_on_a_person_at_an_archived_account_posts_nothing():
    got = archived_press("""
await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });
await settle();
await g.onClick({ target: el({ bdaAct: "add", bdaI: "1" }) });""")
    assert posts(got) == []


def test_a_new_person_given_a_company_that_is_not_archived_gets_add_back_in_place():
    # the drawer has no Save: typing another company redraws the row's buttons, the boxes untouched
    got = archived_press("""
g.onInput({ target: el({ bdaI: "1", bdaField: "company", value: "Ruiz Coatings" }) });
await g.onClick({ target: el({ bdaAct: "add", bdaI: "1" }) });""",
                         responses={EDIT: {"status": 200, "body": {"ok": True, "item": ASLEEP[1], "in_bd": False}},
                                    ADD: {"status": 201, "body": {"ok": True, "item": ASLEEP[1]}}})
    acts = got["nodes"]["bda-acts-1"]["innerHTML"]
    assert 'data-bda-act="add"' in acts and "bda-restore" not in acts
    assert 'data-bda-act="set-aside"' in acts
    assert posts(got) == [
        (EDIT, {"email": "ivy.ruiz@cottonwoodpaving.example.com", "project_id": PID, "company": "Ruiz Coatings"}),
        (ADD, {"email": "ivy.ruiz@cottonwoodpaving.example.com", "project_id": PID}),
    ], "the typed company is saved first; the server still refuses one that is archived"


def test_typing_the_archived_company_back_takes_add_away_again():
    got = archived_press("""
g.onInput({ target: el({ bdaI: "1", bdaField: "company", value: "Ruiz Coatings" }) });
g.onInput({ target: el({ bdaI: "1", bdaField: "company", value: " cottonwood & sons paving " }) });
await g.onClick({ target: el({ bdaAct: "add", bdaI: "1" }) });""")
    acts = got["nodes"]["bda-acts-1"]["innerHTML"]
    assert 'data-bda-act="add"' not in acts and RESTORE_LINK in acts
    assert posts(got) == []


def test_a_bd_contact_at_an_archived_account_never_gets_add_whatever_company_is_typed():
    got = archived_press("""
g.onInput({ target: el({ bdaI: "0", bdaField: "company", value: "Fresh Start Paving" }) });
await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });""")
    assert 'data-bda-act="add"' not in got["nodes"].get("bda-acts-0", {}).get("innerHTML", "")
    assert posts(got) == [], "they are a BD contact already: never made a second one"


def test_an_admin_sees_the_link_and_anyone_else_the_note_alone():
    admin = opened_as("admin", {"archive_company": True, "admin": True})["html"]
    assert admin.count(RESTORE_LINK) == 2
    for role, can in (("assistant", {"archive_company": False, "admin": False}),
                      ("salesperson", {"archive_company": True, "admin": False})):
        items = ASLEEP if role == "assistant" else [dict(p, archived_account=dict(COTTON, owner={"id": 2, "name": "Blair Fenn"}))
                                                     for p in ASLEEP]
        html = opened_as(role, can, items)["html"]
        assert "bda-restore" not in html and 'data-bda-act="add"' not in html, role
        assert html.count("is archived in BD") == 2, role


# ── the head action ───────────────────────────────────────────────────────────────────────────────
HEAD = """
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  const before = g.headHtml("p-1", "Old Mill Retrofit");
  await settle();
  out({ before, after: g.headHtml("p-1", "Old Mill Retrofit"), painted: w.head.innerHTML });
})();
"""


@pytest.mark.parametrize("role", ["salesperson", "assistant", "admin"])
def test_the_head_action_shows_for_a_bd_login_with_review_potential(role):
    got = run(HEAD % json.dumps({"me": me(role)}))
    assert 'data-bda-act="open"' in got["after"] and "Add to BD" in got["after"]
    assert 'id="bda-head"' in got["after"] and 'data-bda-pid="p-1"' in got["after"]
    assert 'data-bda-act="open"' in got["painted"], "painted in place once /api/bd/me answers"
    assert 'aria-haspopup="dialog"' in got["after"]


@pytest.mark.parametrize("who", [me("manager"), me(None),
                                 {"status": 503, "body": {"ok": False, "message": "The BD CRM is not turned on."}},
                                 {"status": 0, "body": None}],
                         ids=["manager", "no-bd-login", "bd-off", "unreachable"])
def test_the_head_action_is_absent_without_review_potential(who):
    got = run(HEAD % json.dumps({"me": who}))
    for html in (got["before"], got["after"], got["painted"]):
        assert "data-bda-act" not in html and "Add to BD" not in html
    assert got["after"] == ('<span class="bda-head" id="bda-head" data-bda-pid="p-1"'
                            ' data-bda-project="Old Mill Retrofit"></span>')


def test_the_head_action_waits_for_the_bd_answer_and_asks_once():
    got = run("""
(async () => {
  let asked = 0;
  const w = world({});
  w.env.bdMe = async () => { asked++; return %s; };
  const g = M.create(w.env);
  const before = g.headHtml("p-1", "X");
  g.headHtml("p-2", "Y");
  await settle();
  g.headHtml("p-3", "Z");
  out({ before, asked });
})();
""" % json.dumps(me("salesperson")))
    assert "data-bda-act" not in got["before"], "nothing until /api/bd/me answers"
    assert got["asked"] == 1


# ── the pop-up's list ─────────────────────────────────────────────────────────────────────────────
def test_the_pop_up_lists_the_recipients_in_the_portals_order_each_with_its_state():
    got = opened()
    assert [c["url"] for c in got["calls"]] == [LIST + "?project_id=" + PID], "one read, an id in the address"
    r = rows(got["html"])
    assert len(r) == 6
    assert r[0].startswith("Mia Thornton mia.thornton@switchgrass.example.com") and "Add to BD" in r[0] \
        and "Not a BD contact" in r[0]
    assert "dana.whitlow@prairieridge.example.com" in r[1] and "In BD" in r[1] and "Dana Whitlow" in r[1]
    assert "bids@buildingconnected.com" in r[2] and "Not a person" in r[2]
    assert "Jo Park" in r[3] and "Added by Blair Fenn" in r[3]
    assert "Eli Marchetti" in r[4] and "Not a BD contact" in r[4] and "Set aside by Casey Moret" in r[4] \
        and "Move back" in r[4]
    assert "ann.roe@kawriver.example.com" in r[5] and "Kaw River is already in BD" in r[5]


def test_each_state_has_the_right_controls():
    html = opened()["html"]
    ready = row_html(html, 0)
    assert 'data-bda-act="add"' in ready and 'data-bda-act="set-aside"' in ready
    assert 'data-bda-field="name"' in ready and 'value="Mia Thornton"' in ready
    assert 'data-bda-field="company"' in ready and 'value="Switchgrass Holdings"' in ready
    in_bd = row_html(html, 1)
    assert 'href="/bd/contact.html?id=21"' in in_bd and "<button" not in in_bd and "<input" not in in_bd
    assert "<button" not in row_html(html, 2) and "<a " not in row_html(html, 2), "Not a person: no button"
    added = row_html(html, 3)
    assert 'href="/bd/contact.html?id=37"' in added and "<button" not in added
    aside = row_html(html, 4)
    assert 'data-bda-act="move-back"' in aside and 'data-bda-act="add"' not in aside and "<input" not in aside


def test_the_pop_up_is_a_labelled_dialog_with_no_inline_style_or_handler():
    html = opened()["html"]
    assert 'role="dialog"' in html and 'aria-modal="true"' in html and 'aria-labelledby="bda-title"' in html
    assert "Old Mill Retrofit" in html
    assert " style=" not in html
    import re

    assert not re.search(r"\son[a-z]+=", html), "no inline handler (CSP)"


def test_every_value_is_escaped():
    evil = [person("x@a.example.com", "to_review", name='<img src=x onerror="1">', company="A&B <b>")]
    html = opened(items=evil)["html"]
    assert "<img" not in html and "&lt;img" in html and "A&amp;B &lt;b&gt;" in html


@pytest.mark.parametrize("freshness,words", [
    ("stale", "may be out of date"), ("offline", "can't be reached right now")])
def test_the_proposal_sides_freshness_is_said(freshness, words):
    got = opened(items=[] if freshness == "offline" else ITEMS, freshness=freshness)
    assert words in got["html"].replace("&#39;", "'")


def test_nobody_to_list_says_so():
    assert "Nobody to list" in opened(items=[])["html"]


def test_a_manager_and_no_bd_login_never_get_the_pop_up():
    for role in ("manager", None):
        got = run("""
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml("p-1", "X");
  await settle();
  await g.open("p-1", "X");
  out({ open: w.body.kids.length, calls: w.calls });
})();
""" % json.dumps({"me": me(role)}))
        assert got == {"open": 0, "calls": []}, role


# ── the presses: the page's own routes ────────────────────────────────────────────────────────────
ADD = "POST " + LIST + "/add"
EDIT = "POST " + LIST + "/edit"
SET_ASIDE = "POST " + LIST + "/set-aside"
MOVE_BACK = "POST " + LIST + "/move-back"


def posts(got):
    return [(c["method"] + " " + c["url"], c["body"]) for c in got["calls"] if c["method"] == "POST"]


def test_add_sends_the_email_and_the_project_in_the_body_then_reloads():
    after = [dict(ITEMS[0], state="added", added_by={"id": 1, "name": "Avery Quill"},
                  contact={"id": 40, "name": "Mia Thornton"})] + ITEMS[1:]
    got = opened(responses={ADD: {"status": 201, "body": {"ok": True, "item": after[0]}},
                            GET_LIST: [listed(), listed(after)]},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert posts(got) == [(ADD, {"email": "mia.thornton@switchgrass.example.com", "project_id": PID})]
    assert all("@" not in c["url"] for c in got["calls"]), "an email never goes in an address"
    assert [c["url"] for c in got["calls"]].count(LIST + "?project_id=" + PID) == 2, "reloaded after the add"
    assert "Added Mia Thornton to BD." in got["html"]
    assert "Added by Avery Quill" in rows(got["html"])[0]


def test_an_add_at_a_maintenance_account_says_it_was_added_as_maintenance():
    """#1091: the route follows the account's kind, so Add to BD on a person at a Maintenance account makes a
    Maintenance person; the drawer's toast and Added line say so, from the answer's `added_as`."""
    after = [dict(ITEMS[0], state="added", added_by={"id": 1, "name": "Avery Quill"}, added_as="maintenance",
                  contact={"id": 40, "name": "Mia Thornton"})] + ITEMS[1:]
    got = opened(responses={ADD: {"status": 201, "body": {"ok": True, "item": after[0]}},
                            GET_LIST: [listed(), listed(after)]},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert "Added Mia Thornton as maintenance." in got["html"] and "Added Mia Thornton to BD." not in got["html"]
    assert "Added as maintenance by Avery Quill" in rows(got["html"])[0]
    assert "Added by Blair Fenn" in rows(got["html"])[3], "a BD add still reads as before"


def test_a_changed_name_or_company_is_saved_first_then_added():
    got = opened(responses={EDIT: {"status": 200, "body": {"ok": True, "item": ITEMS[5], "in_bd": False}},
                            ADD: {"status": 201, "body": {"ok": True, "item": ITEMS[5]}}},
                 then="""
g.onInput({ target: el({ bdaI: "5", bdaField: "name", value: "  Ann   Roe " }) });
g.onInput({ target: el({ bdaI: "5", bdaField: "company", value: "Kaw River" }) });
await g.onClick({ target: el({ bdaAct: "add", bdaI: "5" }) });""")
    assert posts(got) == [
        (EDIT, {"email": "ann.roe@kawriver.example.com", "project_id": PID, "name": "Ann Roe"}),
        (ADD, {"email": "ann.roe@kawriver.example.com", "project_id": PID}),
    ], "only what changed is saved (the company was already Kaw River)"


def test_a_refused_add_says_why_on_its_row_and_keeps_what_was_typed():
    got = opened(responses={ADD: {"status": 400, "body": {"ok": False, "message": "Some fields need fixing.",
                                                          "fields": {"name": "Type the person's name."}}}},
                 then="""
g.onInput({ target: el({ bdaI: "5", bdaField: "company", value: "Kaw River Co" }) });
await g.onClick({ target: el({ bdaAct: "add", bdaI: "5" }) });""")
    row = row_html(got["html"], 5)
    assert "Type the person&#39;s name." in row or "Type the person's name." in row
    assert 'value="Kaw River Co"' in row, "what was typed stays"


def test_a_conflict_says_the_servers_words_and_reloads():
    got = opened(responses={ADD: {"status": 409, "body": {"ok": False, "message": "Already added to BD."}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert "Already added to BD." in got["html"]
    assert [c["url"] for c in got["calls"]].count(LIST + "?project_id=" + PID) == 2


def test_not_a_bd_contact_and_move_back_use_the_pages_routes():
    got = opened(then="""
await g.onClick({ target: el({ bdaAct: "set-aside", bdaI: "0" }) });
await settle();
await g.onClick({ target: el({ bdaAct: "move-back", bdaI: "4" }) });""")
    assert posts(got) == [
        (SET_ASIDE, {"email": "mia.thornton@switchgrass.example.com", "project_id": PID}),
        (MOVE_BACK, {"email": "eli.marchetti@brightwater.example.com", "project_id": PID}),
    ]


def test_one_press_at_a_time():
    got = run("""
(async () => {
  const w = world(%s);
  let release;
  const slow = new Promise((r) => { release = r; });
  const fetch0 = w.env.fetch;
  w.env.fetch = async (url, o) => { if (o && o.method === "POST") await slow; return fetch0(url, o); };
  const g = M.create(w.env);
  g.headHtml("%s", "X"); await settle();
  await g.open("%s", "X"); await settle();
  const a = g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });
  await settle();
  const during = pop(w);
  g.onClick({ target: el({ bdaAct: "set-aside", bdaI: "5" }) });
  release(); await a; await settle();
  out({ during, posts: w.calls.filter((c) => c.method === "POST").map((c) => c.url) });
})();
""" % (json.dumps({"me": me("salesperson"), "responses": {GET_LIST: listed()}}), PID, PID))
    assert got["posts"] == [LIST + "/add"]
    import re

    assert all(" disabled" in b for b in re.findall(r"<button[^>]*data-bda-act=\"(?:add|set-aside|move-back)\"[^>]*>",
                                                    got["during"]))


# ── the owner (#1090: the first active salesperson for an admin too) ──────────────────────────────
def test_a_salesperson_has_no_owner_picker():
    got = opened("salesperson")
    assert 'id="bda-owner"' not in got["html"] and not [c for c in got["calls"] if "/api/bd/users" in c["url"]]


@pytest.mark.parametrize("role,first", [("admin", 1), ("assistant", 1)])
def test_an_admin_or_an_assistant_picks_the_owner(role, first):
    """#1090 (spec #1089, open question 1): an admin's picker starts on the first active salesperson by
    id too, as the Potential BD Contacts page's does; "Me" is still its first choice."""
    got = opened(role, responses={ADD: {"status": 201, "body": {"ok": True, "item": ITEMS[0]}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert 'id="bda-owner"' in got["first"]
    assert 'value="%d" selected' % first in got["first"]
    assert posts(got) == [(ADD, {"email": "mia.thornton@switchgrass.example.com", "project_id": PID,
                                 "owner_id": first})]
    names = re.findall(r"<option[^>]*>([^<]*)</option>", got["first"])
    assert names == (["Me (Emery Stoll)", "Avery Quill", "Blair Fenn"] if role == "admin" else ["Avery Quill", "Blair Fenn"])


@pytest.mark.parametrize("role", ["admin", "assistant"])
def test_with_the_first_salespersons_login_off_the_picker_starts_on_the_next(role):
    got = opened(role, responses={GET_USERS: {"status": 200, "body": {"ok": True, "items": USERS[1:]}},
                                  ADD: {"status": 201, "body": {"ok": True, "item": ITEMS[0]}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert 'value="2" selected' in got["first"]
    assert posts(got)[0][1]["owner_id"] == 2


def test_an_admin_with_no_salesperson_starts_on_nobody_and_add_is_off_until_they_pick_themselves():
    nobody = {GET_USERS: {"status": 200, "body": {"ok": True, "items": [USERS[2], USERS[3]]}},
              ADD: {"status": 201, "body": {"ok": True, "item": ITEMS[0]}}}
    got = opened("admin", responses=nobody, then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert posts(got) == []
    assert re.findall(r"<option[^>]*>([^<]*)</option>", got["first"]) == ["No salesperson", "Me (Emery Stoll)"]
    assert '<option value="" selected>' in got["first"]
    assert re.search(r'<button[^>]*data-bda-act="add"[^>]*disabled', row_html(got["first"], 0))
    got = opened("admin", responses=nobody, then="""
g.onInput({ target: el({ bdaOwner: "1", value: "5" }) });
await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });""")
    acts = got["nodes"]["bda-acts-0"]["innerHTML"]
    assert re.search(r'<button[^>]*data-bda-act="add"', acts) and not re.search(r'data-bda-act="add"[^>]*disabled', acts)
    assert posts(got)[0][1]["owner_id"] == 5


def test_an_admin_whose_salespeople_did_not_load_cannot_add_until_they_pick_themselves():
    got = opened("admin", responses={GET_USERS: {"status": 500, "body": {"ok": False}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert posts(got) == []
    assert re.findall(r"<option[^>]*>([^<]*)</option>", got["first"].replace("&#39;", "'")) == [
        "Couldn't load salespeople", "Me (Emery Stoll)"]


def test_a_picked_owner_is_sent():
    got = opened("admin", responses={ADD: {"status": 201, "body": {"ok": True, "item": ITEMS[0]}}},
                 then="""
g.onInput({ target: el({ bdaOwner: "1", value: "2" }) });
await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });""")
    assert posts(got)[0][1]["owner_id"] == 2


def test_an_assistant_whose_salespeople_did_not_load_cannot_add():
    got = opened("assistant", responses={GET_USERS: {"status": 500, "body": {"ok": False}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert posts(got) == []
    assert "salespeople can't be loaded" in got["html"].replace("&#39;", "'")


# ── closing ───────────────────────────────────────────────────────────────────────────────────────
def test_escape_and_close_shut_the_pop_up_only():
    got = run("""
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml("%s", "X"); await settle();
  await g.open("%s", "X"); await settle();
  let stopped = 0;
  g.onKey({ key: "Escape", stopPropagation() { stopped++; } });
  const afterEsc = w.body.kids.length;
  g.onKey({ key: "Escape", stopPropagation() { stopped++; } });
  await g.open("%s", "X"); await settle();
  await g.onClick({ target: el({ bdaAct: "close" }) });
  out({ afterEsc, stopped, afterClose: w.body.kids.length });
})();
""" % (json.dumps({"me": me("salesperson"), "responses": {GET_LIST: listed()}}), PID, PID, PID))
    assert got == {"afterEsc": 0, "stopped": 1, "afterClose": 0}, "a second Escape is the drawer's"


def test_the_head_press_opens_the_pop_up_for_that_project():
    got = run("""
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml("%s", "Old Mill Retrofit"); await settle();
  const btn = el({ bdaAct: "open" });
  btn.closest = (sel) => (sel === "[data-bda-act]" ? btn : sel === "[data-bda-pid]"
    ? { dataset: { bdaPid: "%s", bdaProject: "Old Mill Retrofit" } } : null);
  await g.onClick({ target: btn }); await settle();
  out({ html: pop(w), calls: w.calls.map((c) => c.url) });
})();
""" % (json.dumps({"me": me("salesperson"), "responses": {GET_LIST: listed()}}), PID, PID))
    assert got["calls"] == [LIST + "?project_id=" + PID]
    assert "Old Mill Retrofit" in got["html"] and len(rows(got["html"])) == 6


# ── the review's findings (#1031) ─────────────────────────────────────────────────────────────────
def test_the_owner_picker_reads_every_active_login_on_one_page():
    got = opened("assistant")
    assert [c["url"] for c in got["calls"] if "/api/bd/users" in c["url"]] == [USERS_URL]


def test_an_assistant_with_no_salesperson_is_told_why_add_is_off():
    got = opened("assistant", responses={GET_USERS: {"status": 200, "body": {"ok": True, "items": [USERS[2]]}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert posts(got) == []
    assert "No salesperson to own them" in got["html"]
    import re

    assert re.search(r'<button[^>]*data-bda-act="add"[^>]*disabled', row_html(got["html"], 0))


@pytest.mark.parametrize("answer,words", [
    ({"listed": True, "in_bd": False, "freshness": "live"}, "Moved Eli Marchetti back to To review."),
    ({"listed": False, "in_bd": True, "freshness": "live"},
     "Moved Eli Marchetti back. They're in BD now, so they won't show on To review."),
    ({"listed": False, "in_bd": False, "freshness": "live"},
     "Moved Eli Marchetti back. They'll show on To review with their next proposal."),
    ({"listed": False, "in_bd": False, "freshness": "offline"},
     "Moved Eli Marchetti back. They'll show on To review when the proposal list is back."),
], ids=["listed", "in-bd", "old-proposal", "offline"])
def test_move_back_says_where_the_person_went_as_the_page_does(answer, words):
    body = dict({"ok": True, "item": dict(ITEMS[4], state="to_review", set_aside_by=None)}, **answer)
    got = opened(responses={MOVE_BACK: {"status": 200, "body": body}},
                 then='await g.onClick({ target: el({ bdaAct: "move-back", bdaI: "4" }) });')
    assert words in got["html"].replace("&#39;", "'")


def test_an_add_that_may_be_a_duplicate_says_so_as_the_page_does():
    got = opened(responses={ADD: {"status": 201, "body": {"ok": True, "item": ITEMS[0],
                                                          "possible_duplicates": [{"id": 9}]}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) });')
    assert "Added Mia Thornton to BD. They may be a duplicate: check their contact page." in got["html"]


def test_a_press_keeps_focus_in_the_pop_up_and_a_refused_field_is_announced():
    got = opened(responses={ADD: {"status": 400, "body": {"ok": False, "message": "Some fields need fixing.",
                                                          "fields": {"name": "Type the person's name."}}}},
                 then='await g.onClick({ target: el({ bdaAct: "add", bdaI: "5" }) });')
    assert got["focused"] == ["bda-msg", "bda-row-msg"], "the status line while it works, then the refusal"
    row = row_html(got["html"], 5)
    assert 'id="bda-row-msg"' in row and 'role="alert"' in row and 'tabindex="-1"' in row
    assert "Saving" not in got["html"], "the working line is gone once the answer is in"


def test_the_working_line_shows_while_a_press_is_out():
    got = opened(responses={ADD: {"status": 201, "body": {"ok": True, "item": ITEMS[0]}}},
                 then='const p = g.onClick({ target: el({ bdaAct: "add", bdaI: "0" }) }); '
                      'var during = pop(w); await p;')
    assert "Saving" in got["during"]
    assert got["focused"][0] == "bda-msg" and got["focused"][-1] == "bda-msg"


def test_a_changed_name_is_saved_before_not_a_bd_contact_too():
    got = opened(responses={EDIT: {"status": 200, "body": {"ok": True, "item": ITEMS[5], "in_bd": False}}},
                 then='''
g.onInput({ target: el({ bdaI: "5", bdaField: "name", value: "Ann Roe" }) });
await g.onClick({ target: el({ bdaAct: "set-aside", bdaI: "5" }) });''')
    assert posts(got) == [
        (EDIT, {"email": "ann.roe@kawriver.example.com", "project_id": PID, "name": "Ann Roe"}),
        (SET_ASIDE, {"email": "ann.roe@kawriver.example.com", "project_id": PID}),
    ]
    assert "Ann Roe is set aside" in got["html"]


def test_the_heading_has_its_own_close_x():
    import re

    html = opened()["html"]
    head = html[:html.index('id="bda-msg"')]
    assert re.search(r'<button type="button"[^>]*data-bda-act="close"[^>]*aria-label="Close"', head), head


CLOSING = """
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml("%s", "X");
  await settle();
  await g.open("%s", "X"); await settle();
  %s
  await settle();
  out({ open: w.body.kids.length, focused: w.focused });
})();
"""


@pytest.mark.parametrize("how", [
    'await g.onClick({ target: el({ bdaAct: "close" }) });',
    'g.onKey({ key: "Escape", stopPropagation() {} });',
    'await g.onClick({ target: w.body.kids[0] });',
], ids=["close", "escape", "backdrop"])
def test_closing_returns_focus_to_add_to_bd_and_the_backdrop_closes(how):
    got = run(CLOSING % (json.dumps({"me": me("salesperson"), "responses": {GET_LIST: listed()}}), PID, PID, how))
    assert got["open"] == 0
    assert got["focused"][-1:] == ["opener"]


def test_a_press_inside_the_card_does_not_close_it():
    got = run(CLOSING % (json.dumps({"me": me("salesperson"), "responses": {GET_LIST: listed()}}), PID, PID,
                         "await g.onClick({ target: { closest: () => null } });"))
    assert got["open"] == 1


TRAP = """
(async () => {
  const w = world(%s);
  const g = M.create(w.env);
  g.headHtml("%s", "X"); await settle();
  await g.open("%s", "X"); await settle();
  const moved = [];
  const a = { focus() { moved.push("a"); } }, b = { focus() { moved.push("b"); } };
  const box = w.body.kids[0];
  box.querySelectorAll = () => [a, b];
  box.contains = (n) => n === a || n === b;
  let prevented = 0;
  const key = (shiftKey, active) => { w.env.document.activeElement = active;
    g.onKey({ key: "Tab", shiftKey, preventDefault() { prevented++; } }); };
  key(false, b);          // Tab on the last: back to the first
  key(true, a);           // Shift+Tab on the first: to the last
  key(false, a);          // Tab in the middle: the browser's own
  key(false, { outside: true });   // focus fell out of the card: back in
  out({ moved, prevented });
})();
"""


def test_tab_stays_inside_the_pop_up():
    got = run(TRAP % (json.dumps({"me": me("salesperson"), "responses": {GET_LIST: listed()}}), PID, PID))
    assert got == {"moved": ["a", "b", "a"], "prevented": 3}

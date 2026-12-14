"""The "Connect Raken" control on the Project Analytics page (frontend/js/raken-connect.js, #781).

Run under node with a small fake document, fetch and auth standing in for the browser, the same way
the page's other scripts are tested. What it must get right: a member who is not an admin sees
nothing and nothing is asked of the server; an admin sees the status line and the button; a sign-in
coming back from Raken leaves the address at once and is handed to the server; only Raken's own
Allow page is ever followed.

Made-up numbers and codes only; this repo is public. Skipped when node isn't installed.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
SCRIPT = FRONTEND / "js" / "raken-connect.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

HARNESS = r"""
const R = require(%s);
function el(tag) {
  const e = { tag, children: [], style: {}, className: "", textContent: "", disabled: false,
              listeners: {}, type: "", title: "", hidden: false, attrs: {} };
  e.setAttribute = (k, v) => { e.attrs[k] = String(v); };
  e.appendChild = (c) => { e.children.push(c); return c; };
  e.removeChild = (c) => { e.children = e.children.filter((x) => x !== c); return c; };
  e.insertBefore = (c, ref) => {
    const i = ref ? e.children.indexOf(ref) : -1;
    if (i === -1) e.children.push(c); else e.children.splice(i, 0, c);
    return c;
  };
  e.addEventListener = (n, f) => { e.listeners[n] = f; };
  return e;
}
function world(opts) {
  const top = el("div");
  const body = el("body");
  body.firstChild = null;
  body.insertBefore = (c) => { body.children.unshift(c); return c; };
  const calls = [];
  const went = [];
  const replaced = [];
  const confirms = [];
  const responses = opts.responses || {};
  const env = {
    auth: { ready: Promise.resolve(), user: () => opts.user },
    document: { createElement: el, querySelector: (s) => (s === ".top" && !opts.noTop ? top : null), body },
    location: { search: opts.search || "", pathname: "/project-calendar.html", hash: "" },
    history: { replaceState: (a, b, url) => replaced.push(url) },
    fetch: async (url, o) => {
      calls.push({ url, method: (o && o.method) || "GET", headers: (o && o.headers) || {},
                   body: o && o.body ? JSON.parse(o.body) : null });
      const path = url.replace(/\?.*$/, "");
      const key = ((o && o.method) || "GET") + " " + path;
      const r = responses[key] || { status: 200, body: {} };
      return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
    },
    base: () => "",
    authHeaders: () => ({ Authorization: "Bearer made-up" }),
    go: (u) => went.push(u),
    confirm: (m) => { confirms.push(m); return !!opts.confirm; },
  };
  return { env, top, body, calls, went, replaced, confirms };
}
const out = (v) => console.log(JSON.stringify(v));
"""

CONNECTED = {"ok": True, "state": "connected", "configured": True, "signed_in_as": "Pat Example",
             "role": "ROLE_USER", "message": "Connected as Pat Example."}
MCP_CONNECTED_EARLY = {"configured": True, "state": "connected"}
MCP_CONNECTED_FULL = {"configured": True, "state": "connected", "signed_in_as": "Pat Example",
                      "connected_by": "tester@wetreadwell.com",
                      "connected_at": "2026-12-03T08:15:00-06:00"}


def run(script: str):
    proc = subprocess.run(["node", "-e", (HARNESS % json.dumps(str(SCRIPT))) + script],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _texts(box_var="box"):
    return "%s ? %s.children.map((c) => c.textContent) : null" % (box_var, box_var)


def _buttons(box_var="box"):
    """Each button's label, colour class, tooltip and spoken name."""
    return ("%s.children.slice(1).map((c) => ({ label: c.textContent, cls: c.className, "
            "tip: c.title, aria: c.attrs[\"aria-label\"] || null }))" % box_var)


def test_a_member_who_is_not_an_admin_sees_nothing_and_nothing_is_asked():
    got = run("""
(async () => {
  const w = world({ user: { role: "user" }, search: "?raken_code=c&raken_state=s" });
  const box = await R.boot(w.env);
  out({ box, calls: w.calls.length, top: w.top.children.length, body: w.body.children.length });
})();
""")
    assert got == {"box": None, "calls": 0, "top": 0, "body": 0}


def test_signed_out_or_unknown_shows_nothing():
    got = run("""
(async () => {
  const w = world({ user: null });
  out({ box: await R.boot(w.env), calls: w.calls.length });
})();
""")
    assert got == {"box": None, "calls": 0}


@pytest.mark.parametrize("role", ["admin", "super_admin"])
def test_an_admin_sees_the_status_and_the_button(role):
    got = run("""
(async () => {
  const w = world({ user: { role: %s }, responses: { "GET /api/raken/status": { status: 200, body: %s } } });
  const box = await R.boot(w.env);
  out({ in_top: w.top.children[0] === box, texts: %s, calls: w.calls });
})();
""" % (json.dumps(role), json.dumps(CONNECTED), _texts()))
    assert got["in_top"] is True
    assert got["texts"] == ["", "Raken Connected", "Disconnect Raken"], "no status line while all is well"
    assert [(c["method"], c["url"]) for c in got["calls"]] == [("GET", "/api/raken/status")]
    assert got["calls"][0]["headers"]["Authorization"] == "Bearer made-up"


def test_the_colour_is_a_class_from_the_pages_stylesheet_never_a_style_set_in_script():
    """Green when connected, red when the connection dropped (expired, or Raken has the Public API
    off), white when never connected (Hanz, 2026-12-10). The line stays hidden in each case."""
    got = run("""
(async () => {
  const results = [];
  for (const [status, body] of [[200, %s], [200, { configured: true, state: "expired", message: "x" }],
                                [200, { configured: true, state: "not_provisioned", message: "x" }],
                                [200, { configured: true, state: "not_connected", message: "y" }]]) {
    const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status, body } } });
    const box = await R.boot(w.env);
    results.push({ box: box.className, line_hidden: box.children[0].hidden,
                   main: box.children[1].className, aria: box.children[1].attrs["aria-label"],
                   styles: [box, ...box.children].map((e) => Object.keys(e.style).length) });
  }
  out(results);
})();
""" % json.dumps(CONNECTED))
    assert [r["main"] for r in got] == ["btn raken-on", "btn raken-off", "btn raken-off", "btn"]
    assert [r["aria"] for r in got] == ["Raken Connected", "Connect Raken, connection lost",
                                        "Connect Raken, connection lost", "Connect Raken, not connected"]
    assert all(r["line_hidden"] is True for r in got)
    assert all(r["box"] == "raken-connect" for r in got)
    assert all(set(r["styles"]) == {0} for r in got)
    html = (FRONTEND / "project-calendar.html").read_text(encoding="utf-8")
    for cls in (".raken-connect", ".raken-status", ".raken-warn", ".btn.raken-on", ".btn.raken-off"):
        assert cls in html, cls


@pytest.mark.parametrize("mcp_state, cls", [("connected", "btn raken-on"), ("expired", "btn raken-off"),
                                            ("not_connected", "btn")])
def test_the_fallback_button_takes_the_mcps_own_colour(mcp_state, cls):
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 200,
    body: { configured: true, state: "connected", signed_in_as: "Pat Example", role: "ROLE_USER",
            mcp: { configured: true, state: %s } } } } });
  const box = await R.boot(w.env);
  out(%s);
})();
""" % (json.dumps(mcp_state), _buttons()))
    assert got[0]["cls"] == "btn raken-on", "the Public API is connected"
    on = cls == "btn raken-on"
    assert got[1]["label"] == ("MCP fallback connected" if on else "Connect the MCP fallback")
    assert got[1]["cls"] == cls
    spoken = {"btn raken-off": "connection lost", "btn": "not connected"}
    assert got[1]["aria"] == ("MCP fallback connected" if on else "Connect the MCP fallback, " + spoken[cls])


def test_on_a_server_with_only_the_mcp_connect_raken_takes_the_mcps_colour():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 200,
    body: { configured: false, state: "not_connected", mcp: { configured: true, state: "expired" } } } } });
  const box = await R.boot(w.env);
  out(%s);
})();
""" % _buttons())
    assert [(b["label"], b["cls"]) for b in got] == [("Connect Raken", "btn raken-off")]


def test_the_details_the_line_held_are_each_buttons_tooltip():
    """The status line is gone (Hanz, 2026-12-10); who is signed in, the view-only warning, the
    fallback and the day's calls are on Connect Raken's tooltip, the MCP's own on its button."""
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 200,
    body: %s } } });
  const box = await R.boot(w.env);
  out(%s);
})();
""" % (json.dumps(dict(CONNECTED, role="ROLE_ADMIN", calls_today=14, call_budget=500, mcp=MCP_CONNECTED_FULL)),
       _buttons()))
    assert got[0]["tip"] == ("Connected as Pat Example. This Raken account can change data in Raken. "
                             "For safety, connect with a view-only Raken user. The MCP fallback is "
                             "signed in. Raken calls today: 14 of 500")
    assert got[1]["tip"].startswith("Signed in to Raken as Pat Example. Connected through Raken's MCP")


def test_when_the_status_cannot_be_read_the_line_says_so_and_the_buttons_are_white():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 500,
    body: { detail: "made-up status failure" } } } });
  const box = await R.boot(w.env);
  out({ line: box.children[0].textContent, hidden: box.children[0].hidden,
        cls: box.children[0].className, buttons: %s });
})();
""" % _buttons())
    assert got["line"] == "made-up status failure" and got["hidden"] is False
    assert got["cls"] == "raken-status raken-warn"
    assert [(b["cls"], b["aria"]) for b in got["buttons"]] == [("btn", "Connect Raken")]


def test_without_a_header_it_makes_its_own_row():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, noTop: true });
  const box = await R.boot(w.env);
  out({ row: w.body.children.length === 1 && w.body.children[0].children[0] === box });
})();
""")
    assert got == {"row": True}


def test_a_sign_in_back_from_raken_leaves_the_address_then_is_handed_to_the_server():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" },
                    search: "?tab=schedule&raken_code=made-up-code&raken_state=made-up-state",
                    responses: { "GET /api/raken/status": { status: 200, body: %s } } });
  const box = await R.boot(w.env);
  out({ replaced: w.replaced, calls: w.calls.map((c) => [c.method, c.url, c.body]), texts: %s });
})();
""" % (json.dumps(CONNECTED), _texts()))
    assert got["replaced"] == ["/project-calendar.html?tab=schedule"]
    assert got["calls"] == [
        ["POST", "/api/raken/callback", {"code": "made-up-code", "state": "made-up-state"}],
        ["GET", "/api/raken/status", None]]
    assert got["texts"][0] == ""


def test_a_refused_sign_in_shows_the_servers_plain_reason():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, search: "?raken_code=c&raken_state=s",
    responses: { "POST /api/raken/callback": { status: 400,
      body: { detail: "made-up refusal 5521" } } } });
  const box = await R.boot(w.env);
  out({ texts: %s, line: box.children[0].className,
        calls: w.calls.map((c) => c.method + " " + c.url) });
})();
""" % _texts())
    assert got["texts"][0] == "made-up refusal 5521"
    assert got["line"] == "raken-status raken-warn"
    assert got["calls"] == ["POST /api/raken/callback", "GET /api/raken/status"], (
        "the status is still asked, so the buttons go where they should")


def test_a_cancelled_sign_in_sends_nothing_to_raken():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, search: "?raken_error=access_denied&raken_state=s" });
  const box = await R.boot(w.env);
  out({ texts: %s, calls: w.calls.map((c) => c.method + " " + c.url), replaced: w.replaced,
        line: box.children[0].className });
})();
""" % _texts())
    assert got["calls"] == ["GET /api/raken/status"]
    assert got["replaced"] == ["/project-calendar.html"]
    assert got["texts"][0] == "The Raken sign-in was cancelled. Nothing was changed."
    assert got["line"] == "raken-status raken-warn"


@pytest.mark.parametrize("public_configured, buttons, route", [
    (False, ["Raken Connected"], "/api/raken/connect?via=mcp"),
    (True, ["Connect Raken", "MCP fallback connected"], "/api/raken/connect")])
def test_after_a_cancelled_or_refused_sign_in_the_buttons_go_where_they_should(public_configured,
                                                                               buttons, route):
    """A server with only the MCP keeps Connect Raken on the MCP after a cancelled sign-in, and a
    server with both still shows the fallback's button."""
    got = run("""
(async () => {
  const results = [];
  for (const search of ["?raken_error=access_denied&raken_state=s", "?raken_code=c&raken_state=s"]) {
    const w = world({ user: { role: "admin" }, search, responses: {
      "POST /api/raken/callback": { status: 400, body: { detail: "made-up" } },
      "GET /api/raken/status": { status: 200, body: { ok: true, configured: %s,
                                 state: "not_connected", message: "made-up", mcp: %s } },
      "GET /api/raken/connect": { status: 200, body: { ok: true,
                                 url: "https://mcp.rakenapp.com/authorize?state=z" } } } });
    const box = await R.boot(w.env);
    const texts = %s;
    await box.children[1].listeners.click();
    results.push({ texts, asked: w.calls[w.calls.length - 1].url });
  }
  out(results);
})();
""" % (json.dumps(public_configured), json.dumps(MCP_CONNECTED_EARLY), _texts()))
    for r in got:
        assert r["texts"][1:] == buttons
        assert r["asked"] == route


def test_connect_raken_starts_the_public_api_sign_in_and_follows_only_its_allow_page():
    """Project Analytics reads Raken's Public API first, so "Connect Raken" signs in to it. Its
    Allow page is fixed, so only that one page is followed: never the MCP's, never another host."""
    got = run("""
(async () => {
  const results = [];
  for (const url of ["https://app.rakenapp.com/oauth/authorize?state=y",
                     "https://mcp.rakenapp.com/authorize?response_type=code&state=x",
                     "https://app.rakenapp.com/oauth/other?state=y",
                     "http://app.rakenapp.com/oauth/authorize?state=y",
                     "https://evil.example/oauth/authorize", "javascript:alert(1)",
                     "https://app.rakenapp.com.evil.example/oauth/authorize",
                     "https://user:pw@app.rakenapp.com/oauth/authorize?state=y"]) {
    const w = world({ user: { role: "admin" }, responses: {
      "GET /api/raken/status": { status: 200, body: %s },
      "GET /api/raken/connect": { status: 200, body: { ok: true, url } } } });
    const box = await R.boot(w.env);
    await box.children[1].listeners.click();
    results.push({ went: w.went, asked: w.calls.map((c) => c.method + " " + c.url) });
  }
  out(results);
})();
""" % json.dumps(CONNECTED))
    assert got[0]["went"] == ["https://app.rakenapp.com/oauth/authorize?state=y"]
    assert got[0]["asked"] == ["GET /api/raken/status", "GET /api/raken/connect"]
    assert [r["went"] for r in got[1:]] == [[], [], [], [], [], [], []]


def test_before_the_status_answers_connect_raken_is_still_the_public_apis():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: {
    "GET /api/raken/status": { status: 500, body: { detail: "made-up" } },
    "GET /api/raken/connect": { status: 200, body: { ok: true,
                                url: "https://app.rakenapp.com/oauth/authorize?state=y" } } } });
  const box = await R.boot(w.env);
  await box.children[1].listeners.click();
  out({ asked: w.calls.map((c) => c.url), went: w.went });
})();
""")
    assert got == {"asked": ["/api/raken/status", "/api/raken/connect"],
                   "went": ["https://app.rakenapp.com/oauth/authorize?state=y"]}


MCP_CONNECTED = {"configured": True, "state": "connected", "message": "Connected to Raken's MCP.",
                 "connected_by": "tester@wetreadwell.com",
                 "connected_at": "2026-12-03T08:15:00-06:00",
                 "signed_in_as": "Pat Example"}


def test_the_mcp_line_says_who_signed_in_and_when_raken_was_last_read():
    got = run("""out([
  R.statusLine({ state: "not_provisioned", message: "made-up public line", mcp: %s,
                 last_read: { as_of: "2026-12-03T05:02:00-06:00", source: "mcp" } }),
  R.statusLine({ state: "not_provisioned", message: "made-up public line", mcp: %s,
                 last_read: null }),
  R.statusLine({ state: "not_connected", message: "Raken is not connected.", mcp: %s,
                 last_read: { as_of: "2026-12-03T17:40:00-06:00", source: "public_api" } }),
])""" % (json.dumps(MCP_CONNECTED), json.dumps(MCP_CONNECTED), json.dumps(MCP_CONNECTED)))
    assert got[0] == {"text": "Signed in to Raken as Pat Example. Connected through Raken's MCP by "
                              "tester@wetreadwell.com on Dec 3, 2026. Last read Raken Dec 3, "
                              "5:02 AM (Central), through its MCP.", "tone": "ok"}
    assert got[1]["text"] == ("Signed in to Raken as Pat Example. Connected through Raken's MCP by "
                              "tester@wetreadwell.com on Dec 3, 2026. Raken has not been read yet.")
    assert got[2]["text"].endswith("Last read Raken Dec 3, 5:40 PM (Central), through its Public API.")


@pytest.mark.parametrize("signed_in_as", [None, "", 7])
def test_without_the_raken_account_name_the_line_just_says_signed_in_to_raken(signed_in_as):
    """A failed get_user_info leaves no name: the line still reads, and never says "as null"."""
    mcp = dict(MCP_CONNECTED, signed_in_as=signed_in_as)
    got = run("""out(R.statusLine({ state: "not_provisioned", message: "made-up", mcp: %s,
                 last_read: null }))""" % json.dumps(mcp))
    assert got == {"text": "Signed in to Raken. Connected through Raken's MCP by "
                           "tester@wetreadwell.com on Dec 3, 2026. Raken has not been read yet.",
                   "tone": "ok"}


def test_an_expired_mcp_sign_in_warns_the_admin_and_names_the_fallbacks_button():
    """Connect Raken signs in to the Public API now, so the MCP's own button is the one to press."""
    got = run("""out(R.statusLine({ configured: true, state: "not_provisioned", message: "made-up public line",
  mcp: { configured: true, state: "expired",
         message: "Raken sign-in has expired. An admin must Connect Raken again." } }))""")
    assert got == {"text": "The sign-in to Raken's MCP has expired. Press Connect the MCP "
                           "fallback to sign in again.", "tone": "warn"}


def test_on_a_server_with_only_the_mcp_an_expired_mcp_points_to_connect_raken():
    """There the one button, Connect Raken, is the MCP's: the line never names a button that is
    not on the page."""
    got = run("""out(R.statusLine({ configured: false, state: "not_connected", message: "made-up",
  mcp: { configured: true, state: "expired" } }))""")
    assert got == {"text": "The sign-in to Raken's MCP has expired. Press Connect Raken to sign in "
                           "again.", "tone": "warn"}


def test_the_public_apis_own_trouble_comes_first_and_the_fallback_follows():
    """The Public API is what Project Analytics reads first, so its expired sign-in or its error is
    the line; a signed-in MCP only adds how the fallback stands."""
    got = run("""out([
  R.statusLine({ configured: true, state: "expired", message: "made-up expired line", mcp: %s }),
  R.statusLine({ configured: true, state: "connected", error: "made-up error", mcp: %s }),
  R.statusLine({ configured: true, state: "expired", message: "made-up expired line",
                 mcp: { configured: true, state: "expired" } }),
])""" % (json.dumps(MCP_CONNECTED), json.dumps(MCP_CONNECTED)))
    assert got[0] == {"text": "made-up expired line The MCP fallback is signed in.", "tone": "warn"}
    assert got[1] == {"text": "Raken is connected. made-up error The MCP fallback is signed in.",
                      "tone": "warn"}
    assert got[2] == {"text": "made-up expired line The MCP fallback's sign-in has expired.",
                      "tone": "warn"}


def test_a_public_api_raken_has_not_turned_on_points_to_the_mcp_fallback():
    got = run("""out(R.statusLine({ configured: true, state: "not_provisioned", message: "made-up public line",
  mcp: { configured: true, state: "not_connected", message: "Raken is not connected." } }))""")
    assert got == {"text": "made-up public line Press Connect the MCP fallback to read Raken "
                           "through its MCP instead.", "tone": "warn"}


@pytest.mark.parametrize("public_state, disconnect", [
    ("not_connected", False), ("expired", True), ("connected", True), ("not_provisioned", True)])
def test_a_second_button_signs_in_the_mcp_fallback_whatever_the_public_apis_state(public_state,
                                                                                 disconnect):
    """MCP is the fallback (Hanz, 2026-12-10): an admin can keep it signed in at any time, so it
    is ready when the Public API gives no answer."""
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: {
    "GET /api/raken/status": { status: 200, body: { ok: true, configured: true, state: %s,
                               message: "made-up", mcp: %s } },
    "GET /api/raken/connect": { status: 200, body: { ok: true,
                               url: "https://mcp.rakenapp.com/authorize?state=z" } } } });
  const box = await R.boot(w.env);
  const texts = %s;
  await box.children[2].listeners.click();
  out({ texts, asked: w.calls.map((c) => c.url), went: w.went });
})();
""" % (json.dumps(public_state), json.dumps(MCP_CONNECTED), _texts()))
    tail = ["Disconnect Raken"] if disconnect else []
    main = "Raken Connected" if public_state == "connected" else "Connect Raken"
    assert got["texts"][1:] == [main, "MCP fallback connected"] + tail
    assert got["asked"][-1] == "/api/raken/connect?via=mcp"
    assert got["went"] == ["https://mcp.rakenapp.com/authorize?state=z"]


def test_the_fallback_button_follows_only_rakens_own_pages():
    """The MCP's Allow page comes from Raken's published metadata, so its button follows any https
    page on rakenapp.com (or a subdomain), and nothing else."""
    got = run("""
(async () => {
  const results = [];
  for (const url of ["https://mcp.rakenapp.com/authorize?state=z",
                     "https://app.rakenapp.com/oauth/authorize?state=z",
                     "https://evil.example/authorize", "http://mcp.rakenapp.com/authorize",
                     "https://mcp.rakenapp.com.evil.example/authorize",
                     "https://notrakenapp.com/authorize", "https://user@mcp.rakenapp.com/authorize"]) {
    const w = world({ user: { role: "admin" }, responses: {
      "GET /api/raken/status": { status: 200, body: { ok: true, configured: true,
                                 state: "not_connected", message: "made-up", mcp: %s } },
      "GET /api/raken/connect": { status: 200, body: { ok: true, url } } } });
    const box = await R.boot(w.env);
    await box.children[2].listeners.click();
    results.push(w.went);
  }
  out(results);
})();
""" % json.dumps(MCP_CONNECTED))
    assert got == [["https://mcp.rakenapp.com/authorize?state=z"],
                   ["https://app.rakenapp.com/oauth/authorize?state=z"], [], [], [], [], []]


def test_no_fallback_button_when_the_server_has_no_mcp():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: {
    "GET /api/raken/status": { status: 200, body: { ok: true, configured: true,
                               state: "not_connected", message: "made-up",
                               mcp: { configured: false, state: "not_connected" } } } } });
  const box = await R.boot(w.env);
  out(%s);
})();
""" % _texts())
    assert got[1:] == ["Connect Raken"]


def test_without_the_public_api_on_the_server_connect_raken_signs_in_the_mcp():
    """A server with no Public API client set up can still read Raken: there the one button is the
    MCP's, and there is no second one."""
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: {
    "GET /api/raken/status": { status: 200, body: { ok: true, configured: false,
                               state: "not_connected", message: "made-up", mcp: %s } },
    "GET /api/raken/connect": { status: 200, body: { ok: true,
                               url: "https://mcp.rakenapp.com/authorize?state=z" } } } });
  const box = await R.boot(w.env);
  const texts = %s;
  await box.children[1].listeners.click();
  out({ texts, asked: w.calls.map((c) => c.url), went: w.went });
})();
""" % (json.dumps(MCP_CONNECTED), _texts()))
    assert got["texts"][1:] == ["Raken Connected"], "the MCP is signed in, so Connect Raken is green"
    assert got["asked"][-1] == "/api/raken/connect?via=mcp"
    assert got["went"] == ["https://mcp.rakenapp.com/authorize?state=z"]


def test_status_lines_in_plain_words():
    got = run("""
out([
  R.statusLine({ state: "expired", message: "Raken sign-in has expired. An admin must Connect Raken again." }),
  R.statusLine({ state: "not_connected", message: "Raken is not connected." }),
  R.statusLine({ state: "connected", message: "Connected.", error: "Raken is limiting requests right now. Try again later." }),
  R.statusLine(null),
]);
""")
    assert got[0] == {"text": "Raken sign-in has expired. An admin must Connect Raken again.", "tone": "warn"}
    assert got[1] == {"text": "Raken is not connected.", "tone": "muted"}
    assert got[2]["text"] == "Raken is connected. Raken is limiting requests right now. Try again later."
    assert got[3]["tone"] == "warn"


def test_the_tooltip_shows_the_days_raken_calls_and_the_budget():
    """#928: the admin sees how much of the day's Raken budget is spent, whatever the state."""
    got = run("""
(async () => {
  const tips = [];
  for (const body of [%s, %s, %s]) {
    const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 200, body } } });
    const box = await R.boot(w.env);
    tips.push(box.children[1].title);
  }
  out(tips);
})();
""" % (json.dumps(dict(CONNECTED, calls_today=12, call_budget=3000)),
       json.dumps({"state": "not_connected", "message": "Raken is not connected.",
                   "calls_today": 0, "call_budget": 500}),
       json.dumps(CONNECTED)))
    assert got[0] == "Connected as Pat Example. Raken calls today: 12 of 3000"
    assert got[1] == "Raken is not connected. Raken calls today: 0 of 500"
    assert "Raken calls today" not in got[2], "no count from the server, no count shown"


# Made up: the page passes the server's line through unchanged. test_raken.py pins the real one.
NOT_PROVISIONED_LINE = "made-up not-provisioned line 4410"


def test_an_account_without_the_public_api_is_red_and_its_tooltip_says_why():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 200,
    body: { ok: true, configured: true, state: "not_provisioned", message: %s } } } });
  const box = await R.boot(w.env);
  out({ texts: %s, main: box.children[1].className, tip: box.children[1].title });
})();
""" % (json.dumps(NOT_PROVISIONED_LINE), _texts()))
    assert got["texts"][0] == "" and got["main"] == "btn raken-off"
    assert got["tip"] == NOT_PROVISIONED_LINE


def test_without_a_server_message_the_line_still_says_only_raken_can_fix_it():
    got = run("""out(R.statusLine({ state: "not_provisioned" }));""")
    assert got["tone"] == "warn"
    assert "Raken has to enable it; nothing needs to change here." in got["text"]
    assert "Connect" not in got["text"]

def test_the_page_loads_it_last_and_it_writes_no_style_attribute():
    html = (FRONTEND / "project-calendar.html").read_text(encoding="utf-8")
    assert html.index('src="/js/project-calendar.js"') < html.index('src="/js/raken-connect.js"')
    js = SCRIPT.read_text(encoding="utf-8")
    assert 'style="' not in js and "style='" not in js
    assert "innerHTML" not in js, "server values are shown with textContent only"


# ── the connected account, its role, and Disconnect Raken (#927) ─────────────
WARNING = ("This Raken account can change data in Raken. For safety, connect with a view-only "
           "Raken user.")


@pytest.mark.parametrize("role, warned", [("ROLE_USER", False), ("ROLE_ADMIN", True),
                                          ("ROLE_ACCOUNT_ADMIN", True), ("ROLE_WORKER", True),
                                          ("ROLE_PROJECT_MEMBER", True), (None, True)])
def test_the_line_says_who_is_connected_and_warns_unless_the_account_is_view_only(role, warned):
    got = run("""out(R.statusLine(%s))""" % json.dumps(dict(CONNECTED, role=role)))
    if warned:
        assert got == {"text": "Connected as Pat Example. " + WARNING, "tone": "warn"}
    else:
        assert got == {"text": "Connected as Pat Example.", "tone": "ok"}


def test_without_a_name_the_connected_line_still_reads():
    got = run("""out(R.statusLine(%s))""" % json.dumps(dict(CONNECTED, signed_in_as=None)))
    assert got == {"text": "Connected to Raken.", "tone": "ok"}


def test_the_public_api_line_comes_before_the_mcp_line_when_both_are_connected():
    """Project Analytics reads the Public API first, so its account and warning are what matter."""
    got = run("""out(R.statusLine(%s))""" % json.dumps(dict(CONNECTED, role="ROLE_ADMIN",
                                                             mcp=MCP_CONNECTED)))
    assert got["text"] == "Connected as Pat Example. " + WARNING + " The MCP fallback is signed in."


@pytest.mark.parametrize("mcp, note", [
    ({"configured": True, "state": "connected"}, " The MCP fallback is signed in."),
    ({"configured": True, "state": "expired"}, " The MCP fallback's sign-in has expired."),
    ({"configured": True, "state": "not_connected"}, " The MCP fallback is not signed in."),
    ({"configured": False, "state": "not_connected"}, ""),
    (None, "")])
def test_the_connected_line_says_whether_the_mcp_fallback_is_ready(mcp, note):
    body = dict(CONNECTED)
    if mcp is not None:
        body["mcp"] = mcp
    got = run("""out(R.statusLine(%s))""" % json.dumps(body))
    assert got == {"text": "Connected as Pat Example." + note, "tone": "ok"}


def test_disconnect_asks_first_and_sends_nothing_when_the_admin_says_no():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, confirm: false,
                    responses: { "GET /api/raken/status": { status: 200, body: %s } } });
  const box = await R.boot(w.env);
  await box.children[2].listeners.click();
  out({ asked: w.calls.map((c) => c.method + " " + c.url), confirms: w.confirms, texts: %s });
})();
""" % (json.dumps(CONNECTED), _texts()))
    assert got["asked"] == ["GET /api/raken/status"]
    assert len(got["confirms"]) == 1 and got["confirms"][0].startswith("Disconnect Raken?")
    assert got["texts"][-1] == "Disconnect Raken"


def test_disconnect_posts_to_the_server_then_shows_the_new_status():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, confirm: true,
                    responses: { "GET /api/raken/status": { status: 200, body: %s },
                                 "POST /api/raken/disconnect": { status: 200,
                                   body: { ok: true, state: "not_connected" } } } });
  const box = await R.boot(w.env);
  w.env.fetch = ((inner) => async (url, o) => {
    if (url === "/api/raken/status") {
      w.calls.push({ url, method: "GET", headers: {}, body: null });
      return { ok: true, status: 200, json: async () => ({ ok: true, configured: true,
        state: "not_connected", message: "Raken is not connected." }) };
    }
    return inner(url, o);
  })(w.env.fetch);
  await box.children[2].listeners.click();
  out({ asked: w.calls.map((c) => [c.method, c.url, c.headers.Authorization || null]), texts: %s });
})();
""" % (json.dumps(CONNECTED), _texts()))
    assert got["asked"] == [["GET", "/api/raken/status", "Bearer made-up"],
                            ["POST", "/api/raken/disconnect", "Bearer made-up"],
                            ["GET", "/api/raken/status", None]]
    assert got["texts"] == ["", "Connect Raken"]


def test_a_refused_disconnect_shows_the_servers_plain_reason_and_keeps_the_button():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, confirm: true,
                    responses: { "GET /api/raken/status": { status: 200, body: %s },
                                 "POST /api/raken/disconnect": { status: 502,
                                   body: { detail: "Raken could not be reached." } } } });
  const box = await R.boot(w.env);
  await box.children[2].listeners.click();
  out({ texts: %s, line: box.children[0].className, disabled: box.children[2].disabled });
})();
""" % (json.dumps(CONNECTED), _texts()))
    assert got["texts"] == ["Raken could not be reached.", "Raken Connected", "Disconnect Raken"]
    assert got["line"] == "raken-status raken-warn"
    assert got["disabled"] is False


@pytest.mark.parametrize("after, texts", [
    ({"ok": True, "configured": True, "state": "not_connected", "message": "Raken is not connected.",
      "mcp": {"configured": False, "state": "not_connected"}},
     ["", "Connect Raken"]),
    ({"ok": True, "configured": True, "state": "expired", "message": "made-up expired line",
      "mcp": {"configured": True, "state": "connected"}},
     ["", "Connect Raken", "MCP fallback connected", "Disconnect Raken"]),
])
def test_the_fallback_button_follows_each_new_status(after, texts):
    """Gone when a later status no longer offers it; when it first appears beside Disconnect
    Raken, it sits before it."""
    first = dict(CONNECTED, mcp=MCP_CONNECTED) if after["mcp"]["configured"] is False else CONNECTED
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, confirm: true, responses: {
    "GET /api/raken/status": { status: 200, body: %s },
    "POST /api/raken/disconnect": { status: 200, body: { ok: true } } } });
  const box = await R.boot(w.env);
  const before = %s;
  w.env.fetch = ((inner) => async (url, o) => url === "/api/raken/status"
    ? { ok: true, status: 200, json: async () => (%s) } : inner(url, o))(w.env.fetch);
  await box.children[box.children.length - 1].listeners.click();
  out({ before, after: %s });
})();
""" % (json.dumps(first), _texts(), json.dumps(after), _texts()))
    assert got["before"][-1] == "Disconnect Raken"
    assert got["after"] == texts


@pytest.mark.parametrize("public, tip", [
    ({"state": "not_provisioned", "message": "made-up not-provisioned line"},
     "made-up not-provisioned line Press Connect the MCP fallback to read Raken through its MCP "
     "instead."),
    ({"state": "not_connected", "message": "Raken is not connected."}, "Raken is not connected."),
    ({"state": "connected", "error": "made-up read failure", "signed_in_as": "Pat Example"},
     "Raken is connected. made-up read failure The MCP fallback is signed in."),
])
def test_connect_rakens_tooltip_is_always_the_public_apis_own(public, tip):
    """Never the MCP's line: with the MCP signed in, a red or white Connect Raken still says why."""
    body = dict(public, configured=True, mcp=MCP_CONNECTED_FULL)
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 200,
    body: %s } } });
  const box = await R.boot(w.env);
  out(%s);
})();
""" % (json.dumps(body), _buttons()))
    assert got[0]["tip"] == tip
    assert got[1]["tip"].startswith("Signed in to Raken as Pat Example."), "the MCP's line is its own"


def test_a_later_status_repaints_both_buttons_and_a_failed_one_leaves_them_as_they_were():
    """A status that cannot be read says so on the line; it does not turn a button white, since
    white means never connected and the state is only unknown."""
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, confirm: true, responses: {
    "GET /api/raken/status": { status: 200, body: %s },
    "POST /api/raken/disconnect": { status: 200, body: { ok: true } } } });
  const box = await R.boot(w.env);
  const first = %s;
  let next = { ok: true, status: 200, json: async () => (%s) };
  w.env.fetch = ((inner) => async (url, o) => url === "/api/raken/status" ? next : inner(url, o))(w.env.fetch);
  await box.children[box.children.length - 1].listeners.click();
  const second = %s;
  next = { ok: false, status: 503, json: async () => ({ detail: "made-up status failure" }) };
  await box.children[box.children.length - 1].listeners.click();
  out({ first, second, third: %s, line: box.children[0].textContent, hidden: box.children[0].hidden });
})();
""" % (json.dumps(dict(CONNECTED, mcp=MCP_CONNECTED_FULL)), _buttons(),
       json.dumps({"ok": True, "configured": True, "state": "expired", "message": "made-up expired",
                   "mcp": {"configured": True, "state": "expired"}}),
       _buttons(), _buttons()))
    assert [b["cls"] for b in got["first"]] == ["btn raken-on", "btn raken-on", "btn"]
    assert [b["cls"] for b in got["second"]] == ["btn raken-off", "btn raken-off", "btn"]
    assert got["second"][0]["aria"] == "Connect Raken, connection lost"
    assert got["third"] == got["second"], "an unreadable status changes no button"
    assert got["line"] == "made-up status failure" and got["hidden"] is False


def test_before_the_status_answers_the_button_claims_no_state():
    got = run("""
(async () => {
  const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 500,
    body: { detail: "made-up" } } } });
  const box = await R.boot(w.env);
  out(%s);
})();
""" % _buttons())
    assert got == [{"label": "Connect Raken", "cls": "btn", "tip": "", "aria": "Connect Raken"}]


def test_a_coloured_button_still_looks_disabled_while_its_click_is_handled():
    html = (FRONTEND / "project-calendar.html").read_text(encoding="utf-8")
    assert ".btn.raken-on:disabled" in html and ".btn.raken-off:disabled" in html
    assert ".btn.raken-on:hover:not(:disabled)" in html and ".btn.raken-off:hover:not(:disabled)" in html


def test_connected_the_buttons_say_so_with_a_check():
    """Green with "Raken Connected" while connected (Hanz, 2026-12-11), not "Connect Raken";
    the fallback's green button likewise. A dropped or never-made connection keeps the action."""
    got = run("""
(async () => {
  const results = [];
  for (const body of [%s, { configured: true, state: "expired", message: "x",
                            mcp: { configured: true, state: "connected" } },
                      { configured: true, state: "not_connected", message: "y" }]) {
    const w = world({ user: { role: "admin" }, responses: { "GET /api/raken/status": { status: 200, body } } });
    const box = await R.boot(w.env);
    results.push(%s);
  }
  out(results);
})();
""" % (json.dumps(dict(CONNECTED, mcp={"configured": True, "state": "connected"})), _buttons()))
    on, off, never = got
    assert (on[0]["label"], on[0]["cls"], on[0]["aria"]) == ("Raken Connected", "btn raken-on", "Raken Connected")
    assert (on[1]["label"], on[1]["aria"]) == ("MCP fallback connected", "MCP fallback connected")
    assert (off[0]["label"], off[0]["aria"]) == ("Connect Raken", "Connect Raken, connection lost")
    assert off[1]["label"] == "MCP fallback connected"
    assert (never[0]["label"], never[0]["aria"]) == ("Connect Raken", "Connect Raken, not connected")
    html = (FRONTEND / "project-calendar.html").read_text(encoding="utf-8")
    rule = html[html.index(".btn.raken-on::before"):]
    rule = rule[:rule.index("}")]
    icons = (FRONTEND / "js" / "icons.js").read_text(encoding="utf-8")
    check = icons[icons.index("check: '"):].split("d=\"", 1)[1].split("\"", 1)[0]
    assert "d='%s'" % check in rule and "mask" in rule and "currentColor" in rule

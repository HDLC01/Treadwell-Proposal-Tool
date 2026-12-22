"""The Foreman directory on the Notification Sending page (#978), in a real Chromium.

The live app serves the page; /api/bell/foremen and the portal's rosters are answered inside the
test's browser context, so what is checked is the page: an admin sees the card and can add, change
and remove a Foreman, a member with no admin role never sees it, a name holding markup is shown as
text, nothing the strict CSP refuses is used (no inline style attribute), and every control is at
least 44px tall on a phone. The server's half is test_bell_over_budget.py.

PUBLIC REPO: every Foreman and person below is made up.
"""
import json
import os
import urllib.parse

import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app

ADMIN = "hanz.admin@example.com"
MEMBER = "pat.member@example.com"
PAGE = "/notifications.html"
SHOTS = os.environ.get("TW_E2E_SHOTS")       # a folder to keep screenshots in, when set
CSP = ("default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline'; "
       "style-src-attr 'none'; img-src 'self' data: blob:; connect-src 'self'")
WATCH = r"""
(function () {
  window.__csp = [];
  document.addEventListener("securitypolicyviolation", function (e) {
    var t = e.target, inCard = false;
    while (t && t.nodeType === 1) { if (t.id === "fd-card") { inCard = true; break; } t = t.parentNode; }
    window.__csp.push({ directive: e.violatedDirective, inCard: inCard });
  }, true);
})();
"""
PAY = '<img src=x onerror="window.__ran=1">'


class FakeDirectory:
    def __init__(self, foremen=()):
        self.foremen = [dict(f) for f in foremen]
        self.sent = []
        self.gets = 0

    def handle(self, route):
        req = route.request
        url = urllib.parse.urlsplit(req.url)
        if req.method == "PUT":
            body = json.loads(req.post_data or "{}")
            self.sent.append(("PUT", dict(body)))
            gone = {body["name"].lower(), body.pop("replaces", "").lower()}
            self.foremen = [f for f in self.foremen if f["name"].lower() not in gone]
            self.foremen.append(body)
            return _json(route, {"ok": True, "foreman": body})
        if req.method == "DELETE":
            name = urllib.parse.parse_qs(url.query).get("name", [""])[0]
            self.sent.append(("DELETE", name))
            self.foremen = [f for f in self.foremen if f["name"] != name]
            return _json(route, {"ok": True, "found": True})
        self.gets += 1
        return _json(route, {"ok": True, "set_up": True,
                             "foremen": sorted(self.foremen, key=lambda f: f["name"].lower())})


def _json(route, body):
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


@pytest.fixture(scope="module")
def env():
    with live_app({ADMIN: "admin", MEMBER: "user"}) as base, browser() as b:
        yield base, b


@pytest.fixture
def opened(env):
    base, b = env
    made = []

    def _open(email=ADMIN, viewport=DESKTOP, foremen=()):
        p = Page(b, base, viewport, email=email)
        made.append(p)
        p.ctx.add_init_script(WATCH)
        fake = FakeDirectory(foremen)
        pg = p.page

        def document(route):
            got = route.fetch()
            headers = dict(got.headers)
            headers["content-security-policy"] = CSP
            route.fulfill(response=got, headers=headers)
        pg.route("**/notifications.html*", document)
        pg.route("**/api/bell/foremen**", fake.handle)
        pg.route("**/api/bell/roles", lambda r: _json(r, {"ok": True, "set_up": True, "roles": [
            {"role": "company_owner", "label": "Company owner", "emails": []}]}))
        pg.route("**/api/portal/notify-recipients", lambda r: _json(r, {"ok": True, "recipients": [],
                                                                         "steps": []}))
        pg.route("**/api/portal/pipeline", lambda r: _json(r, {"ok": True, "proposals": []}))
        pg.route("**/api/portal/notify-overrides-all", lambda r: _json(r, {"ok": True, "overrides": []}))
        pg.goto(base + PAGE)
        pg.wait_for_selector("#br-list .br-row", timeout=15000)
        return p, fake

    yield _open
    for p in made:
        p.close()


JUAN = {"name": "Juan Ortiz", "email": "juan@example.test", "has_sign_in": False,
        "other_spellings": ["Juan O."]}


def _shot(pg, name):
    if SHOTS:
        pg.locator("#fd-card").screenshot(path=os.path.join(SHOTS, name))


def test_an_admin_sees_the_directory_and_adds_a_foreman(opened):
    p, fake = opened(foremen=[JUAN])
    pg = p.page
    pg.wait_for_selector("#fd-list .fd-row")
    assert "email only: emailed at once" in pg.inner_text("#fd-list")
    pg.fill("#fd-name", "  Ana   Ruiz ")
    pg.fill("#fd-email", "Ana@Example.test")
    pg.fill("#fd-other", "A. Ruiz, Ana R")
    pg.check("#fd-signin")
    pg.click("#fd-save")
    pg.wait_for_function("() => document.querySelectorAll('#fd-list .fd-row').length === 2")
    assert fake.sent[-1] == ("PUT", {"name": "Ana Ruiz", "email": "ana@example.test",
                                     "other_spellings": ["A. Ruiz", "Ana R"], "has_sign_in": True})
    assert pg.input_value("#fd-name") == "", "the form is cleared after a save"
    assert pg.inner_text("#fd-alert").strip() == "Saved."
    _shot(pg, "foreman-directory-desktop.png")
    # The page's older cards still set inline styles (the strict CSP here refuses them, prod's does
    # not); the card's own are checked in test_no_inline_style_and_44px_controls_on_a_phone.
    assert [e for e in p.errors if "Content Security Policy" not in e] == []
    assert pg.evaluate("() => window.__csp.filter(v => v.inCard)") == []


def test_change_fills_the_form_and_remove_takes_the_foreman_off(opened):
    p, fake = opened(foremen=[JUAN])
    pg = p.page
    pg.wait_for_selector("#fd-list .fd-row")
    pg.click(".fd-edit")
    assert pg.input_value("#fd-name") == "Juan Ortiz"
    assert pg.input_value("#fd-other") == "Juan O."
    assert pg.evaluate("() => document.activeElement.id") == "fd-name"
    assert pg.inner_text("#fd-save").strip() == "Save changes"
    assert pg.locator("#fd-cancel").is_visible()
    # Cancel leaves the Foreman as they were and the form back to adding one.
    pg.click("#fd-cancel")
    assert pg.input_value("#fd-name") == "" and not pg.locator("#fd-cancel").is_visible()
    assert pg.inner_text("#fd-save").strip() == "Save Foreman"
    # Remove asks first: saying no keeps the Foreman.
    asked = []
    pg.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    pg.click(".fd-remove")
    assert asked and "Juan Ortiz" in asked[0]
    assert fake.sent == [] and pg.locator("#fd-list .fd-row").count() == 1
    pg.once("dialog", lambda d: d.accept())
    pg.click(".fd-remove")
    pg.wait_for_selector("#fd-list .fd-empty")
    assert fake.sent == [("DELETE", "Juan Ortiz")]


def test_change_fixes_a_misspelt_name_in_place(opened):
    p, fake = opened(foremen=[dict(JUAN, name="Jaun Ortiz")])
    pg = p.page
    pg.wait_for_selector("#fd-list .fd-row")
    pg.click(".fd-edit")
    pg.fill("#fd-name", "Juan Ortiz")
    pg.click("#fd-save")
    pg.wait_for_function("() => document.querySelector('#fd-list .fd-name')"
                         " && document.querySelector('#fd-list .fd-name').textContent === 'Juan Ortiz'")
    assert fake.sent[-1][1]["replaces"] == "Jaun Ortiz"
    assert pg.locator("#fd-list .fd-row").count() == 1, "the misspelt one is gone, not kept"
    assert pg.inner_text("#fd-save").strip() == "Save Foreman", "back to adding after the save"


def test_a_member_never_sees_the_directory(opened):
    p, fake = opened(email=MEMBER, foremen=[JUAN])
    pg = p.page
    assert pg.locator("#fd-card").count() == 0
    assert (fake.gets, fake.sent) == (0, []), "the page never asks for the list"


def test_a_name_holding_markup_is_shown_as_text(opened):
    p, _fake = opened(foremen=[dict(JUAN, name="Ana " + PAY, other_spellings=[PAY])])
    pg = p.page
    pg.wait_for_selector("#fd-list .fd-row")
    assert PAY in pg.inner_text("#fd-list")
    assert pg.locator("#fd-card img").count() == 0
    assert pg.evaluate("() => window.__ran") is None


def test_no_inline_style_and_44px_controls_on_a_phone(opened):
    p, _fake = opened(viewport=PHONE, foremen=[JUAN])
    pg = p.page
    pg.wait_for_selector("#fd-list .fd-row")
    assert pg.evaluate("() => window.__csp.filter(v => v.inCard)") == []
    assert pg.locator("#fd-card [style]").count() == 0
    pg.click(".fd-edit")                       # Change mode: its Cancel button is shown too
    small = pg.evaluate("""() => [...document.querySelectorAll(
        '#fd-card button, #fd-card input[type=text], #fd-card input[type=email], #fd-card .fd-check')]
        .map(el => [el.id || el.className, el.getBoundingClientRect().height])
        .filter(x => x[1] < 44)""")
    assert small == []
    width = pg.evaluate("() => document.getElementById('fd-card').scrollWidth <= "
                        "document.getElementById('fd-card').clientWidth + 1")
    assert width, "nothing runs off the side of a phone"
    _shot(pg, "foreman-directory-phone.png")


def test_the_form_is_reached_by_keyboard(opened):
    p, fake = opened(foremen=[])
    pg = p.page
    pg.wait_for_selector("#fd-list .fd-empty")
    pg.focus("#fd-name")
    pg.keyboard.type("Mateo Vega")
    pg.keyboard.press("Tab")
    assert pg.evaluate("() => document.activeElement.id") == "fd-email"
    pg.keyboard.type("mateo@example.test")
    pg.focus("#fd-save")
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#fd-list .fd-row")
    assert fake.sent[0][1]["name"] == "Mateo Vega"

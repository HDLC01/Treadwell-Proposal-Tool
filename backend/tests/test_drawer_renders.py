"""The CRM project drawer RENDERS, and the customer's portal token is not in it anywhere.

WHAT HANZ ASKED FOR, 2026-08-13, with a screenshot of the drawer on a sent project:

    "Improve this Container for better UI UX remove the URL for active projects. Redesign using
    claude design."

The URL is the named part, and it was the worst part: `dsec-customer` printed
`https://portal.wetreadwell.com/p/<60-character token>` in full, underlined, wrapped over two
lines, directly under the customer's email address. Nobody reads a token. It pushed the identity
it belongs to out of the way, and `a.link { word-break:break-all }` existed for that one element.

AND THEN, 2026-08-26: "Remove the Copy the link and oipen custo9mers view". The two controls that
replaced the printed URL are gone as well, so the token no longer exists in this drawer in any
form — not as text, not as an href, not on the clipboard. Several assertions below were written
against those controls and now assert their absence instead; each one says which. The token count
went from "exactly one, in the href" to zero, which is the strongest form of the original ask.

WHY THIS FILE EXECUTES THE PANEL INSTEAD OF GREPPING IT.

On 2026-08-12 the board went down on production with `ReferenceError: STAGE_CREATED is not
defined` while every test was green, because every test asserted the source TEXT of the renderer
and none had ever run it. The drawer is the biggest block of markup in this app — five tab
panels, eight cards, a chat thread, about thirty ids a handler binds to — and until now nothing
executed a line of it. So the harness lifts the real renderDetail out of the real portal.js, binds
only the names the page itself binds, and renders four payloads shaped like production's. An
identifier the page uses without importing is an immediate ReferenceError; a card that stops
rendering shows up as a missing id in the wiring; a template that assumes a field prints the word
"undefined" and gets caught.

WHAT IT CANNOT TELL YOU. The stub answers `querySelector` out of the markup the code just wrote,
so this proves what was rendered and what was wired. It says nothing about layout or the cascade
— for those the CSS checks at the bottom assert that every class the panel emits has a rule
somewhere, which is the failure that actually happens (a renamed class rendering as bare text).
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "drawer-render-harness.js"
PORTAL_HTML = (FRONTEND / "portal.html").read_text(encoding="utf-8")


def _css(path: pathlib.Path = None) -> str:
    """A stylesheet with its comments stripped.

    Not optional politeness: this page's CSS explains a change by quoting the declaration it
    replaced — the .dtabs rule contains the words `grid-template-columns:repeat(6,1fr)` inside a
    comment saying why that is gone — so a raw grep matches the prose and passes for the wrong
    reason. It did, once, while writing these tests. Same hazard `_code()` guards against in
    test_active_projects_board.py.
    """
    src = (path or (FRONTEND / "portal.html")).read_text(encoding="utf-8")
    # Both markers, because auth.js mentions <style> while building its element and has no closing
    # tag to find. A JS file is taken whole; only a page gets narrowed to its stylesheet.
    if "<style>" in src and "</style>" in src:
        src = src[src.index("<style>"):src.index("</style>")]
    return re.sub(r"/\*.*?\*/", "", src, flags=re.S)


CSS = _css()

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

# The token in the harness's fixture URL. Kept here so the assertions can name the exact string
# that must not appear, rather than looking for "http" and hoping.
# SYNTHETIC, and it says so. This was a token that really existed in portal_proposals until
# 2026-08-27 -- one of Hanz's own proposals, but a live bearer credential nonetheless, sitting in
# a PUBLIC repository next to the real host. Anyone reading these tests could have opened that
# proposal's pricing and its approval button without logging in. A fixture that looks real is one
# nobody questions, so this one cannot be mistaken for one.
TOKEN = "NOT-A-REAL-TOKEN-0000000000000000"
PORTAL_URL = "https://portal.wetreadwell.com/p/" + TOKEN

SCENARIOS = ["approved", "submitted", "sent", "bare"]
# The fixtures whose PAYLOAD carries a real portal url. The drawer no longer renders a control for
# it on any of them (2026-08-26); the split still matters because these are the three that could
# leak the token if one ever came back, and `bare`'s url is a javascript: string instead.
WITH_LINK = ["approved", "submitted", "sent"]


@pytest.fixture(scope="module")
def out():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    # encoding="utf-8" explicitly: this box's locale is cp1252 and the panel is full of ·, ↗ and
    # •••• — bare text=True decodes those into mojibake or blows up outright.
    proc = subprocess.run(["node", str(HARNESS), str(FRONTEND)],
                          capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert proc.returncode == 0, (
        "the harness itself failed — read this before assuming a product bug:\n" + proc.stderr)
    return json.loads(proc.stdout.strip().splitlines()[-1])


def text_of(html: str) -> str:
    """The markup with every tag removed: what a human actually reads on screen."""
    return re.sub(r"<[^>]*>", " ", html)


def attrs_named(html: str, name: str) -> list:
    return re.findall(name + r'="([^"]*)"', html)


def panel(html: str, key: str) -> str:
    """One tab panel out of the drawer's markup."""
    i = html.index('id="dpanel-%s"' % key)
    j = html.find('class="dpanel"', i)
    return html[i:j if j != -1 else len(html)]


# ── it renders at all ────────────────────────────────────────────────────────
@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_the_drawer_renders_without_throwing(out, name):
    """THE test. Four payloads — approved, deposit submitted with two recipients, sent and
    unapproved, and one stripped to almost nothing — executed. An unbound identifier anywhere in
    the render path lands here as a ReferenceError naming itself, which is the failure that took
    this board down on 2026-08-12 with every source assertion passing."""
    assert name not in out["errors"], out["errors"].get(name)
    assert out["scenarios"][name]["paints"] == 1, (
        "the drawer painted %s times for one render" % out["scenarios"][name]["paints"])


@needs_node
def test_every_name_the_drawer_takes_off_crm_core_really_exists(out):
    """The reverse direction of the 2026-08-12 outage: renaming an export in crm-core must fail
    here rather than in a browser. The harness raises while building its scope if portal.js asks
    for something crm-core lacks, so reaching this assertion at all is most of the proof —
    `cardTotal` is named because the drawer's head money is a new caller of it."""
    assert "cardTotal" in out["imported"], out["imported"]
    assert len(out["imported"]) >= 10, out["imported"]


@needs_node
def test_the_harness_covers_every_tab_the_drawer_has(out):
    """If somebody adds a sixth tab, these assertions have to walk it too. SEC_TABS is read out of
    the running module rather than counted here, so this cannot silently stop covering a tab."""
    # SET first, because the job of this assertion is to notice a tab arriving or leaving, and
    # comparing a list makes it fail for a mere reorder as well - which is what happened when chat
    # moved to the front on 2026-08-21 and told us nothing about coverage.
    assert set(out["tabs"]) == {"proposal", "deposit", "contacts", "chat", "followup"}, out["tabs"]
    # And the order IS a decision now, so it gets its own assertion with its own reason. Hanz:
    # "move that tab to the leftmost ... so its just intuittive to always look there". The eye
    # lands on the first tab, and the conversation is what a rep needs most often.
    assert out["tabs"][0] == "chat", (
        "chat is no longer the first tab: %r" % (out["tabs"],))


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_no_raw_template_token_reaches_the_panel(out, name):
    """A `${…}` in the output means a template literal was built as a plain string somewhere."""
    assert "${" not in out["scenarios"][name]["html"]


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_the_word_undefined_never_reaches_the_panel(out, name):
    """The `bare` fixture carries almost no fields on purpose. A template that assumes one prints
    the literal "undefined" to a rep rather than throwing, so nothing catches it except looking."""
    assert "undefined" not in out["scenarios"][name]["html"], (
        "the %s drawer printed \"undefined\" — a payload is missing a field a template assumes"
        % name)


# ── the URL, which is what he asked for ──────────────────────────────────────
@needs_node
@pytest.mark.parametrize("name", WITH_LINK)
def test_the_customer_token_is_never_printed_as_text(out, name):
    """The 2026-08-13 ask, asserted the strict way: strip every tag and the token must not
    survive anywhere in what a human reads.

    Kept as its own assertion after the controls went, because it fails with a different sentence
    than the count below and names a different mutation: printing the URL as a LABEL somewhere in
    the card, or "shortening" it to `…/p/gZ3liSu…`, which is still a token and still unreadable."""
    html = out["scenarios"][name]["html"]
    body = text_of(html)
    assert TOKEN not in body, "the customer's portal token is printed as text in the %s drawer" % name
    # Not a truncated one either — six characters of it is enough to prove a fragment leaked.
    assert TOKEN[:8] not in body


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_the_customer_token_reaches_the_drawer_nowhere_at_all(out, name):
    """ZERO occurrences. Not one in an href, which is what this asserted until 2026-08-26.

    That URL is a bearer credential with a friendly face: it opens the customer's proposal, their
    pricing and their approval button to anybody holding it, with no further sign-in. So the safe
    number of copies of it in a staff page is not "one, in the right place" — it is none, and the
    same link came off the Files page earlier the same day for exactly this reason.

    Every scenario, not just the three with a portal url, because "which fixtures have one" is a
    fact about the fixtures and this is a claim about the renderer.

    Mutations this kills, all of which the old one-copy version allowed: an anchor whose href is
    the link; a data attribute stashing it for a copy button; a title or aria-label that a browser
    prints on hover or reads aloud to a screen reader; an aria-describedby pointing at a node
    holding it; an alt text. The attribute sweep is kept as its own loop rather than trusted to
    the count, so a failure names WHICH attribute leaked."""
    html = out["scenarios"][name]["html"]
    assert html.count(TOKEN) == 0, (
        "the token appears %d times in the %s drawer; it must not be there at all, in any "
        "attribute or any text node" % (html.count(TOKEN), name))
    # Not a fragment of it either. Eight characters is enough to prove one leaked.
    assert TOKEN[:8] not in html, "a fragment of the customer's token is in the %s drawer" % name
    for attr in ("title", "aria-label", "aria-describedby", "alt", "href", "data-url"):
        assert not any(TOKEN[:8] in v for v in attrs_named(html, attr)), (
            "the token is in a %s in the %s drawer" % (attr, name))


@needs_node
@pytest.mark.parametrize("name", WITH_LINK)
def test_the_customer_view_is_not_reachable_from_the_drawer_at_all(out, name):
    """This used to assert the opposite, and the thing it protected no longer exists.

    Until 2026-08-26 the card carried a real <a data-portal-link target=_blank rel=noopener> so a
    rep could open the customer's own view, and this test pinned all three attributes. Hanz asked
    for both that anchor and the copy button to go, so what is worth pinning now is that neither
    grew back: the customer's view is reached by asking the customer, and the drawer holds no
    credential for it.

    Asserted on the three fixtures that DO carry a portal url, because a fixture without one
    cannot render a link whatever the code says, and would pass this for the wrong reason."""
    html = out["scenarios"][name]["html"]
    assert "data-portal-link" not in html, (
        "the anchor to the customer's view is back in the %s drawer" % name)
    assert "data-copy-portal" not in html and 'id="cust-copy"' not in html, (
        "the copy-the-link button is back in the %s drawer" % name)
    assert "Open the customer" not in text_of(html), (
        "the %s drawer offers to open the customer's view again" % name)
    assert PORTAL_URL not in html


@needs_node
def test_a_proposal_with_no_usable_customer_link_says_so(out):
    """The dead-control half of this is now moot — there are no controls — but the sentence still
    earns its place, and it is the reason the card still looks at p.url at all.

    A project the portal has no link for is a project the customer cannot open, and that is worth
    telling the rep who is looking at the card wondering why the customer has gone quiet. `bare`'s
    url is `javascript:alert(document.cookie)`, which is not a link a customer has, so it takes
    this branch too."""
    html = out["scenarios"]["bare"]["html"]
    assert "no customer link yet" in html
    for name in WITH_LINK:
        assert "no customer link yet" not in out["scenarios"][name]["html"], (
            "the %s drawer claims there is no customer link, and its fixture has one" % name)


@needs_node
def test_a_javascript_url_never_reaches_the_markup(out):
    """`bare`'s fixture url is `javascript:alert(document.cookie)`, and this test is why the scheme
    check outlived the href it was written for.

    It used to guard an attribute: esc() makes a value safe INSIDE an attribute and says nothing
    about the scheme, so without the check that string became an href and a staff click ran it
    against a page holding a bearer token. Nothing writes an href from p.url any more, so the check
    now only decides whether the card says "no customer link yet". The assertion stays because the
    failure it names is unchanged — a url out of the payload appearing anywhere in staff markup —
    and a future card that starts printing p.url again would land here first."""
    for name in SCENARIOS:
        html = out["scenarios"][name]["html"]
        assert "javascript:" not in html, (
            "the %s drawer put a javascript: URL in the markup" % name)
    # And no href in the drawer comes out of a payload at all now: every one is a route this app
    # owns, so a bare path is correct and an absolute portal URL would be the regression.
    for name in SCENARIOS:
        for href in attrs_named(out["scenarios"][name]["html"], "href"):
            assert "portal.wetreadwell.com" not in href, href


# ── the wiring, and the cards ────────────────────────────────────────────────
# Ids the panel deliberately does not always render, with the state that decides. wireFollowup
# and applySecPanel both look these up unconditionally and guard on the result, which is correct
# — what must not happen is a NEW name joining this list by accident.
CONDITIONAL_IDS = {
    "dsec-recipients": "only rendered for two or more recipients",
    "dsec-approved": "only rendered once somebody has approved",
    # Closed lost OR on hold since 2026-08-21: a held bid needs the way out too, and it is not lost.
    # test_sent_hold.py is where that second state is rendered and pressed.
    "fu-reopen": "only rendered on a closed-lost or held proposal",
    "fu-delay": "not rendered on a closed-lost proposal",
    "fu-lost": "not rendered on a closed-lost proposal",
    "fu-add-contact": "only rendered when the portal knows a recipient",
    "fu-add-contact-btn": "only rendered when the portal knows a recipient",
    # The not-sent panel's own pair, same shape as fu-lost/fu-reopen above: exactly one of
    # the two renders, and wireNotSentLost looks up both and guards on the result.
    "ns-reopen": "only rendered on a bid already closed lost",
    "ns-lost": "not rendered on a bid already closed lost",
    # The by-hand Won control (2026-08-19), in BOTH drawers — one wireWon serves them, and
    # wonControlHtml renders at most one of these three: the mark, the undo, or on a closed-lost
    # project (and on one won by the deposit landing) nothing at all.
    "won-mark": "not rendered once the project is won, or when it is closed lost",
    "won-undo": "only rendered on a project somebody marked won by hand",
    "won-note": "rendered with either button, so absent when neither is offered",
    # The hand-off pair (2026-08-28), wired by the same wireWon and rendered by the same
    # wonControlHtml, which is why they land in this dict rather than a new one. Winning a job
    # stopped taking its card off the board on that date, so a second human press does it, and
    # wonControlHtml grew from three states to five. Exactly one of these two is ever on screen.
    #
    # NOT A RELAXATION: the mark is pinned positively below on every won state this harness paints
    # — just marked (test_the_panel_repaints_into_the_won_state_with_an_undo), marked by somebody
    # else (test_a_project_somebody_else_marked_…), and won by the deposit landing
    # (test_a_project_won_by_the_deposit_landing_…) — and asserted ABSENT on all four states that
    # must not offer it (test_both_drawers_offer_the_mark, test_undoing_it_clears_the_mark_…,
    # test_a_closed_lost_project_is_offered_nothing). The undo has no fixture here, because nothing
    # this harness paints is handed off; it is pressed in test_handed_off_tab.py, which owns that
    # state, so allowlisting it here leaves it covered rather than untested.
    "handoff-mark": "only rendered on a won project nobody has handed off yet",
    "handoff-undo": "only rendered on a project already handed to operations",
    # Remind mode (2026-10-23). The task card exists only while the portal has a follow-up waiting
    # on a human, and wireFollowup looks it up first and wires nothing else of it when it is absent;
    # its own ids are pressed in test_followup_task_drawer.py, which renders one. The schedule is
    # left off a closed-lost proposal, where nothing is being scheduled.
    "fu-task": "only rendered while a follow-up task is waiting on a human",
    "fu-sched": "not rendered on a closed-lost proposal",
    # Scope groups (2026-10-25): the "Decide the other scopes" card, rendered only for that task in
    # place of fu-task. Its own ids are pressed in test_group_followup_ui.py.
    "fu-decide": "only rendered while a scope group's decision task is waiting on a human",
    # Plan step 7 (2026-10-27): "Proposals of this project" renders only on a project with two or
    # more proposals, and applySecPanel's loop over ALL_SEC_CARDS skips a card it cannot find. NOT A
    # RELAXATION: test_scope_board_ui.py pins it present AND eligible on every grouped drawer it
    # paints, and absent AND ineligible on a project of one.
    "dsec-scope": "only rendered on a project with two or more proposals",
}

# The NOT-SENT paint's own additions, kept out of the dict above on purpose. On a sent drawer
# #thread is always rendered and must stay mandatory, so relaxing it for everybody to fix an unsent
# lookup would have retired a real check: the chat panel could stop rendering its thread on every
# sent project and the strict pass would have nothing to say about it.
NOT_SENT_CONDITIONAL_IDS = {
    # The chat scroll (2026-08-20). applySecPanel's chat branch reaches for #thread to restore the
    # scroll position, and it runs on this panel too because the tab strip is the same one. There is
    # no conversation until somebody sends the proposal, and the lookup is written for exactly that
    # (`const t = $("thread"); if (!t) return;`), so it is a guarded read and not a handler bound to
    # nothing.
    "thread": "no conversation exists on a bid nobody has sent",
}


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_every_id_the_wiring_reaches_for_was_rendered_by_that_paint(out, name):
    """A handler bound to an id nobody rendered is a control that silently does nothing. Two
    versions of that bug have shipped from this file, and both were found by grep — which cannot
    see a lookup inside a conditional branch. This sees the real lookups from the real render.

    The allowlist is the point: anything else missing is a genuine mismatch. `rev-list` joining it
    would mean the Sent versions list stopped rendering while loadRevisions still paints into it,
    which is how a whole card goes silently nowhere. (It used to say `cust-copy-say` here; that
    element and the handler that wrote to it were removed on 2026-08-26.)"""
    missing = set(out["scenarios"][name]["missing"])
    unexpected = missing - set(CONDITIONAL_IDS)
    assert not unexpected, (
        "the %s drawer wires ids it never rendered: %s" % (name, sorted(unexpected)))


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_every_card_marked_eligible_actually_exists(out, name):
    """SEC_ELIGIBLE says which cards apply; SEC_TABS says which tab shows them. A card in one and
    not the other renders an empty panel, and the portal has shipped that twice. Executed, so it
    covers the eligibility calls as the payload actually drives them."""
    s = out["scenarios"][name]
    for sec in s["eligible"]:
        assert 'id="%s"' % sec in s["html"], (
            "%s is marked eligible on the %s drawer but nothing renders it" % (sec, name))


@needs_node
def test_the_two_conditional_cards_appear_exactly_when_they_should(out):
    """The other direction: eligibility must track the payload, not be hardcoded on. Recipients is
    for two or more contacts; Approved needs an approval."""
    assert "dsec-recipients" in out["scenarios"]["submitted"]["eligible"], (
        "the two-recipient payload did not get the Recipients card")
    for one in ("approved", "sent", "bare"):
        assert "dsec-recipients" not in out["scenarios"][one]["eligible"]
    assert "dsec-approved" in out["scenarios"]["approved"]["eligible"]
    for none in ("sent", "bare"):
        assert "dsec-approved" not in out["scenarios"][none]["eligible"]


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_open_the_files_is_read_before_sent_versions(out, name):
    """Hanz, 2026-08-26: "Move 'Open Files' above the revisions please".

    The first positional assertion this file has ever made about the Proposal panel, and it is
    here because every other card assertion in it is set-based: `test_every_card_marked_eligible`
    and the SEC_TABS coverage test both compare sets, so the two cards could swap back tomorrow
    and the whole suite would stay green. Order is a decision somebody made out loud, which makes
    it a claim, not a detail.

    Both halves, because a card is registered in two places and only one of them is what a rep
    sees: the panel MARKUP is the order on screen, and the SEC_TABS array documents itself as "the
    order the cards are read in". Letting those disagree is how this file's own comments say the
    drawer has broken twice."""
    body = panel(out["scenarios"][name]["html"], "proposal")
    files, revs = body.index('id="dsec-files"'), body.index('id="dsec-revisions"')
    assert files < revs, (
        "Sent versions is above Open the files in the %s drawer; the paperwork goes first" % name)
    order = out["secMap"]["proposal"]
    assert order.index("dsec-files") < order.index("dsec-revisions"), order
    # Delete stays last in both, which is the other placement decision recorded in that array.
    assert order[-1] == "dsec-delete", order
    # The harness signs in as an admin, so every scenario renders it. Asserted rather than
    # assumed: for a non-admin the card is absent by design, and a silent -1 from find() would
    # read as "it is above Sent versions" instead of "it was never rendered".
    delete = body.find('id="dsec-delete"')
    assert delete != -1, "the %s drawer rendered no delete section to place" % name
    assert delete > revs, "the delete section is no longer the last card on the Proposal tab"


# ── the tab strip ────────────────────────────────────────────────────────────
@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_each_tab_shows_its_own_cards_and_hides_the_rest(out, name):
    """applySecPanel is the ONLY thing allowed to touch visibility, and this is the claim that
    makes it worth the rule: switching tab shows exactly the eligible cards of THAT tab and
    nothing from any other. Run per tab, per payload, off the classList the real function toggled.

    Asserted as set EQUALITY, and that is the whole strength of it. The first version of this test
    only checked that every visible card was eligible, and a mutation dropping the SEC_TABS
    membership test — `toggle("hidden", !SEC_ELIGIBLE.has(id))`, which puts the chat thread, the
    deposit buttons and the follow-up log on the Proposal tab all at once — sailed through it,
    because every one of those cards is perfectly eligible. Equality is what notices."""
    s = out["scenarios"][name]
    eligible = set(s["eligible"])
    for sec, state in s["tabs"].items():
        assert state["panels"] == [sec], (
            "the %s tab shows panels %s" % (sec, state["panels"]))
        expect = set(out["secMap"][sec]) & eligible
        assert set(state["shown"]) == expect, (
            "the %s tab of the %s drawer shows %s; it should show exactly %s"
            % (sec, name, sorted(state["shown"]), sorted(expect)))
        assert state["shown"], "the %s tab of the %s drawer shows nothing at all" % (sec, name)


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_every_card_is_nested_in_the_panel_its_tab_claims(out, name):
    """SEC_TABS must agree with where the markup actually PUTS each card.

    The test above cannot see this, and an adversarial review proved it: `expect` is derived from
    SEC_TABS, the same map applySecPanel consults, so both sides of that equality move together.
    Moving "dsec-approved" from the proposal list to the contacts list left all 92 tests green
    while the approval vanished from the drawer entirely, and swapping the proposal and deposit
    lists left the Deposit tab completely blank — no amount, no buttons — also green.

    It is blank rather than misplaced because cards are NESTED inside their panel div, and
    `.hidden` applies through a hidden ancestor: a wrong entry un-hides a card inside a hidden
    panel and hides it inside the visible one. That nesting is the independent source of truth, so
    this reads the mapping out of the markup and compares it with SEC_TABS. The portal has shipped
    an empty panel twice.
    """
    html = out["scenarios"][name]["html"]
    # Slice each panel's own markup: from its own div to the next panel's (or the end).
    starts = [(m.start(), m.group(1)) for m in re.finditer(r'<div class="dpanel" id="dpanel-(\w+)"', html)]
    assert starts, "no panels rendered at all on the %s drawer" % name
    from_markup = {}
    for i, (pos, sec) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(html)
        from_markup[sec] = set(re.findall(r'id="(dsec-\w+)"', html[pos:end]))

    for sec, ids in out["secMap"].items():
        rendered = from_markup.get(sec, set())
        # Only cards this payload rendered at all — an ineligible card has no markup by design.
        claimed = {i for i in ids if 'id="%s"' % i in html}
        assert claimed == rendered, (
            "SEC_TABS puts %s on the %s tab, but the markup nests %s inside dpanel-%s. A card in "
            "the wrong panel is invisible on every tab, and its own tab renders empty."
            % (sorted(claimed), sec, sorted(rendered), sec))


@needs_node
def test_a_card_that_is_not_eligible_is_hidden_even_though_it_rendered(out):
    """The other half of applySecPanel's condition, which no payload can reach.

    Markup and eligibility are produced together — an ineligible card renders as "" — so every
    fixture agrees with itself, and deleting `SEC_ELIGIBLE.has(id)` from the toggle left the whole
    suite green. The harness therefore drives `setSecEligible` directly, which is the only way to
    make the two halves disagree and see which one the code obeys."""
    e = out["eligibilityHalf"]
    assert e["cardIsInTheMarkup"] and e["wasEligibleBefore"], e
    assert e["hiddenWhenNotEligible"] is True, (
        "a card withdrawn from SEC_ELIGIBLE stayed on screen, so only the SEC_TABS half of the "
        "visibility toggle is doing any work")
    assert e["siblingsStillShown"], (
        "withdrawing one card hid its whole tab, so this proves nothing about eligibility")


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_exactly_one_step_reads_as_selected(out, name):
    """aria-selected is set in the same loop as the class precisely so a screen reader can never
    disagree with what is painted. Two selected steps, or none, is that promise broken."""
    for sec, state in out["scenarios"][name]["tabs"].items():
        assert state["selectedSteps"] == 1, (
            "the %s tab has %s selected steps" % (sec, state["selectedSteps"]))


@needs_node
def test_the_drawer_opens_on_the_tab_that_needs_a_human(out):
    """defaultSection answers "why is this drawer open?". A customer message beats everything, an
    unconfirmed payment comes next, and everything else lands on the conversation. Hanz, 2026-08-20:
    "In the opening of a project, Chat should be the tab thats the first to appear." Executed rather
    than read, because the routing is four conditions over three fields and the wrong order reads
    perfectly well in source.

    Careful reading of the third line: it is now the same answer the fallback gives, so it no longer
    pins the rules ABOVE it. test_drawer_chat_default.py puts each of those against the tab it has to
    beat, which is the only shape that can still fail.

    The last line is the fallback's own exception. `bare` has no messages at all, so Chat would be
    an empty panel and the drawer opens on Proposal instead."""
    assert out["scenarios"]["sent"]["openedOn"] == "chat", "two unread messages did not win"
    assert out["scenarios"]["submitted"]["openedOn"] == "deposit", (
        "money in and unconfirmed did not win")
    assert out["scenarios"]["approved"]["openedOn"] == "chat"
    assert out["scenarios"]["bare"]["openedOn"] == "proposal", (
        "a drawer with nothing in its thread opened on Chat anyway")


# ── the redesign's information design ────────────────────────────────────────
@needs_node
def test_the_head_carries_the_customer_and_the_money(out):
    """New on 2026-08-13. Both facts used to live on the Proposal tab only, so answering "whose
    job is this and what is it worth" while replying on the Chat tab meant a tab change and a tab
    change back."""
    html = out["scenarios"]["approved"]["html"]
    head = html[:html.index('class="dtabs"')]
    assert "HANZ URIEL A DE LA CRUZ" in head, "the head does not say who it is for"
    assert "$22,763" in head, "the head does not say what it is worth"
    assert 'class="dh-amt amt"' in head, (
        "the head's money is not marked as money, so it loses tabular figures")


@needs_node
def test_the_head_calls_it_approved_only_when_somebody_approved_it(out):
    """The portal names the field `approved_total` on every row, sent ones included, so the lazy
    version of this line calls a live bid "Approved" and puts a word on it nobody has earned."""
    approved = out["scenarios"]["approved"]["html"]
    sent = out["scenarios"]["sent"]["html"]
    assert "Approved $22,763" in approved
    assert "Bid $41,250" in sent, "an unapproved proposal's total is not labelled as a bid"
    assert "Approved $" not in sent[:sent.index('class="dtabs"')]


@needs_node
def test_the_approval_is_labelled_facts_rather_than_a_sentence(out):
    """It used to read "HANZ URIEL A DE LA CRUZ on 2026-08-10 — Polish, Epoxy at $22,763.00",
    which buries the money and the date mid-sentence inside a name in capitals. The signed-in
    address stays, because it is the one thing here that can differ from the typed name."""
    card = out["scenarios"]["approved"]["html"]
    card = card[card.index('id="dsec-approved"'):]
    card = card[:card.index('id="dsec-notify"')]
    for key in ("Amount", "What they took", "Date", "Signed by"):
        assert ">%s<" % key in card, "the approval card lost its %s cell" % key
    assert 'class="amt amt-lg">$22,763' in card, "the approved total is not the card's figure"
    assert "signed in as hdlcruz03@gmail.com" in card


@needs_node
def test_the_deposit_says_the_amount_the_reference_and_when_it_went_out(out):
    """One run-on line of middots became three labelled cells. "Match on the statement" is the
    phrasing a bookkeeper uses; `match ref` was ours."""
    card = panel(out["scenarios"]["approved"]["html"], "deposit")
    for key in ("Deposit at 25%", "Match on the statement", "Invoice sent"):
        assert ">%s<" % key in card, "the deposit card lost its %s cell" % key
    assert 'class="amt">$5,690.75' in card
    assert "TW-4821" in card
    # The two actions are what the tab is FOR, so they stay buttons and stay side by side.
    assert 'id="send-deposit-req"' in card and 'id="mark-deposit"' in card


@needs_node
def test_the_contacts_lead_with_the_role(out):
    """"Who do I call about access" is the question this card gets opened for. It was three grey
    paragraphs of "Primary: Dave Smith · dave@x.com · (913) 555-0134"."""
    card = panel(out["scenarios"]["approved"]["html"], "contacts")
    assert card.count('class="ct"') == 2, "the two contacts did not both render"
    assert '<div class="ct-role">Primary</div>' in card
    assert '<div class="ct-role">Accounts payable</div>' in card, (
        "the role label came out raw instead of through ROLE_LABEL")
    assert "(913) 555-0134" in card


@needs_node
def test_an_empty_contacts_card_says_who_has_not_sent_them(out):
    card = panel(out["scenarios"]["sent"]["html"], "contacts")
    assert "customer has not sent" in card


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
@pytest.mark.parametrize("sec", ["proposal", "deposit", "contacts", "followup"])
def test_no_em_dash_in_the_panels_copy(out, name, sec):
    """House rule for UI copy. Chat is excluded and only Chat: the portal writes its own system
    lines as "Heading — detail" and splitSystem splits on exactly that separator, so those dashes
    are inbound data rather than our words."""
    assert "—" not in panel(out["scenarios"][name]["html"], sec), (
        "an em dash reached the %s panel of the %s drawer" % (sec, name))


# ── the poll must stay invisible ─────────────────────────────────────────────
@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_an_identical_repaint_is_skipped(out, name):
    """The 12s drawer poll re-renders this panel. Unguarded, it destroys and rebuilds the thread,
    the tab strip and every card four times a minute, which is the blink Hanz reported on
    2026-08-08 ("Why does this keep blinking?").

    EXECUTED, not read. test_no_blink_live_refresh.py asserts the guard is present in the source;
    this asserts it actually stops the paint — which a signature over the wrong value would pass
    the first check and fail the second."""
    assert out["scenarios"][name]["repaintedOnIdenticalPayload"] is False, (
        "the %s drawer repaints on an unchanged payload" % name)


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_a_changed_payload_still_repaints(out, name):
    """The other half, and the one a too-clever guard breaks: a frozen drawer looks exactly like a
    working one until the customer does something."""
    assert out["scenarios"][name]["repaintedOnChange"] is True, (
        "the %s drawer did not repaint after the payload changed" % name)


@needs_node
def test_the_not_sent_panel_keeps_its_actions_and_its_guard(out):
    """The Created-but-not-sent drawer shares the head, the fact cells and the layout column with
    the real one, so a rep does not re-learn the panel.

    IT NOW CARRIES THE SAME TAB STRIP, which reverses what this test used to assert. The old
    reasoning was that a tab pointing at a deposit which does not exist points at nothing. Hanz,
    2026-08-19: "For those not sent just please have the same set of tabs so that its clear." He is
    right about what the strip is for — it is the shape of a project, and showing one fifth of it
    made this drawer look like a different feature rather than the same project earlier in its
    life. Each tab that has nothing yet says what has to happen first, which is a fact about the
    project rather than an empty box."""
    ns = out["notSent"]
    assert ns["chars"] > 400, "the not-sent panel rendered almost nothing"
    assert ns["repaintedOnIdenticalPayload"] is False, "the not-sent panel repaints on every poll"
    assert "dtabs" in ns["html"], "the tab strip is missing, so this drawer reads as another feature"
    for key in ("proposal", "deposit", "contacts", "chat", "followup"):
        assert 'data-sec="%s"' % key in ns["html"], "the %s tab is missing" % key
        assert 'id="dpanel-%s"' % key in ns["html"], "the %s tab has no panel to open" % key
    assert "data-go-files" in ns["html"] and "data-go-edit" in ns["html"]
    assert 'class="dclose"' in ns["html"]
    assert 'class="amt">$88,000' in ns["html"], "the bid is not rendered as money"


@needs_node
def test_the_empty_tabs_say_what_has_to_happen_first(out):
    """An empty panel reads as a bug. Each of the four tabs that cannot have content yet names the
    thing that fills it, so the strip doubles as an explanation of the sequence.

    Mutation: render the four panels empty. The strip still looks right and every tab still opens,
    which is exactly why this needs asserting rather than eyeballing."""
    html = out["notSent"]["html"]
    for phrase in ("approved", "after they approve", "Send it", "Chasing starts when you send"):
        assert phrase in html, "the placeholders do not explain themselves: %r missing" % phrase


@needs_node
def test_the_not_sent_panel_does_not_wire_the_sent_drawers_cards(out):
    """`applySecPanel` is shared, and it looks up every card id in ALL_SEC_CARDS to decide what to
    hide — tolerating absence by design (`if (!el) continue`). Those lookups are not wiring, so the
    ids this panel legitimately never renders are excluded here.

    What would be a real bug is a HANDLER bound to a missing id, and that is still asserted: the
    not-sent panel's own controls are checked above, and every other scenario keeps the strict
    check."""
    missing = set(out["notSent"]["missing"])
    shared_cards = set(out["allSecCards"])
    # CONDITIONAL_IDS too: this panel now has a mutually-exclusive pair of its own
    # (ns-lost / ns-reopen), which is the same guarded-lookup shape the sent drawer has had
    # for fu-lost / fu-reopen since it shipped, and it is checked by the same list. Plus the
    # handful this paint alone may skip, which is a SEPARATE dict so that widening it here cannot
    # quietly relax the strict pass every sent scenario runs.
    unexpected = missing - shared_cards - set(CONDITIONAL_IDS) - set(NOT_SENT_CONDITIONAL_IDS)
    assert not unexpected, "it wires ids it never rendered: %s" % sorted(unexpected)


# ── the drawer when the customer portal is down ─────────────────────────────
# 2026-08-28: the portal container slept and the board — the page the sales meeting is run from —
# showed a red box and every tab reading 0. Hanz: "portal and proposal are two different services so
# if portal is down it should still show the projects... if that happens live then we are cooked."
#
# The board now falls back to our own drafts, and a row it rebuilt that way carries
# `portal_unknown: true`. Clicking one has to open a drawer, which is what this section is about.
# The route is the claim, so every assertion below runs through the REAL `openDetail` rather than
# calling the renderer — a renderer that works but is never reached fails a rep exactly as hard.


@needs_node
def test_a_portal_unknown_card_opens_a_drawer_at_all(out):
    """The whole point. Before this, `openDetail` fell through to the sent path, which fetches the
    portal four ways — so during the very outage the fallback board exists for, clicking any card
    spent twenty seconds failing and ended on an error.

    EXECUTED. An unbound identifier in a brand-new hundred-line renderer is the 2026-08-12 failure
    verbatim, and no source assertion sees it."""
    assert "portalUnknown" not in out["errors"], out["errors"].get("portalUnknown")
    assert out["portalUnknown"]["chars"] > 400, "the unknown drawer rendered almost nothing"
    assert out["portalUnknown"]["openedOn"] == "proposal", (
        "it opened on %r; Proposal is the only tab with anything in it"
        % out["portalUnknown"]["openedOn"])


@needs_node
def test_the_unknown_drawer_asks_the_portal_for_nothing(out):
    """THE load-bearing one. The portal is down; every request this panel makes is twenty seconds of
    a rep's time spent arriving at the same answer the row already had.

    Recorded off the fetch shim, not read out of the source: `applySecPanel` reaches for the
    portal's notify chips and revisions lazily, from a tab handler rather than from the renderer, so
    grepping this function for `api(` would have found nothing and proved nothing."""
    assert out["portalUnknown"]["requests"] == [], (
        "the unknown drawer called the portal: %s" % out["portalUnknown"]["requests"])


@needs_node
def test_the_unknown_drawer_does_not_blink_on_the_poll(out):
    """Same 12s poll, same reasoning as every other drawer — and a fresh signature is easy to get
    subtly wrong when it is written new."""
    assert out["portalUnknown"]["repaintedOnIdenticalPayload"] is False, (
        "the unknown drawer repaints on an unchanged payload")


@needs_node
def test_the_unknown_drawer_never_tells_a_rep_the_bid_was_not_sent(out):
    """Why this is a sibling of `renderNotSent` and not a flag on it. That panel's copy is written
    for a bid the customer has never seen — "nothing reaches them until you do" — and these rows are
    the opposite: they are on the board BECAUSE we can prove locally that they went out
    (`has_files` AND `sent_revision > 0`). One shared renderer would put that sentence one boolean
    away from being shown about a proposal the customer is reading right now, and a rep who believes
    it re-sends."""
    html = out["portalUnknown"]["html"]
    for phrase in ("Not sent yet", "Nothing reaches them until you do", "Send it"):
        assert phrase not in html, "the unknown drawer reuses not-sent copy: %r" % phrase
    assert "This proposal went out" in html, "it does not say the bid was sent"


@needs_node
def test_the_unknown_drawer_says_which_half_is_missing(out):
    """Honest degradation, per the same rule the synthesised row follows on the backend: it sets no
    `proposal_status` rather than guessing one. The panel has to say the customer half is unknown
    instead of quietly showing four empty tabs, which read as a bug in us."""
    html = out["portalUnknown"]["html"]
    assert "Sent — customer side unavailable" in html
    assert "isn't responding" in html, "it never names the portal as the reason"
    # Every tab the portal owns says so, rather than rendering an empty box.
    for key in ("deposit", "contacts", "chat", "followup"):
        assert "isn't responding" in panel(html, key) or "lives in the customer portal" in panel(html, key), (
            "the %s tab is blank rather than explained" % key)


@needs_node
def test_the_unknown_drawer_keeps_the_shape_of_a_project(out):
    """Same five tabs and the same read-only jumps as everywhere else. A project does not change
    shape because a service is down, and a drawer that loses two thirds of its strip reads as a
    different feature — the reasoning Hanz gave for the not-sent panel on 2026-08-19."""
    html = out["portalUnknown"]["html"]
    for key in ("proposal", "deposit", "contacts", "chat", "followup"):
        assert 'data-sec="%s"' % key in html, "the %s tab is missing" % key
        assert 'id="dpanel-%s"' % key in html, "the %s tab has no panel to open" % key
    for go in ("data-go-files", "data-go-edit", "data-go-info"):
        assert go in html, "%s is missing; these read our own files and work fine offline" % go
    assert 'class="dclose"' in html


@needs_node
def test_the_unknown_drawer_offers_no_write_a_rep_would_lose(out):
    """Read-only, deliberately, and this is the assertion that keeps it that way.

    Assign, won, lost and the notification picks are all fields the PORTAL holds for a sent project.
    Saving ours during an outage creates two answers with no rule for which wins — the exact hazard
    the pending outbox is being built to solve properly. Until then the panel says so in words
    rather than presenting a control that silently does nothing."""
    html = out["portalUnknown"]["html"]
    for control in ("ns-assign", "fu-assign", "won-mark", "handoff-mark", "ns-lost", "fu-lost"):
        assert 'id="%s"' % control not in html, (
            "%s is offered on a drawer that cannot reach the portal" % control)
    assert "Changes are paused" in html, "it disables the writes without explaining why"


@needs_node
def test_the_unknown_drawer_still_states_a_close_it_owns(out):
    """The other side of the same coin. Closed-lost is mirrored into our own row, so it is a fact we
    hold rather than one we are guessing at — and a rep must not see a dead deal drawn as a live one
    just because the portal is down. The reason is rendered through `lostReason`, so it reads
    "Price" and not the raw `price` key."""
    lost = out["portalUnknown"]["lostHtml"]
    assert "Closed lost" in lost
    assert "<strong>Price</strong>" in lost, "the close reason is missing or unmapped"
    assert "Sent — customer side unavailable" in lost, "the lost panel drops the outage notice"


# Two ids this paint legitimately never renders, and neither belongs to it. Both are looked up by
# an ASYNC continuation of an earlier scenario's assign fetch landing after this drawer replaced the
# DOM, and both are written for exactly that (`if (!$("ns-assign")) return; // re-rendered
# mid-fetch`, portal.js:1842 and 3719). Kept as their own set so widening it cannot relax the strict
# pass the sent scenarios run.
UNKNOWN_LATE_LOOKUPS = {
    "ns-assign": "an earlier scenario's assign fetch resolving after this paint",
    "fu-assign": "the same, from the sent drawer's assign control",
}


@needs_node
def test_the_unknown_panel_does_not_wire_the_sent_drawers_cards(out):
    """Same check the not-sent panel gets: a handler bound to an id nobody rendered is a control
    that silently does nothing, which on this panel would be indistinguishable from the writes we
    turned off on purpose."""
    unexpected = (set(out["portalUnknown"]["missing"])
                  - set(out["allSecCards"])
                  - set(CONDITIONAL_IDS)
                  - set(UNKNOWN_LATE_LOOKUPS))
    assert not unexpected, "it wires ids it never rendered: %s" % sorted(unexpected)


@needs_node
def test_no_raw_token_or_undefined_reaches_the_unknown_panel(out):
    """The two failures a hand-built template string produces most often, on the newest one."""
    for key in ("html", "lostHtml"):
        assert "${" not in out["portalUnknown"][key]
        assert "undefined" not in text_of(out["portalUnknown"][key])


# ── marking a project won, by hand ──────────────────────────────────────────
# Hanz, 2026-08-19: "Is there any way to also mark as won for now other than after the deposit has
# been received". Won was derived only (approved AND the deposit settled), so a bid won by phone on
# Monday read as Active until the money landed on Friday.
#
# Everything below is EXECUTED because every claim is behavioural and invisible to a source read:
# which route the button posts to, that the panel it repaints into offers the undo, that the mark
# lands on the board row the next poll renders from, and that a refused write claims nothing.
@needs_node
@pytest.mark.parametrize("where", ["notSentOffered", "sentOffered"])
def test_both_drawers_offer_the_mark(out, where):
    """BOTH, and the sent one is the one that matters: a verbal yes almost always arrives on a
    proposal the customer already has. Shipping this to the not-sent column alone would have put it
    where it is least needed."""
    html = out["won"][where]["html"]
    assert 'id="won-mark"' in html, "%s has no way to mark a project won" % where
    assert 'id="won-undo"' not in html, "it offers an undo on a project nobody has marked"
    # And NOT the hand-off (2026-08-28): nothing has been won here, so handing it to operations
    # would take a live bid off the Active board on one press with nothing recording a win.
    assert 'id="handoff-mark"' not in html, (
        "%s offers Hand it off on a project nobody has won" % where)


@needs_node
@pytest.mark.parametrize("case,pid", [("notSentMarked", "marknotsent"), ("sentMarked", "marksent")])
def test_it_marks_the_project_through_the_DRAFT_endpoint(out, case, pid):
    """The whole reason this is stored on the draft: `proposal_status` is CHECK-constrained, so there
    is no portal status to set without DDL, and the mark has to work on an unsent project too. A
    sent project's drawer posts everything else to /api/portal/proposal/<id>/… , so this is the one
    control there that deliberately does not."""
    r = out["won"][case]
    assert r["pressed"], "the button never rendered, so this proves nothing"
    first = r["requests"][0]
    assert first["path"] == "/api/draft/%s/status" % pid, (
        "it posts to %s; the portal has no column for the Won mark" % first["path"])
    assert first["method"] == "POST"
    assert first["body"] == {"status": "won"}, r["requests"]
    assert not [q for q in r["requests"] if "/api/portal/proposal/" in q["path"]], (
        "it also poked the portal's status route, which would close or reopen the proposal")


@needs_node
@pytest.mark.parametrize("case", ["notSentMarked", "sentMarked"])
def test_the_panel_repaints_into_the_won_state_with_an_undo(out, case):
    """Without the repaint the rep is left looking at a panel still offering to mark a project it has
    already marked, and presses it again. The undo half matters just as much: a mis-click on a
    cheerful, one-press control has to be reversible."""
    r = out["won"][case]
    assert 'id="won-undo"' in r["html"], "the panel did not repaint into the won state"
    assert 'id="won-mark"' not in r["html"], "it still offers to mark a project it just marked"
    assert "Somebody marked this won" in r["html"], "the panel does not say what state it is in"
    # And the NEXT press appears in the same repaint (2026-08-28). Marking a job won is now the
    # step before handing it to operations rather than the end of the road, so a repaint that
    # offered only the undo would hide the one control the rep came here to reach next.
    assert 'id="handoff-mark"' in r["html"], (
        "the repaint offers no way to hand the job off, so the rep has to close and reopen the "
        "drawer to find it")


@needs_node
@pytest.mark.parametrize("case,pid", [("notSentMarked", "marknotsent"), ("sentMarked", "marksent")])
def test_the_mark_lands_on_the_board_row_the_next_poll_renders_from(out, case, pid):
    """The client's ONE copy of the mark is the board row (see the merge at the top of renderDetail),
    so patching anything else means the 12s poll paints the old answer back before load() returns.
    That is the whole reason this control does not go through `act`, which refreshes by re-fetching
    the portal payload the mark is not in."""
    assert out["won"][case]["rowWonAt"], "the board row was not patched, so the repaint is temporary"


@needs_node
def test_undoing_it_clears_the_mark_and_offers_it_again(out):
    """A separate status from reopening a lost bid, on purpose: each undo aims at the thing it undid.
    See api_draft_status for why one call clearing both would log a "reactivated" event for a project
    nobody had ever closed."""
    r = out["won"]["notSentUndone"]
    assert r["pressed"]
    assert r["requests"][0]["body"] == {"status": "not_won"}, r["requests"]
    assert not r["rowWonAt"], "the board row still carries the mark it just cleared"
    assert 'id="won-mark"' in r["html"], "there is no way to mark it again"
    assert 'id="handoff-mark"' not in r["html"], (
        "it still offers to hand off a job it just un-marked, which would take a live bid off the "
        "board with no win recorded")


@needs_node
def test_a_project_somebody_else_marked_shows_as_won_in_the_sent_drawer(out):
    """The merge, executed. `won_at` lives on OUR draft blob, so the portal's detail payload has never
    heard of it — without copying it off the board row this drawer would offer "Mark won" on a project
    the board behind it already shows a Won chip on."""
    r = out["won"]["sentAlreadyWon"]
    assert r["merged"] == "2026-08-19T15:00:00+00:00", (
        "the drawer payload never received the mark, so the panel contradicts the card")
    assert 'id="won-undo"' in r["html"]
    # BOTH buttons on this state since 2026-08-28, and only this state has both: a job marked won
    # by hand can be un-marked or handed on, and the panel is the one place offering the choice.
    assert 'id="handoff-mark"' in r["html"], (
        "a job somebody marked won offers no way to hand it to operations")


@needs_node
def test_a_failed_save_does_not_claim_the_project_is_won(out):
    """The optimistic patch is the hazard in this design: the panel redraws from a row it patched
    itself, so a refused write must leave the mark off the row as well as off the screen."""
    f = out["won"]["failed"]
    assert 'id="won-undo"' not in f["html"], "it repainted as won even though the write failed"
    assert 'id="won-mark"' in f["html"], "the control is gone, so there is no way to retry"
    assert not f["rowWonAt"], (
        "the board row was patched anyway, so the card will claim a win nothing saved")
    assert "postgrest down" in f["note"], (
        "the failure says %r, which does not tell the rep anything" % f["note"])
    assert f["disabled"] is False and f["label"] == "Mark won", (
        "the button is left %r/disabled=%s, so the rep cannot try again" % (f["label"], f["disabled"]))


@needs_node
def test_a_closed_lost_project_is_offered_nothing(out):
    """Lost beats Won in every reader (stage, ppCategory, chipsHtml), so a press here would save and
    change nothing visible, which reads as a broken control. Reactivate beside it is the way back."""
    html = out["won"]["lost"]["html"]
    assert 'id="won-mark"' not in html and 'id="won-undo"' not in html
    assert 'id="handoff-mark"' not in html, (
        "a dead bid offers to hand it to operations, which would file a loss as delivered work")
    assert 'id="fu-reopen"' in html, "the way back is missing too, so the bid is stuck"


@needs_node
def test_a_project_won_by_the_deposit_landing_offers_the_hand_off_but_no_won_mark(out):
    """This test said "and offers no button" until 2026-08-28, and that is now the wrong half of the
    sentence. What is true of the WON MARK has not changed: there is nothing to undo about a deposit
    that arrived, and a Mark won button on a paid job would file a redundant human mark over a fact.
    What changed is that winning stopped being the thing that takes a card off the board, so this
    state gained the press that does — the numbers decide whether the job is won, a person decides
    whether operations has it, and the second has no other way to be recorded.

    Leaving the old assertion in place would have quietly required the opposite: a paid, approved
    job that can never leave the Active board."""
    html = out["won"]["derived"]["html"]
    assert "counts as won without anyone marking it" in html, (
        "the panel no longer says why this reads as won, so it looks like one nobody has touched")
    assert 'id="handoff-mark"' in html, (
        "a won, paid job offers no way to hand it to operations, so its card can never leave the "
        "Active board")
    assert 'id="won-mark"' not in html and 'id="won-undo"' not in html, (
        "it offers a won mark or an undo over a fact nobody typed")


# ── the bank numbers ─────────────────────────────────────────────────────────
# Both encrypted at rest now (bank_crypto.py, portal repo, 2026-09-29): the portal sends only
# routing_masked/masked_ref, never the full values, so there is no longer a closure array holding
# them for the life of the drawer. The full numbers exist only behind
# POST /api/portal/deposit/{id}/reveal, one deposit at a time, and this section proves the
# masked default, that Show actually calls that route, that a real re-render forgets what an
# earlier press learned, and that a refused call says so in words instead of doing nothing.
@needs_node
def test_the_account_number_reaches_the_dom_only_when_a_human_asks(out):
    r = out["scenarios"]["submitted"]["reveal"]
    assert r, "the deposit submission card did not render its Show control"
    assert r["inMarkup"] is False, "a full bank number is in the markup before anyone asks"
    assert r["maskedBefore"] == {"acct": "••••8901", "rtg": "••••0187"}, (
        "the card did not render the masked numbers the portal actually sent: %r" % r["maskedBefore"])
    assert r["shown"] == {"acct": "12345678901", "rtg": "101000187"}, (
        "Show did not reveal both numbers: %r" % r["shown"])
    assert r["request"] and r["request"]["method"] == "POST", (
        "Show did not call the reveal route: %r" % r["request"])
    assert r["request"]["path"] == "/api/portal/deposit/dep-1/reveal", r["request"]["path"]
    assert r["remasked"] == r["maskedBefore"], "a second press did not re-mask it: %r" % r["remasked"]
    assert r["label"] == "Show" and r["pressed"] == "false", (
        "the control does not go back to its unpressed state")


@needs_node
def test_closing_the_drawer_forgets_a_revealed_bank_number(out):
    """A closed drawer keeps its DOM, so a number Show had revealed sat in the hidden deposit panel
    until the next render. Reveal, close through the real closeDrawer, then scan every node the
    page ever wrote text into: no full number may remain, and Show must read Show again.

    Mutation: delete the remaskDeposits call from closeDrawer. The full account and routing
    numbers stay in the hidden drawer."""
    r = out["scenarios"]["submitted"]["revealClose"]
    assert r["during"] >= 2, "the harness never revealed the numbers, so the close proves nothing"
    assert r["after"] == 0, "a full bank number is still in the drawer after it closed"
    assert r["markup"] is False
    assert r["acct"] == "••••8901", r["acct"]
    assert r["label"] == "Show" and r["pressed"] == "false"


@needs_node
def test_deposit_masking_tolerates_legacy_rows_and_rows_with_nothing_to_show(out):
    """Requirement 1's edge cases, proven on depositHtml directly: an older cached row that still
    carries the full numbers must never print them (masked client-side instead), and a row with
    nothing masked or raw offers no Show control -- there is nothing behind it to reveal."""
    m = out["depositMasking"]
    assert "12345678901" not in m["legacy"] and "101000187" not in m["legacy"], (
        "a legacy row's full numbers reached the markup")
    assert "••••8901" in m["legacy"] and "••••0187" in m["legacy"], (
        "a legacy row was not masked client-side")
    assert 'class="dep-show"' in m["legacy"], (
        "a legacy row with an id and something to reveal lost its Show control")
    assert 'class="dep-show"' not in m["none"], (
        "a row with no numbers at all still offers to reveal something")
    assert "••••8901" in m["masked"] and "••••0187" in m["masked"], (
        "the current masked-fields shape did not render")
    assert 'class="dep-show"' in m["masked"]


@needs_node
def test_a_second_show_after_a_real_rerender_calls_the_route_again(out):
    """The identical-payload guard is a DIFFERENT case -- it skips the repaint entirely, so the
    same button stays put and would prove nothing here. This drives a genuinely changed payload
    (same trick the guard/change tests use) and presses the fresh button that repaint produced."""
    d = out["depositReveal"]
    assert d["secondRequest"] and d["secondRequest"]["method"] == "POST", (
        "a Show press after a real re-render did not call the reveal route: %r" % d["secondRequest"])
    assert d["secondRequest"]["path"] == "/api/portal/deposit/dep-1/reveal"
    assert d["acctAfterRerenderShow"] == "12345678901", (
        "the second reveal did not paint the full number")


@needs_node
def test_a_refused_reveal_shows_a_plain_message_and_keeps_the_mask(out):
    """No em dash in this message -- deposit is a panel test_no_em_dash_in_the_panels_copy covers,
    unlike chat."""
    e = out["depositReveal"]["error"]
    assert e["errHiddenBefore"] is True, "the error slot was not hidden before anything failed"
    assert e["maskedBeforeError"] == {"acct": "••••8901", "rtg": "••••0187"}
    assert e["masked"] == e["maskedBeforeError"], (
        "a refused reveal changed the numbers on screen: %r" % e["masked"])
    assert e["errHidden"] is False, "a refused reveal left no message on screen"
    assert e["errText"] == "Couldn't load the bank details. Try again.", e["errText"]
    assert "—" not in e["errText"], "the drawer's copy style forbids an em dash"
    assert e["label"] == "Show" and e["pressed"] == "false" and e["disabled"] is False, (
        "the control did not return to its normal, pressable state after the failure")


@needs_node
def test_only_the_admin_and_see_full_bank_numbers_get_a_show_button(out):
    """#981. Everyone sees the masked numbers; only the admin and a person given "See full bank
    numbers" on the Special permissions card get the Show control. A grant of other tabs is not
    enough."""
    m = out["depositMasking"]
    for who in ("memberNoGrant", "memberOtherGrants"):
        assert "••••8901" in m[who] and "••••0187" in m[who], (
            "%s lost the masked numbers too" % who)
        assert 'class="dep-show"' not in m[who], "%s was offered Show without the permission" % who
    assert 'class="dep-show"' in m["memberGranted"], "the granted person lost their Show control"
    assert 'class="dep-show"' in m["superAdmin"]
    assert 'class="dep-show"' in m["masked"], "the admin lost their Show control"


@needs_node
def test_a_reveal_the_server_refuses_says_why_and_keeps_the_mask(out):
    """A grant taken away while the drawer stayed open: the button was drawn, the server says no.
    The person reads the server's reason rather than "try again", which would never work."""
    f = out["depositReveal"]["forbidden"]
    assert f["errHidden"] is False
    assert f["errText"] == "Only billing and the admin can see full bank numbers.", f["errText"]
    assert f["acct"] in ("", f["masked"]), "a refused reveal painted something: %r" % f["acct"]
    assert f["label"] == "Show"


# ── the notification chips: presentation changed, behaviour did not ──────────
@needs_node
def test_the_chips_are_still_every_person_with_only_some_on(out):
    """Hanz confirmed the partly-off roster is deliberate, so this is a guard against a "tidy-up"
    that hides the off ones or turns them on. Nine people, four receiving."""
    n = out["scenarios"]["approved"]["notify"]
    assert n["count"] == 9, "the strip drew %s chips for a roster of nine" % n["count"]
    assert n["on"] == 4, (
        "%s chips read as on; the fixture is three enabled on the roster, two added for this "
        "project and one muted, so the effective answer is four" % n["on"])


@needs_node
def test_the_chips_say_how_many_are_on_before_you_count_them(out):
    """New on 2026-08-13, and derived: nine chips of which some are green is a thing you have to
    count. It names you when you are one of them, because "am I on this one?" is the question
    people ask about their own name.

    SHORTER, AND ON THE HEADING LINE, since 2026-08-27. It read "4 of 9 people get this project's
    emails, including you." and lived under the chips, third in the card after a 42-word paragraph.
    The middle of that sentence was the card's own title said again: the heading two words to its
    left says Notifications and the disclosure beneath the chips explains what green means. So the
    node moved onto the heading and the sentence lost the part that was already on screen. Both
    halves are still pinned here, because both are the claim: the derived count, and that it names
    you when you are in it."""
    n = out["scenarios"]["approved"]["notify"]
    assert n["summary"].startswith("4 of 9 people"), n["summary"]
    assert n["summary"].endswith("including you"), n["summary"]


@needs_node
def test_the_notify_help_still_promises_that_toggling_sends_nothing(out):
    """The sentence people act on. Somebody has to be able to turn themselves off a noisy project
    without wondering whether the customer just got an email."""
    card = out["scenarios"]["approved"]["html"]
    card = card[card.index('id="nt-help"'):]
    card = card[:card.index("</p>")]
    assert "never sends" in card, card
    assert "Green" in card, "the colour is no longer explained, and it is the only state signal"


# ── the CSS side: a class with no rule renders as bare text ──────────────────
def _defined_classes() -> set:
    """Every class name portal.html's stylesheet or auth.js's injected sheet declares a rule for.

    Comments stripped from both, or a class mentioned only in prose would count as styled — and
    these files talk about their own classes constantly."""
    return set(re.findall(r"\.(-?[_a-zA-Z][\w-]*)",
                          CSS + _css(FRONTEND / "auth.js")))


@needs_node
@pytest.mark.parametrize("name", SCENARIOS)
def test_every_class_the_drawer_emits_has_a_rule_somewhere(out, name):
    """The failure this catches is mundane and invisible in a diff: markup naming a class the
    stylesheet does not have. It does not throw, it does not warn, it renders as unstyled text in
    the middle of a styled panel — which is precisely what `.rc-b`'s `var(--surf-dim)` was doing,
    a token defined nowhere, silently voiding the border on every recipient badge.

    Both files, because the person chip (.tw-av) is styled once in auth.js on purpose."""
    s = out["scenarios"][name]
    emitted = set()
    for group in re.findall(r'class="([^"]*)"', s["html"] + s["written"]):
        emitted.update(c for c in group.split() if c)
    missing = sorted(emitted - _defined_classes())
    assert not missing, "the %s drawer uses classes nothing styles: %s" % (name, missing)


def test_the_removed_customer_controls_took_their_styling_with_them():
    """The reverse of what this asserted until 2026-08-26.

    `.btn.is-link` existed for one element, the <a> to the customer's view, and `.btn-sm` for the
    two buttons in that row. Both controls are gone, and a rule with no element is worse than no
    rule: the next person reads `.btn-sm` as a supported small-button size and styles a third
    control against something nothing else uses. Same reasoning as a.link below, which went the
    same way when the printed URL did."""
    assert not re.search(r"\.btn\.is-link\s*\{", CSS), (
        "the anchor-as-button rule is still in the stylesheet, and no anchor uses it")
    assert not re.search(r"\.btn-sm\s*\{", CSS), (
        "the small-button rule is still in the stylesheet, and nothing emits .btn-sm")


def test_the_money_class_actually_asks_for_tabular_figures():
    assert re.search(r"\.amt\s*\{[^}]*font-variant-numeric:\s*tabular-nums", CSS)


def test_the_removed_url_took_its_styling_with_it():
    """`a.link { word-break:break-all }` existed for one element: the portal URL. Leaving the rule
    behind is how the next person concludes there is a link class to reuse."""
    assert not re.search(r"^\s*a\.link\s*\{", CSS, re.M), (
        "the rule written for the printed URL is still in the stylesheet")


def test_the_panel_spaces_itself_by_layout_rather_than_per_element_margins():
    """A card is hidden by class (applySecPanel toggles .hidden), so spacing carried by each
    card's own bottom margin leaves a hole where a hidden one was. The gap belongs to the
    container. This also pins the reason .sec no longer carries margin-bottom:20px."""
    assert re.search(r"\.dpanel\s*\{[^}]*display:flex[^}]*gap:", CSS)
    assert re.search(r"\.sec\s*\{[^}]*gap:", CSS)
    assert not re.search(r"\.sec\s*\{[^}]*margin-bottom:\s*20px", CSS)
    # .row3 has to state its direction, or `class="sec row3"` (the not-sent panel's button row)
    # inherits column and stacks the two buttons.
    assert re.search(r"\.row3\s*\{[^}]*flex-direction:row", CSS)


# ── the Gmail button on the Follow-up tab (#956) ─────────────────────────────
def drawer_head(html: str) -> str:
    """The drawer's head: the title block, the Gmail button and the close X, before the tab strip."""
    i = html.index('class="dhead"')
    j = html.find('class="dtabs"', i)
    k = html.find('class="dbody"', i)
    ends = [x for x in (j, k) if x != -1]
    return html[i:min(ends) if ends else len(html)]


@needs_node
def test_the_sent_follow_up_tab_draws_the_gmail_block_with_what_it_knows(out):
    """The REAL gmail-connect.js, connected: its slot sits in the Follow-up panel and nowhere else,
    and says the connection in a line. Its Connect button (2026-12-14) and its Disconnect button
    (2026-12-15) moved to the head, so the panel has neither."""
    assert "gmail" not in out["errors"], out["errors"].get("gmail")
    g = out["gmail"]
    fu = panel(g["sentHtml"], "followup")
    assert 'id="fu-gmail"' in fu and 'data-gmail-pid="%s"' % g["pid"] in fu
    assert g["sentHtml"].count('id="fu-gmail"') == 1, "one Gmail block, on the Follow-up tab only"
    words = text_of(fu)
    assert "Connected as kyle@wetreadwell.com" in words and "Disconnect Gmail" not in words
    assert 'data-gmail-act="connect"' not in fu, "the Connect button is the head's, not the tab's"
    assert 'data-gmail-act="disconnect"' not in fu, "the Disconnect button is the head's, not the tab's"
    assert TOKEN not in g["sentHtml"], "the customer's portal key is never in the drawer"


@needs_node
@pytest.mark.parametrize("which", ["sentHtml", "notSentHtml", "unknownHtml"])
def test_the_gmail_button_sits_in_the_head_just_left_of_the_close_x(out, which):
    """Hanz, 2026-12-14: "can we have the connect button like on the left of this x button". On
    every drawer (sent, unsent, portal not answering), in the head, so on every tab; one button,
    immediately before .dclose, connected in green with the address in its spoken name."""
    assert "gmail" not in out["errors"], out["errors"].get("gmail")
    html = out["gmail"][which]
    head = drawer_head(html)
    assert html.count('id="gm-head"') == 1 and 'id="gm-head"' in head
    [btn] = re.findall(r'<button[^>]*data-gmail-act="connect"[^>]*>', html)
    assert btn in head
    assert re.search(r'<span class="gm-head"[^>]*>\s*<button[^>]*data-gmail-act="connect"[^>]*>[\s\S]*?</button>'
                     r'\s*<button[^>]*data-gmail-act="disconnect"[^>]*>[\s\S]*?</button>'
                     r'\s*</span>\s*<button class="dclose"', head), (
        "the Gmail button, then Disconnect Gmail, then the X (Hanz, 2026-12-15: near the x)")
    [disc] = re.findall(r'<button[^>]*data-gmail-act="disconnect"[^>]*>', html)
    cls = re.search(r'class="([^"]*)"', disc).group(1).split()
    assert "btn-o" in cls and "gm-off" not in cls and "btn-p" not in cls, "outlined, never red-filled"
    assert "gm-on" in re.search(r'class="([^"]*)"', btn).group(1).split()
    assert 'aria-label="Gmail connected as kyle@wetreadwell.com"' in btn
    assert "Gmail" in text_of(head) and "Connected" in text_of(head)


@needs_node
def test_the_gmail_heads_pid_is_the_drawers_project(out):
    """Connect from the head comes back to THIS Project: the head's span names it."""
    g = out["gmail"]
    assert 'id="gm-head" data-gmail-pid="%s"' % g["pid"] in drawer_head(g["sentHtml"])
    assert 'id="gm-head" data-gmail-pid="notsent"' in drawer_head(g["notSentHtml"])
    assert 'id="gm-head" data-gmail-pid="unknown"' in drawer_head(g["unknownHtml"])


@needs_node
@pytest.mark.parametrize("which", ["sentHtml", "notSentHtml", "unknownHtml"])
def test_every_drawers_head_has_the_gmail_line_under_its_title(out, which):
    """Review, 2026-12-14: what a press on the head's button (or Google's return) came to must be seen
    on every tab of every drawer, including an unsent Project's, which has no Follow-up Gmail block.
    So the head draws the script's live region under the title, once, for this drawer's Project."""
    html = out["gmail"][which]
    head = drawer_head(html)
    assert html.count('id="gm-head-note"') == 1
    assert re.search(r'<div class="dh-t">[\s\S]*<p class="[^"]*\bgm-head-note\b[^"]*" id="gm-head-note" '
                     r'role="status" data-gmail-pid="[^"]+">[\s\S]*?</p>\s*</div>', head)


def _btn_classes(html, attr):
    m = re.search(r'<button[^>]*' + attr + r'[^>]*>', html)
    assert m, attr + " is not rendered"
    return re.search(r'class="([^"]*)"', m.group(0)).group(1).split()


@needs_node
def test_the_follow_up_tabs_main_actions_are_primary_and_the_rest_outlined(out):
    """Hanz, 2026-12-14: "can we make the buttons more visible". The one main action of each block is
    the drawer's filled primary (.btn-p); the secondary ones are outlined (.btn-o), never the old
    white box with a hairline border."""
    fu = panel(out["gmail"]["sentHtml"], "followup")
    for primary in ('id="fu-toggle"', 'id="fu-log"', 'data-gmail-act="ai"', 'data-gmail-act="write"'):
        assert "btn-p" in _btn_classes(fu, primary), primary
    for outlined in ('id="fu-add-contact-btn"', 'id="fu-reassign"'):
        cls = _btn_classes(fu, outlined)
        assert "btn-o" in cls and "btn-p" not in cls, outlined
    # Every plain secondary in the panel is outlined: none is left as the bare white .btn-s box.
    # The three "Where this bid goes" buttons carry their own fill instead (2026-12-15, below).
    for tag in re.findall(r'<button[^>]*class="[^"]*\bbtn-s\b[^"]*"[^>]*>', fu):
        cls = re.search(r'class="([^"]*)"', tag).group(1).split()
        assert {"btn-o", "btn-dang", *OUTCOME_CLASSES.values()} & set(cls), tag


def test_the_outlined_and_head_button_rules_use_the_apps_own_tokens():
    """.btn-o is a darker border and ink from the page's tokens, never a new colour; the head's
    button keeps the head on one line and shrinks to "Gmail" on a phone."""
    rule = re.search(r"\.btn-o\s*\{([^}]*)\}", CSS)
    assert rule and "var(--ink-v)" in rule.group(1) and "#" not in rule.group(1).replace("#fff", "")
    assert CSS.index(".btn-o {") > CSS.index(".btn-s {"), ".btn-o must come after .btn-s to win"
    assert re.search(r"\.gm-head \.btn\s*\{[^}]*white-space:nowrap", CSS)
    assert re.search(r"@media \(max-width:560px\)\s*\{[^}]*\.gm-head \.gm-wide\s*\{\s*display:none", CSS)
    # Two buttons in the head while connected (Gmail Connected, Disconnect Gmail): spaced by the
    # span's own gap, never a margin on one of them.
    assert re.search(r"\.gm-head\s*\{[^}]*display:flex[^}]*gap:", CSS)
    # Two Gmail buttons and the X beside the title squeezed it to one short word (375px check,
    # 2026-12-15), so a narrow drawer gives the Gmail buttons their own row under the title and the X
    # keeps its corner. "Narrow" is the DRAWER's width, not a phone's: #drawer is
    # clamp(320px,75vw,1400px), so a 600px window (a landscape phone, a small tablet) has a 450px
    # drawer, and on one row there the title got 58px (review, 2026-12-15). The two-row head holds
    # while the drawer is 700px or less: 75vw <= 700px, a window of 933px or less.
    drawer = re.search(r"#drawer\s*\{([^}]*)\}", CSS).group(1)
    assert "width:clamp(320px,75vw,1400px)" in drawer, "the 933px breakpoint below is worked out from this"
    narrow = re.search(r"@media \(max-width:933px\)\s*\{([\s\S]*?\})\s*\}", CSS)
    assert narrow, "the two-row head is keyed to the drawer's width (75vw <= 700px)"
    narrow = narrow.group(1)
    assert re.search(r"\.dhead\s*\{[^}]*display:grid", narrow)
    assert re.search(r"\.dh-acts\s*\{\s*display:contents", narrow)
    assert re.search(r"\.gm-head\s*\{[^}]*grid-row:2", narrow)
    assert re.search(r"\.dclose\s*\{[^}]*grid-row:1", narrow)
    # Only the short labels wait for a phone: on its own row a 420px+ drawer fits the full words.
    phone = re.search(r"@media \(max-width:560px\)\s*\{([\s\S]*?\})\s*\}", CSS).group(1)
    assert "display:grid" not in phone and "grid-row" not in phone


# "WHERE THIS BID GOES" IN ITS OWN COLOURS. Hanz, 2026-12-15, with a screenshot of the sent drawer's
# box of three outcome buttons, all white: "change the colors on these as well". Mark delayed is
# amber with dark ink, Mark as won/approved is the header's Gmail Connected green with white words,
# Mark closed lost is the brand red with white words. The words stay on every button, so the colour
# is never the only sign of which one is which.
OUTCOME_CLASSES = {"fu-delay": "btn-delay", "won-mark": "btn-won", "fu-lost": "btn-lost"}
OUTCOME_WORDS = {"fu-delay": "Mark delayed", "won-mark": "Mark as won/approved",
                 "fu-lost": "Mark closed lost"}


@needs_node
def test_each_outcome_button_wears_its_own_colour_and_keeps_its_words(out):
    # A sent, unwon Proposal: the gmail scenario's is approved, so it offers no won mark.
    fu = panel(out["won"]["sentOffered"]["html"], "followup")
    for bid, colour in OUTCOME_CLASSES.items():
        m = re.search(r'<button[^>]*id="%s"[^>]*>([^<]*)</button>' % bid, fu)
        assert m, bid + " is not rendered in the Where this bid goes box"
        cls = _btn_classes(fu, 'id="%s"' % bid)
        assert colour in cls, "%s should be %s, got %s" % (bid, colour, cls)
        # One colour each: never left outlined or in the old white-with-red-hairline look.
        assert not {"btn-o", "btn-dang", "btn-p"} & set(cls), (bid, cls)
        others = set(OUTCOME_CLASSES.values()) - {colour}
        assert not others & set(cls), (bid, cls)
        assert m.group(1).strip() == OUTCOME_WORDS[bid], "the words are the signal, not the colour"


def _root_tokens() -> dict:
    root = re.search(r":root\s*\{([^}]*)\}", CSS).group(1)
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", root))


def _rules_for(cls: str) -> list:
    """Every declaration block whose selector names the class, hover/focus/disabled included."""
    return [body for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", CSS)
            if re.search(r"\." + re.escape(cls) + r"\b", sel)]


def test_the_outcome_colours_come_from_the_token_block_and_nowhere_else():
    tokens = _root_tokens()
    # The won green IS the Gmail Connected green, the lost red IS the brand red: one source each.
    gm_on = re.search(r"\.btn\.gm-on\s*\{([^}]*)\}", CSS).group(1)
    assert "var(--ok)" in gm_on
    for t in ("--ok", "--ok-dark", "--red", "--red-dark", "--amber", "--amber-dark", "--amber-line"):
        assert t in tokens, t + " is not in the :root token block"
    expect = {"btn-delay": ("var(--amber)", "var(--ink)"), "btn-won": ("var(--ok)", "#fff"),
              "btn-lost": ("var(--red)", "#fff")}
    for cls, (fill, ink) in expect.items():
        rules = _rules_for(cls)
        assert rules, "." + cls + " has no rule"
        base = " ".join(rules)
        assert "background:" + fill in base.replace(" ", ""), (cls, base)
        assert "color:" + ink in base.replace(" ", ""), (cls, base)
        for body in rules:
            # #fff is the page's white, used bare all over this stylesheet; any other hex is a
            # colour that should have been a token.
            assert not re.search(r"#[0-9a-fA-F]{3,8}\b", body.replace("#fff", "")), (cls, body)
        # Its own hover (darker), a visible focus ring, and a disabled look that keeps the fill.
        assert any(":hover" in sel for sel in _selectors_for(cls)), cls + " has no hover"
        assert any(":focus-visible" in sel for sel in _selectors_for(cls)), cls + " has no focus ring"
        assert any(":disabled" in sel for sel in _selectors_for(cls)), cls + " has no disabled state"
    # They must outrank .btn-s and its hover, which paint a white box.
    for cls in expect:
        assert CSS.index("." + cls) > CSS.index(".btn-s:hover"), cls + " loses to .btn-s"


def _selectors_for(cls: str) -> list:
    return [sel for sel, _ in re.findall(r"([^{}]+)\{([^}]*)\}", CSS)
            if re.search(r"\." + re.escape(cls) + r"\b", sel)]


def _lum(hexcol: str) -> float:
    h = hexcol.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def _ratio(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def test_the_outcome_buttons_words_pass_aa_on_every_fill():
    """WCAG AA for normal text, 4.5:1, at rest and on hover; and the focus ring and the amber
    edge clear 3:1 against the grey box they sit in."""
    t = _root_tokens()
    pairs = {"delay": (t["--ink"], t["--amber"]), "delay hover": (t["--ink"], t["--amber-dark"]),
             "won": ("#fff", t["--ok"]), "won hover": ("#fff", t["--ok-dark"]),
             "lost": ("#fff", t["--red"]), "lost hover": ("#fff", t["--red-dark"])}
    for name, (fg, bg) in pairs.items():
        assert _ratio(fg, bg) >= 4.5, "%s is %.2f:1" % (name, _ratio(fg, bg))
    box = t["--surf-low"]
    assert _ratio(t["--amber-line"], box) >= 3, "the amber button's edge vanishes into the box"
    assert _ratio(t["--ink"], box) >= 3, "the focus ring vanishes into the box"


@needs_node
def test_write_email_sits_on_the_sent_follow_up_tab_beside_the_gmail_button(out):
    """#957: connected, so it can be pressed; in the Follow-up panel and nowhere else."""
    g = out["gmail"]
    fu = panel(g["sentHtml"], "followup")
    [write] = re.findall(r'<button[^>]*data-gmail-act="write"[^>]*>', fu)
    assert "disabled" not in write
    assert g["sentHtml"].count('data-gmail-act="write"') == 1


@needs_node
def test_write_emails_pop_up_never_holds_the_customers_portal_key(out):
    """The drawer hands the script the Project's name and the contacts, never the portal link: the
    pop-up shows where the link will go and nothing of the link itself. To is every contact the
    Proposal went to, primary first, the one un-ticked under "Who gets chased" included."""
    g = out["gmail"]
    html = g["composeHtml"]
    assert 'role="dialog"' in html, "Write email opened its pop-up"
    assert TOKEN not in html and PORTAL_URL not in html and "portal.wetreadwell.com" not in html
    assert "hdlcruz03@gmail.com, ap@x.com" in text_of(html)
    assert "[Link to your proposal]" in text_of(html)
    assert TOKEN not in g["sentHtml"] and TOKEN not in g["unknownHtml"]


@needs_node
def test_a_portal_that_is_not_responding_turns_write_email_off_with_the_reason(out):
    fu = panel(out["gmail"]["unknownHtml"], "followup")
    [write] = re.findall(r'<button[^>]*data-gmail-act="write"[^>]*>', fu)
    assert " disabled" in write
    assert "customer portal isn" in text_of(fu) and "its link or its history line" in text_of(fu)


@needs_node
def test_the_unsent_drawer_has_no_write_email(out):
    assert 'data-gmail-act="write"' not in out["gmail"]["notSentHtml"]


@needs_node
def test_ai_draft_email_sits_before_write_email_on_the_sent_follow_up_tab(out):
    """#958: on the Follow-up tab only, before Write email, and pressable while Gmail is connected."""
    fu = panel(out["gmail"]["sentHtml"], "followup")
    [ai] = re.findall(r'<button[^>]*data-gmail-act="ai"[^>]*>', fu)
    assert "disabled" not in ai
    assert fu.index('data-gmail-act="ai"') < fu.index('data-gmail-act="write"')
    assert out["gmail"]["sentHtml"].count('data-gmail-act="ai"') == 1


@needs_node
def test_a_portal_that_is_not_responding_turns_ai_draft_email_off_too(out):
    fu = panel(out["gmail"]["unknownHtml"], "followup")
    [ai] = re.findall(r'<button[^>]*data-gmail-act="ai"[^>]*>', fu)
    assert " disabled" in ai and "customer portal isn" in ai


@needs_node
def test_the_unsent_drawer_has_no_ai_draft_email(out):
    assert 'data-gmail-act="ai"' not in out["gmail"]["notSentHtml"]


@needs_node
def test_a_saved_draft_makes_the_open_drawer_read_its_history_again(out):
    """#957: Save in the Write email pop-up tells the page, and the open drawer reads its payload
    again at once, so "What has been done" gains "Email draft saved to Gmail" without waiting for the
    next 12-second poll. Another Project's saved draft leaves this drawer alone."""
    g = out["gmail"]
    assert "gmail" not in out["errors"], out["errors"].get("gmail")
    assert g["savedOpen"] == ["/api/portal/proposal/" + g["pid"]]
    assert g["savedOther"] == []


def test_the_page_listens_for_the_saved_draft_event_gmail_connect_sends():
    """The two scripts meet only through the event's name: portal.js must hand the very event
    gmail-connect.js dispatches to the handler the drawer test above runs."""
    sent = re.findall(r'new root\.CustomEvent\("([^"]+)"',
                      (FRONTEND / "js" / "gmail-connect.js").read_text(encoding="utf-8"))
    portal_js = (FRONTEND / "js" / "portal.js").read_text(encoding="utf-8")
    assert sent == ["tw:gmail-draft-saved"]
    assert 'document.addEventListener("%s", onGmailDraftSaved)' % sent[0] in portal_js


@needs_node
def test_the_unsent_drawer_has_no_gmail_button(out):
    """Spec #955, decision 13: an unsent Proposal has no portal link and no Customer history yet."""
    assert 'id="fu-gmail"' not in out["gmail"]["notSentHtml"]


@needs_node
def test_a_sent_drawer_whose_portal_is_not_answering_still_has_the_gmail_button(out):
    """The Gmail connection is the person's, not the portal's: on a Project whose portal is down, the
    Follow-up tab still has the Gmail block (Google's result is said in the head's line, on every
    drawer: test_every_drawers_head_has_the_gmail_line_under_its_title)."""
    assert "gmail" not in out["errors"], out["errors"].get("gmail")
    html = out["gmail"]["unknownHtml"]
    fu = panel(html, "followup")
    assert 'id="fu-gmail"' in fu and 'data-gmail-pid="unknown"' in fu
    assert html.count('id="fu-gmail"') == 1
    assert "Connected as kyle@wetreadwell.com" in text_of(fu)


@needs_node
def test_without_the_gmail_script_the_sent_drawer_still_renders_and_draws_no_slot(out):
    """Every other scenario runs with no window.TWGmailConnect: a page whose script failed to load."""
    assert 'id="fu-gmail"' not in out["scenarios"]["approved"]["html"]


@needs_node
def test_every_class_the_gmail_button_emits_has_a_rule(out):
    emitted = set()
    sent = out["gmail"]["sentHtml"]
    for group in re.findall(r'class="([^"]*)"', panel(sent, "followup") + drawer_head(sent)):
        emitted.update(c for c in group.split() if c)
    assert {"gm-connect", "gm-state", "gm-head", "gm-wide", "gm-on", "btn-o", "btn-p", "dh-acts"} <= emitted
    missing = sorted(emitted - _defined_classes())
    assert not missing, "the Gmail button uses classes nothing styles: %s" % missing


def test_the_board_loads_the_gmail_script_before_its_own():
    i = PORTAL_HTML.index('<script src="/js/gmail-connect.js')
    assert i < PORTAL_HTML.index('<script src="/js/portal.js')


def test_the_gmail_buttons_states_have_their_own_rules():
    """Green when connected, red when Google dropped it; the words carry the state too."""
    assert re.search(r"\.btn\.gm-on\s*\{[^}]*background:var\(--ok\)", CSS)
    assert re.search(r"\.btn\.gm-off\s*\{[^}]*background:var\(--red\)", CSS)


# ── Add to BD on a sent project's drawer (#1031, spec #1022) ─────────────────
# The REAL bd-drawer-add.js, told by a stubbed /api/bd/me who is signed in (its pop-up is
# test_bd_drawer_add_js.py's subject). Criterion: the head action shows on a sent Direct and a sent GC
# project for a BD salesperson; it is absent on the not-sent drawer, on a Test project, for a tool user
# with no BD login and for a BD manager.
BDA_BUTTON = re.compile(r'<button[^>]*data-bda-act="open"[^>]*>Add to BD</button>')


def _bda(out, who):
    assert "bdAdd" not in out["errors"], out["errors"].get("bdAdd")
    return out["bdAdd"][who]


@needs_node
@pytest.mark.parametrize("who", ["salesperson", "admin"])
@pytest.mark.parametrize("which", ["direct", "gc"])
def test_add_to_bd_is_in_the_head_of_a_sent_direct_and_a_sent_gc_project(out, who, which):
    html = _bda(out, who)[which]
    head = drawer_head(html)
    assert len(BDA_BUTTON.findall(html)) == 1 and BDA_BUTTON.search(head), "one Add to BD, in the head"
    pid = {"direct": "bda-direct", "gc": "bda-gc"}[which]
    assert 'id="bda-head" data-bda-pid="%s"' % pid in head, "the pop-up opens for this drawer's project"


@needs_node
@pytest.mark.parametrize("which", ["notSent", "test", "testByName", "scopePending", "unknown"])
def test_add_to_bd_is_never_on_an_unsent_test_waiting_or_unreachable_project(out, which):
    """Unsent: nobody has our proposal yet (story 71). Test, by its flag or its name: test sends never
    reach BD (story 72). A scope waiting for its project's one email has not reached the customer. A
    project whose portal is not answering cannot list who it went to."""
    html = _bda(out, "salesperson")[which]
    assert "data-bda-act" not in html and 'id="bda-head"' not in html


@needs_node
def test_add_to_bd_shows_on_a_send_pending_project_that_is_not_in_a_scope_group(out):
    """The provider skips a scope waiting for its project's one email only when it is IN a group
    (sent_proposal_people: scope_send_pending and in_group); the drawer reads the same rule, so the two
    never drift."""
    html = _bda(out, "salesperson")["pendingAlone"]
    assert BDA_BUTTON.search(drawer_head(html))


@needs_node
@pytest.mark.parametrize("who", ["manager", "noLogin"])
def test_add_to_bd_is_absent_for_a_bd_manager_and_a_tool_user_with_no_bd_login(out, who):
    """Decided 13: hidden for a manager, who reads the page; and for Kyle without a BD login (story 73)."""
    for which in ("direct", "gc"):
        html = _bda(out, who)[which]
        assert not BDA_BUTTON.search(html) and "Add to BD" not in text_of(html)
        assert re.search(r'<span class="bda-head" id="bda-head"[^>]*></span>', drawer_head(html)), \
            "an empty span, hidden by CSS: nothing to see or tab to"


@needs_node
def test_add_to_bd_keeps_the_gmail_buttons_and_the_close_x_in_their_order(out):
    """The head's existing actions keep their order: Add to BD comes first, then Gmail Connected and
    Disconnect Gmail, then the X, so Gmail stays immediately left of the X (2026-12-14, 2026-12-15)."""
    head = drawer_head(_bda(out, "withGmail"))
    assert re.search(r'<div class="dh-acts">\s*<span class="bda-head"[^>]*>\s*<button[^>]*data-bda-act="open"'
                     r'[^>]*>Add to BD</button>\s*</span>\s*<span class="gm-head"[^>]*>\s*'
                     r'<button[^>]*data-gmail-act="connect"[^>]*>[\s\S]*?</button>\s*'
                     r'<button[^>]*data-gmail-act="disconnect"[^>]*>[\s\S]*?</button>\s*</span>\s*'
                     r'<button class="dclose" aria-label="Close">&times;</button>\s*</div>', head), head


@needs_node
def test_without_the_bd_script_the_sent_drawer_draws_no_add_to_bd(out):
    """Every other scenario runs with no window.TWBdAdd: a page whose script failed to load."""
    assert 'id="bda-head"' not in out["scenarios"]["approved"]["html"]


@needs_node
def test_every_class_add_to_bd_emits_in_the_head_has_a_rule(out):
    emitted = set()
    for group in re.findall(r'class="([^"]*)"', drawer_head(_bda(out, "salesperson")["direct"])):
        emitted.update(c for c in group.split() if c)
    assert {"bda-head", "bda-open", "btn-o"} <= emitted
    missing = sorted(emitted - _defined_classes())
    assert not missing, "Add to BD uses classes nothing styles: %s" % missing


def test_the_board_loads_the_bd_script_before_its_own():
    i = PORTAL_HTML.index('<script src="/js/bd-drawer-add.js')
    assert PORTAL_HTML.index('<script src="/auth.js') < i < PORTAL_HTML.index('<script src="/js/portal.js')


def test_add_to_bd_has_its_head_and_phone_rules():
    """An empty span (no BD right yet, or none) takes no room; on a phone every Add to BD control is a
    44px target; a narrow drawer puts Add to BD on its own row above the Gmail buttons, so neither covers
    the other and the order on screen is the order of the keys."""
    assert re.search(r"\.bda-head:empty\s*\{\s*display:none", CSS)
    narrow = re.search(r"@media \(max-width:933px\)\s*\{([\s\S]*?\})\s*\}", CSS).group(1)
    assert re.search(r"\.bda-head\s*\{[^}]*grid-row:2", narrow)
    assert re.search(r"\.dhead:has\(\.bda-open\) \.gm-head\s*\{[^}]*grid-row:3", narrow)
    phone = re.findall(r"@media \(max-width:767px\)\s*\{([\s\S]*?\})\s*\}", CSS)
    joined = "\n".join(phone)
    for sel in (r"\.bda-head \.btn", r"\.bda-dlg \.btn", r"\.bda-dlg input", r"\.bda-dlg select", r"\.bda-link",
                r"\.bda-x"):
        assert re.search(sel + r"[^{]*\{[^}]*min-height:44px", joined), sel

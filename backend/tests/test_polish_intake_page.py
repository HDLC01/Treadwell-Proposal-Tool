"""The BETA polish intake form, executed out of the real frontend/js/polish-intake.js.

WHAT HANZ ASKED FOR.

2026-08-17, on the beta calculator dropping from seven sub-steps to three: "The conditions we move
them to the intake form (For Beta Only). Intake form of Beta and Active projects should be separate
for now, since this is for testing." And, on the toggles themselves: "Keep them as toggle buttons."

So there are two intake forms. This one is small on purpose — a test harness for the beta polish
calculator, not a second copy of index.html — and it owns the job conditions that used to be the
calculator's step 2.

IT ASKS FIVE QUESTIONS AND WRITES EIGHT WORKSHEET CELLS, which is the shape to hold in mind
while reading the rest.
All five are engine conditions stored on polish_estimate.conditions. Three MORE — dye, joint
filler and remove-existing — are answered on the Takeoff step since 2026-09-16 and are not on
this screen at all, and this page still writes their Yes/No into Kyle's workbook on every
save, because cell_values is what the downloaded .xlsx is filled from. That last sentence is
the one the tests below spend the most effort on: it is the half of the move that can fail
with every screen still looking right.

Renovation was a sixth question here, carried rather than priced, until Hanz asked for it
removed entirely: 2026-09-23, "Remove Renovation Toggle button from the polish beta intake
form" — confirmed to mean the toggle and its two-cell write both, not a relocation. A
renovation job now has no way to say so from this screen; the .xlsx carries whatever the
template ships for Epoxy!B10/Polish!B10.

Hard bid was a seventh question here until 2026-09-22, when Hanz asked for it removed from the
Polish beta entirely: "remove all hard bids from the polish intake form. And also on the
markups." It priced a discount for bidding against a hard number rather than a budget — see
bid-model.js's removal notes for the formula it used to feed.

WHY EXECUTED, NOT GREPPED.

House rule, and it was bought: STAGE_CREATED took the board down on prod on 2026-08-12 with every
source assertion in the suite green, because a source-text assertion cannot see an unbound
identifier or a transposed write. The failures that matter on this page are all of that shape:

  * "the save merges into polish_estimate" is a claim about an OBJECT. It fails as a finished
    takeoff disappearing when somebody flips a toggle, and the only honest check is to put takeoff
    rows on the model, flip a toggle, and read what was queued.
  * `paintCondition` finds its switch by `#cond-<key>`, an id `switchHtml` writes in a different
    function. Grepping proves both mention it; rendering and then clicking proves the repaint lands
    on the element the page produced.
  * "nothing renders before the sandbox settles" is an ORDERING, checked as one.

The condition KEYS are compared with the real js/bid-model.js, whose markupChain() reads them
by key to decide the hard-bid discount, the labor escalation and the two taxes. A key that drifted
here would be a prevailing-wage job quietly priced at standard rates, and nothing on screen would
say so.

The page also owns the COUNTY, which is the sixth thing that moves the price and the only one that
is not a toggle — see the section on it further down for why it is a job condition, what four draft
keys it writes, and why 10% must not appear anywhere on the page.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "polish-intake-harness.js"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@pytest.fixture(scope="module")
def ran():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", str(HARNESS), str(FRONTEND)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, (
        "the harness itself failed — read this before assuming a product bug:\n" + proc.stderr)
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def html():
    return (FRONTEND / "polish-intake.html").read_text(encoding="utf-8")


# ── the six toggles this form asks ──────────────────────────────────────────
@needs_node
def test_a_polish_job_renders_five_conditions_as_toggles(ran):
    """FIVE switches, in the order the live intake shows them for a polish job, each a toggle.

    IT WAS TEN UNTIL 2026-09-16, and the three that left are the point of this number. Hanz,
    2026-09-11: "ytou didnt follow this on the beta polish, the toggle buttons are different for
    each work type." js/index.js scopes ten conditions by work type and hands a polish job nine of
    them; this page shipped a flat five, so an estimator who set Renovation or Dye on the live
    intake arrived here to find the questions missing. All nine went on. Then Hanz asked for the
    three that describe the WORK — Dye, Joint filler, Remove existing joint filler — to sit on the
    Takeoff step, where the work is actually described, rather than among questions about the
    building and the bid. They are pinned there by
    test_polish_estimate_page.py, and the cells they still write are pinned below.

    IT WAS SEVEN UNTIL 2026-09-22. Hard bid was one of the engine five until then, priced as a
    discount off the bid for a job the customer will award on the lowest number rather than a
    negotiated budget. Hanz: "remove all hard bids from the polish intake form. And also on the
    markups" — scoped to the Polish beta only, controls and data both. There is no toggle left for
    it anywhere on this screen; see bid-model.js and markup.js for what its removal took out
    of the pricing chain.

    IT WAS SIX UNTIL 2026-09-23. Renovation was the last of the three added alongside Dye and
    Joint filler on 2026-09-11 — a fact about the building rather than a description of the work,
    so it stayed here rather than moving with the other two — and Hanz asked for it removed
    entirely: "Remove Renovation Toggle button from the polish beta intake form," confirmed to mean
    the toggle and its two-cell write both, not a relocation like the others. What is LEFT here is
    exactly the four the engine prices plus Bond.

    Bond is this page's own — the live intake has no Bond question because the workbook's bond rate
    is a hardcoded cell, not a Yes/No flag. It is here so the Review step's Bond row has a control
    instead of a permanently dead "off", and it moves no money: see
    test_polish_estimate_page.test_bond_is_a_switch_that_changes_no_number.

    Mutation: drop back to the engine four, or reorder them, or put the three moved ones (or hard
    bid, or Renovation) back. Any of those makes two screens ask the same question, or asks one
    nobody can answer any more, either of which is the state this change ended."""
    keys = [s["key"] for s in ran["conditions"]["rendered"]]
    # NO "Local job" SWITCH (Kyle 9/18, Hanz 2026-10-05): the Labor step works it out from the
    # address. The model still carries `local` and the workbook still gets Polish!B4.
    assert keys == ["prevailing_wage", "taxable", "remodel_tax", "bond"]
    assert [s["label"] for s in ran["conditions"]["rendered"]] == [
        "Prevailing wage", "Taxable", "Remodel tax", "Bond"]
    assert ran["conditions"]["allAreSwitches"], "a condition rendered without its toggle track"
    assert ran["conditions"]["allHaveWhy"], (
        "a toggle lost its plain-English line — 'Prevailing wage' on its own tells an estimator "
        "nothing about what it does to the price")
    # And the three really are gone from this screen, asked of the rendered block rather than
    # inferred from the list above. "They moved" is only true if they left.
    assert ran["moved"]["stillOnScreen"] == [], (
        "dye/joint filler/remove-existing are still on the intake form as well as the Takeoff "
        "step, so an estimator can answer the same question twice: %r"
        % ran["moved"]["stillOnScreen"])


@needs_node
def test_the_keys_are_the_ones_the_pricing_engine_reads(ran):
    """markupChain() in bid-model.js looks each condition up BY KEY and a miss reads as
    `false`. Two lists, one contract — pinned against the real module so they cannot drift.

    Mutation: rename `remodel_tax` to `remodel` here. The toggle still works, still saves, still
    reads back — and the remodel tax silently never reaches the bid.

    THE TWO SETS STOPPED BEING EQUAL ON 2026-09-16, and the shape of the inequality is the
    assertion. Before that, every key on the model was a switch on this form. Now the model carries
    three more than this form renders, because dye, joint_filler and remove_existing_jf moved into
    it when they moved onto the Takeoff step — they are answered there and stored on the model, and
    this page writes their cells without asking about them. So the rule is CONTAINMENT, not
    equality: nothing this form renders may be missing from the model (that is a toggle that saves
    nowhere), and the only keys the model may have beyond it are those three (anything else is a
    condition nobody can answer).

    `pageKeys` is the FIVE the model stores for this form, not the four the chain reads: `bond`
    lives on the model so the Review step's switch has somewhere to write, and markupChain() never
    looks it up — bond_pct is RATES.BOND unconditionally. That is deliberate and pinned separately,
    so do not read this as "the engine reads all five"."""
    page, core = ran["conditions"]["pageKeys"], ran["coreKeys"]
    assert page == ["prevailing_wage", "taxable", "remodel_tax", "bond"]
    assert set(page) <= set(core), (
        "this form renders a condition the model has no key for, so it saves nowhere: %r"
        % (set(page) - set(core)))
    # `local` is on the model and off this form: the Labor step sets it from the job's distance.
    assert set(core) - set(page) == {"local", "dye", "joint_filler", "remove_existing_jf"}, (
        "the model carries a condition neither this form nor the Takeoff step asks about: %r"
        % (set(core) - set(page)))
    # FIVE RENDER, FIVE PRICE -- WITH BOND UNCONDITIONAL RATHER THAN CONDITIONAL. Every key this
    # form renders is stored on the model, and markupChain() looks four of them up by name; the
    # fifth, bond_pct, is RATES.BOND unconditionally, so Bond renders and saves like the other
    # four without the engine ever reading its toggle. Renovation used to be a sixth render with
    # no model key at all -- that gap closed on 2026-09-23 when the toggle left the page.
    assert len(ran["conditions"]["rendered"]) == len(page), (
        "the screen and the engine drifted apart")
    # THE ANCHOR THAT IS NOT A LIST (Phase 7). `page` and `core` both come out of the one conditions table
    # (js/work-types.js) now, so the containment above can no longer notice a key the table spells wrongly
    # for both: `remodel` for `remodel_tax` would still be contained, still render, still save. What can is
    # the engine. The harness prices one job with each question this form asks answered both ways, and the
    # bid has to move for the three markupChain() reads and stand still for bond, which it does not.
    assert ran["engineMoves"] == {"prevailing_wage": True, "taxable": True, "remodel_tax": True, "bond": False}, (
        "a question this form asks no longer moves the bid it is for: %r" % ran["engineMoves"])
    # AND THE WORDS THIS FORM USES for the one sentence it words differently from the live intake: its
    # county box is not "below" here, so it says what the rate does instead. Read from the table's
    # `wording.v2Intake`, so a lost override would put the live intake's sentence on this form.
    remodel = next(s for s in ran["conditions"]["rendered"] if s["key"] == "remodel_tax")
    assert remodel["why"] == "Occupied remodel. Adds the county remodel rate on top.", remodel["why"]


@needs_node
def test_the_documented_defaults_are_what_a_new_project_shows(ran):
    """Most jobs are local and taxable; the other three are the exceptions somebody has to know
    about. A brand-new project has no model at all, so these have to come from this page.

    Read off freshModel().conditions rather than restated here, which is why EIGHT keys come back
    from a form that renders five of them: dye, joint_filler and remove_existing_jf joined the model
    on 2026-09-16 and are answered on the Takeoff step. They are in this assertion anyway, because
    this page writes their cells on every save and a default that drifted here would be the answer
    a brand-new project's workbook got.

    Mutation: default everything to false, and every beta bid quietly loses its sales tax — and
    with joint_filler flipped, every polish bid loses a kit per 3,500 sq ft."""
    # joint_filler moved to False on 2026-09-19, with index.js's own `def` and freshModel's
    # literal flipped together: the line charges a $500 kit per 3,500 sq ft, and leaving it on by
    # default put $2,500 nobody had chosen into a 17,500 SF bid. The two copies of this answer
    # MUST agree -- this screen writes Polish!E29 the instant any switch is touched, so a stale
    # True here would put the kit back into Kyle's workbook on the live intake path alone.
    assert ran["conditions"]["defaults"] == {
        "local": True, "prevailing_wage": False,
        "taxable": True, "remodel_tax": False, "bond": False,
        "dye": False, "joint_filler": False, "remove_existing_jf": False}
    # Local + Taxable on, the other four off — the live intake's defaults, which are how Kyle's
    # sheet ships. Bond off matches B78 shipping at zero.
    assert ran["conditions"]["freshRender"] == [
        ["prevailing_wage", False],
        ["taxable", True], ["remodel_tax", False], ["bond", False]]


@needs_node
def test_a_v1_model_still_has_its_conditions_read(ran):
    """A draft priced before the rework carries {areas: […]} with no `version`, and its conditions
    in the same shape. Defaults fill only what it does not state.

    Mutation: read conditions only when `version` is set, and every older beta project silently
    reverts to local + taxable — including the prevailing-wage ones."""
    assert ran["conditions"]["v1Render"][:3] == [
        ["prevailing_wage", True],
        ["taxable", True], ["remodel_tax", False]]
    # Bond is not in polish_estimate.conditions on a v1 draft and never was, so such a model
    # states nothing about it and it shows its documented default. It has no cell to come back
    # from either, so `false` is the whole of its story on an older draft.
    #
    # The three that moved are not in this list because they are not on this screen any more; what
    # a v1 draft does about THEM is migrateModel's generic backfill, pinned in
    # test_polish_markup_parity.test_a_v1_draft_opens_as_a_v2_model.
    assert ran["conditions"]["v1Render"][3:] == [["bond", False]]


@needs_node
def test_the_spreadsheet_cell_chips_are_gone(ran):
    """B4/B5/D5/B6/D6 were on the calculator's panel, where Kyle could check a field against the
    workbook. This page writes the draft, not the workbook, so a cell name here points at
    something it never touches."""
    assert ran["conditions"]["noCellChips"], "a toggle still names a worksheet cell"


# ── the three that moved, and the workbook cells they must still reach ───────
#
# THIS IS THE RISK THE 2026-09-16 MOVE CARRIES. Dye, joint filler and remove-existing used to be
# written into cell_values by this page's own `carry` loop, from this page alone. That loop is
# gone. Nothing on screen would notice if nothing had replaced it: the questions are still ASKED
# (on Takeoff), still SAVED (on the model) and still shown back there — and Polish!E25/E29/F29
# would quietly go blank in every workbook a save from THIS page touched. A blank Yes/No cell is
# not "No" to Kyle's formulas, it is whatever his IF() falls through to, so the downloaded bid
# would be wrong with every screen still right.
#
# What replaced the loop is B.conditionCellWrites, the one writer both screens call, driven by
# M.conditions. The probes below are round trips through the product: the answers are set the way
# the Takeoff step sets them, on the model, and the page is then saved for an UNRELATED reason.
@needs_node
def test_the_three_that_moved_still_write_their_cells_from_here(ran):
    """All three cells, both literals, out of a save this page made for another reason entirely.

    THE FIXTURES ARE THE ARGUMENT. `shipped` is how Kyle's sheet ships — joint filler on, the other
    two off. `flipped` is all three the other way, which puts Remove existing joint filler at YES
    while Joint filler is OFF: that is the combination the Takeoff step dims, and a dimmed switch's
    answer still has to reach the workbook, because dimming says "this moves no money here", not
    "nobody answered". `nothing` has joint filler and remove-existing both off, which is where
    F29's "No" is the write a tidy-up deletes on the grounds that it changes nothing.

    Mutation: make conditionCellWrites skip remove_existing_jf while joint_filler is off, or make
    it write only keys whose value is true. Either leaves a blank cell that Kyle's IF() does not
    read as "No", and every screen still shows the right answer."""
    assert ran["moved"]["shippedCells"] == {
        "Polish!E25": "No", "Polish!E29": "Yes", "Polish!F29": "No"}
    assert ran["moved"]["flippedCells"] == {
        "Polish!E25": "Yes", "Polish!E29": "No", "Polish!F29": "Yes"}, (
        "remove-existing's Yes did not reach the workbook while joint filler was off")
    assert ran["moved"]["nothingCells"] == {
        "Polish!E25": "No", "Polish!E29": "No", "Polish!F29": "No"}
    # WRITTEN AT ALL, which is a different claim from "equal to No". Once the key stops being
    # written, `undefined` is what every downstream reader sees, and it is falsy in exactly the
    # places "No" is — so the way this fails is invisible to a check that only compares values.
    cells = ["Polish!E25", "Polish!E29", "Polish!F29"]
    for which in ("shippedWritten", "flippedWritten", "nothingWritten"):
        assert ran["moved"][which] == cells, (
            "a condition cell stopped being written in the %r case: %r"
            % (which, ran["moved"][which]))


@needs_node
def test_the_three_that_moved_are_in_the_model_and_survive_the_read_back(ran):
    """THE INVERSION, and it is recorded here rather than left as a deleted test.

    Until 2026-09-16 this file asserted the OPPOSITE — that dye, joint_filler and
    remove_existing_jf must stay out of polish_estimate.conditions — and the reason was real:
    migrateModel() whitelists condition keys against freshModel().conditions and drops every other
    one, so storing a key that freshModel did not know about meant it looked saved and came back
    missing on the estimator's next visit.

    The move did not defeat that rule, it satisfied it. The three were ADDED to
    freshModel().conditions (bid-model.js), which is what a key needs in order to be storable
    at all, and only then moved onto the Takeoff step. So the old assertion is not wrong about the
    mechanism, it is out of date about the list — which is why this test names both and asserts the
    read-back rather than just the write. Renovation was never added to freshModel either, and it
    left the page entirely on 2026-09-23 rather than following these three onto the Takeoff step.

    Mutation: take the three back out of freshModel().conditions while leaving the Takeoff switches
    writing them. Every answer looks saved, and every one of them is gone on the next load."""
    keys = ["dye", "joint_filler", "remove_existing_jf"]
    assert ran["moved"]["inTheModel"] == keys, (
        "a moved condition never reached the model, so the Takeoff switch writes nowhere: %r"
        % ran["moved"]["inTheModel"])
    assert set(ran["moved"]["savedConditions"]) == set(ran["coreKeys"]), (
        "the save's model conditions are not the engine's key set: %r"
        % sorted(ran["moved"]["savedConditions"]))
    # The blob the page actually saved, run back through migrateModel the way the next visit does.
    # The `flipped` fixture is the one used here because all three of its answers are the opposite
    # of freshModel's, so a read-back that silently reverted to the defaults cannot pass.
    assert ran["moved"]["readBack"] == [
        ["dye", True], ["joint_filler", False], ["remove_existing_jf", True]], (
        "migrateModel dropped or reset a moved condition on the way back in: %r"
        % ran["moved"]["readBack"])


@needs_node
def test_the_three_that_moved_still_come_back_from_their_cells(ran):
    """A project that has cells and no model at all — one that came through the live intake — still
    arrives on this page with all three answered.

    Their read-back used to be a second loop, over CARRY_CONDITIONS, sitting beside the engine
    five's. It is one loop over CONDITION_CELLS now, which is what makes "the cell wins where there
    is one" true of all eight rather than of five.

    Mutation: hydrate only the keys this form renders. The three revert to freshModel's answers on
    arrival, and this page's own save then writes those defaults back over the estimator's."""
    assert ran["moved"]["hydrated"] == [
        # Polish!E25 Yes, Polish!E29 No, Polish!F29 Yes — every one the opposite of the default,
        # so a hydrate that never ran cannot produce this.
        ["dye", True], ["joint_filler", False], ["remove_existing_jf", True]]


@needs_node
def test_the_three_that_moved_still_move_no_money(ran):
    """A NEW RISK, not an old reassurance, and that is why this test grew rather than shrank.

    Until 2026-09-16 these three were physically incapable of changing the beta price: they were
    not on the model, and the model is what markupChain() is handed. They are on it now. So "they
    price nothing" stopped being a fact about the data shape and became a claim about the engine —
    one line of `if (cond.joint_filler)` away from being false, in the object the chain already
    reads.

    Proven over two saves this page really wrote, which differ in nothing but these three keys.
    Dye's beta price is a starred default assembly on the estimate screen, decided separately; a
    second charge for it here would double it.

    Mutation: add a joint-filler branch to markupChain. This goes red."""
    assert ran["moved"]["priceIdentical"], (
        "flipping the moved conditions moved the beta price — these are workbook cells, not "
        "inputs to this page's engine")
    # AND WITH THE ENGINE SIX THE OTHER WAY ROUND. Found by mutation, not by reasoning: the first
    # version of this test stayed GREEN with `cond.joint_filler` wired into the labor escalation,
    # because both saves have Prevailing wage on — flipping it is what triggers them — and the
    # branch was an OR with prevailing_wage. Pricing the same pair again with every engine
    # condition inverted removes that hiding place.
    assert ran["moved"]["priceIdenticalInverted"], (
        "markupChain read a moved condition behind another that happened to be on in the first run")
    assert ran["moved"]["priceTotal"] > 0, "the price probe priced nothing, so it proves nothing"
    # NOT A VACUOUS PAIR. The two saved condition sets have to really disagree about all three, or
    # "the price did not move" is a statement about two identical inputs.
    assert ran["moved"]["pricedInputsDiffer"] == [
        "dye", "joint_filler", "remove_existing_jf"], (
        "the two priced fixtures do not actually differ, so the comparison proves nothing: %r"
        % ran["moved"]["pricedInputsDiffer"])


@needs_node
def test_flipping_a_toggle_here_never_throws_away_the_caret(ran):
    """These are keyboard-reachable (role="switch", tabindex), and re-rendering the block throws
    away whatever the estimator had tabbed into. A browser walk found that class of bug once
    already — see the note in polish-intake.js; no unit test reaches for the keyboard unless it is
    written to.

    WHAT THIS REPLACED, and why it is not simply gone. Until 2026-09-16 the test here was
    test_flipping_joint_filler_puts_the_caret_back: Joint filler changed the SENTENCE inside the
    switch below it, so flipping it re-rendered the whole block, and the assertion was that the
    page put the caret back afterwards. Joint filler and its dependent both moved to the Takeoff
    step, and with them the only `needs` rule on this form — so there is no longer a switch here
    that CAN force that re-render, and a test driving it would be driving nothing.

    repaintCondition is gone from the source entirely now, not just unused: Renovation, the one
    entry that outlived the 2026-09-16 move, named no `needs` of its own either and left the page
    on 2026-09-23, so toggleCondition calls paintCondition directly -- there is no second path
    left to choose between. What is pinned now is what that leaves: a flip repaints one element
    in place, and the caret stays where the estimator put it.

    Mutation: make toggleCondition call renderConditions() instead of paintCondition(). The caret
    jumps off Local job, and nothing on screen looks wrong."""
    assert ran["caret"]["dependsOn"] == [], (
        "a condition on this form depends on another again — it will re-render the whole block on "
        "every flip, so put the caret-restore logic back and test it: %r"
        % ran["caret"]["dependsOn"])
    assert ran["caret"]["focusUnmoved"] == "cond-remodel_tax", (
        "flipping Taxable moved the caret off the switch the estimator had tabbed into")
    assert ran["caret"]["containerUntouched"], (
        "the whole conditions block was re-rendered to record one flip")
    assert ran["caret"]["elementRepainted"] == "sw", (
        "the cheap path did not repaint the element it was aimed at")


# ── clicking one ─────────────────────────────────────────────────────────────
@needs_node
def test_clicking_a_toggle_flips_the_model_and_queues_a_save(ran):
    """The page's own delegated click handler, fired at the element renderConditions produced.

    Mutation: paint the switch and forget the save. It looks completely right on screen and the
    flag is gone the moment the page is left."""
    t = ran["toggle"]
    assert t["flippedInTheModel"] is True, "the click never reached the model"
    assert t["debounced"], "the save is not queued on the 600ms timer the calculator uses"
    assert t["savedOnce"] and t["savedValue"] is True, (
        "the queued save does not carry polish_estimate.conditions.prevailing_wage")
    assert t["repaintedOn"] == "sw on" and t["repaintedAria"] == "true", (
        "the switch that was clicked does not show it — paintCondition addresses an element "
        "renderConditions never rendered")
    assert t["flipsBack"] is False and t["repaintedOff"] == "sw", (
        "a second click does not turn the condition back off")


@needs_node
def test_a_toggle_does_not_delete_the_takeoff(ran):
    """THE REGRESSION THIS PAGE COULD CAUSE. `takeoff`, `labor`, `areas` and the rest of the
    calculator's model live under the SAME `polish_estimate` key. Recording one toggle by writing
    {conditions: …} over the top of that object deletes a finished takeoff, silently, and nobody
    finds out until the bid comes back at zero.

    Mutation: `polish_estimate: {conditions: M.conditions}`."""
    t = ran["toggle"]
    assert json.loads(t["takeoffKept"]) == [
        {"assembly_id": "asm-sp", "assembly_name": "Salt & Pepper polish",
         "measurement": 12500, "unit": "SF"},
        {"assembly_id": "asm-edge", "assembly_name": "Edge grind",
         "measurement": 900, "unit": "LF"}], (
        "the takeoff rows did not survive flipping a toggle")
    assert json.loads(t["laborKept"]) == [
        {"id": "polishing", "label": "Polishing", "guys": 4, "days": 3, "rate": 32.2},
        {"id": "mockup", "label": "Mock-up", "guys": 3, "days": 0.5, "rate": 32.2},
        # Backfilled by migrateModel() at boot (#491's Travel row, added after this fixture's
        # labor array was written) — not something a toggle-save is expected to have dropped.
        {"id": "travel", "label": "Travel Labor", "guys": "", "days": "", "rate": 33,
         "unit": "hours", "guys_auto": True}], (
        "the labor rows did not survive flipping a toggle")
    assert t["versionKept"] == 2, "the model's version was dropped by an intake save"
    # And the three conditions nobody touched are still what they were.
    assert t["siblingConditions"] == [
        ["local", True], ["taxable", True], ["remodel_tax", False]]


@needs_node
def test_a_model_with_no_conditions_at_all_keeps_its_takeoff_too(ran):
    """The same merge, from the other direction: a draft whose polish_estimate holds only a takeoff
    has conditions ADDED to it, not substituted for it."""
    t = ran["takeoffOnly"]
    assert json.loads(t["takeoff"]) == [
        {"assembly_id": "asm-sp", "assembly_name": "Salt & Pepper polish",
         "measurement": 12500, "unit": "SF"},
        {"assembly_id": "asm-edge", "assembly_name": "Edge grind",
         "measurement": 900, "unit": "LF"}]
    assert json.loads(t["labor"]) == [
        {"id": "polishing", "label": "Polishing", "guys": 4, "days": 3, "rate": 32.2},
        {"id": "mockup", "label": "Mock-up", "guys": 3, "days": 0.5, "rate": 32.2},
        # Backfilled by migrateModel() at boot — see the sibling test above.
        {"id": "travel", "label": "Travel Labor", "guys": "", "days": "", "rate": 33,
         "unit": "hours", "guys_auto": True}]
    assert t["taxable"] is False, "the clicked toggle did not land"
    assert t["local"] is True, "the untouched defaults did not land alongside it"


@needs_node
def test_two_flips_in_one_window_send_one_save_carrying_both(ran):
    """Debounced, not dropped. Mutation: re-arm without merging, and the first flip is lost."""
    assert ran["toggle"]["coalesced"] == 1
    assert ran["toggle"]["coalescedBoth"], "one of the two flips never reached the server"


@needs_node
def test_the_beta_is_polish_and_the_city_is_kept_combined(ran):
    """`work_type` decides which estimate tab and which proposal template the tool uses, and the
    beta calculator is polish-only. `city_state` is the one field the estimate sheet (C3), the
    proposal's {{city_state}} and the tax lookup all read, so this form composes it the way the
    live intake does — including upper-casing a state typed in lower case."""
    assert ran["toggle"]["workType"] == "polish"
    assert ran["toggle"]["cityState"] == "Kansas City, KS"


@needs_node
def test_a_condition_answered_on_review_survives_a_trip_to_intake(ran):
    """THE BUG THIS PAIR EXISTS FOR, found by audit on 2026-09-15 and fixed the same day.

    The Review step gained clickable condition switches, and for one commit it wrote only
    `polish_estimate.conditions` — not the Yes/No cells. This page's adoptModel lets the CELL win
    over the model ("THE CELL WINS WHERE THERE IS ONE"), a rule that is only safe while every
    writer writes both, which its own comment says outright: "the cell can never be the staler of
    the two."

    So: turn Sales tax off on Review, then follow either of Review's OWN links to this page —
    remodelSource()'s "pick a county", or the Labor step's "Change it on the intake step" — and
    Epoxy!B6 still said "Yes", so the estimator got their old answer handed back. Touch anything
    here and save() wrote the model from it, making the revert permanent. A silently reverted
    `taxable` moves the bid by 9.475% of materials, on a screen whose job is to be trusted.

    The fix is that the Review step writes those cells too, through the one shared
    `B.conditionCellWrites` — see test_polish_estimate_page.test_the_save_writes_the_condition_
    cells_and_no_others for the other half.

    NOT A VACUOUS PAIR, and `revertsWhenCellNotWritten` is what proves it: the same visit with the
    cell left saying "Yes" — exactly what the buggy version produced — still reverts. If the
    cell-wins rule ever stops running, that counterexample goes false and this test says so
    instead of passing for the wrong reason.

    Mutation: drop the cell_values line from polish-estimate.js's saveSoon. The harness's
    `fromReview` blob stops being reachable in the product, and this test keeps passing on a
    fixture the product can no longer produce — which is why the estimate page owns the assertion
    that it writes them."""
    rt = ran["roundTrip"]
    assert rt["revertsWhenCellNotWritten"] is True, (
        "the cell-wins rule is not running, so the rest of this test proves nothing")
    assert rt["taxableOnScreen"] is False, "the switch showed the answer Review replaced"
    assert rt["model"] is False, "the model was overwritten from a cell that agreed with it"
    # And passing through — setting some OTHER condition — must not write the old answer back.
    assert rt["savedModel"] is False, "a later save put the reverted answer back on the model"
    assert rt["savedCell"] == "No", "a later save put the reverted answer back in the cell"
    assert rt["theOtherOneLanded"] is True, (
        "the visit did not actually save anything, so nothing was proved about what it preserved")


@needs_node
def test_a_stray_condition_key_invents_nothing(ran):
    """Only the five. Mutation: write whatever `data-cond` says, and a sixth key lands in the model
    where cellWrites() will never look for it."""
    assert ran["strayKey"]["unchanged"], "an unknown data-cond was written onto the model"
    assert ran["strayKey"]["armed"] == 0, "an unknown data-cond still queued a save"
    assert ran["strayKey"]["plainClickIsQuiet"], (
        "a click anywhere on the page queues a save, so ordinary clicking writes to the server")


# ── Continue ─────────────────────────────────────────────────────────────────
@needs_node
def test_continue_goes_to_the_beta_estimate_carrying_the_draft(ran):
    """shared.js's _WIZARD_PATH excludes the beta pages, so nothing stamps ?d= on this button for
    us — TW.withDraft has to.

    Mutation: a bare "/polish-estimate.html". On a test copy the stored id can still be the REAL
    project's, and Continue would walk the estimator back onto the live bid."""
    c = ran["continue_"]
    assert c["wired"], "the form has no submit handler at all"
    assert c["prevented"], "the submit is not intercepted, so the browser posts the form"
    assert c["navigated"] == ["/polish-estimate.html?d=proj-1"]


@needs_node
def test_continue_saves_before_it_leaves(ran):
    """Not on the 600ms timer: a navigation kills a pending debounce, and the toggle the estimator
    flipped a moment before pressing Continue would never be written."""
    c = ran["continue_"]
    assert c["savedBeforeLeaving"], "Continue navigates with the save still on the timer"
    assert c["savedConditions"], "the save on the way out carries no conditions"


# ── Will's bug: switching tabs loses everything typed ───────────────────────
@needs_node
def test_typing_a_named_field_arms_the_save_but_the_county_search_box_does_not(ran):
    """wire() bound a delegated click, the submit, and the county box -- and nothing else. The
    eight named text fields were pure DOM until Continue, so a step-nav tab or a reload lost
    every one of them. #county-input has no `name`: its keystrokes are a live search
    (onCountyInput already saves the picked county on its own), and an input listener that could
    not tell the two apart would fire a save on every character typed while searching.

    Mutation: delete the `if (form) form.addEventListener("input", ...)` line from wire() (or
    drop the `e.target && e.target.name` guard) and this fails — either nothing arms, or the
    county box starts saving too."""
    t = ran["typing"]
    assert t["wired"], "wire() still has no input listener on the form"
    assert t["armedOnNamedField"] == 1, "typing into a named field did not arm the 600ms debounce"
    assert t["savedFromTyping"] == 1, "the armed save never actually reached TW.setState"
    assert t["quietOnCountyInput"] == 0, (
        "the county search box armed a save too — every keystroke while searching would save")


@needs_node
def test_focusing_a_box_that_holds_zero_selects_it_so_typing_replaces_it(ran):
    """Walk 2026-10-06: typing 8000 into Polish floor SF gave 80000. No handler rewrites the box;
    the markup ships value="0" and a programmatic focus leaves the caret at 0, so the keys land
    in front of the zero. The focusin handler selects a lone "0" so the first key replaces it.

    Mutation: delete the focusin listener in wire() and this fails. A box holding a real figure
    must never be selected."""
    z = ran["zeroTrap"]
    assert z["wired"], "wire() has no focusin listener"
    assert z["zeroSelected"] == 1, "a box holding 0 was not selected on focus"
    assert z["typedSelected"] == 0, "a box holding a real figure was selected"


@needs_node
def test_leaving_the_page_flushes_a_pending_save_instead_of_losing_it(ran):
    """shared.js's own pagehide net (shared.js:513) only flushes a timer THIS page armed -- and
    before this fix, typing never armed one, so the net had nothing to catch. wire() now runs the
    save synchronously and forces the network PUT via TW.flushState() rather than trusting the
    600ms window to survive a tab close or step-nav click.

    Mutation: remove the pagehide handler (or its `if (!saveTimer) return;` guard so it fires a
    save from nothing) and this fails either way.

    AND THE FLUSH IS A KEEPALIVE REQUEST (X1, round 3, F5): flushState({ keepalive: true }). A plain
    request is dropped with the page that sent it, so leaving inside the 600 ms saved nothing at all.
    Mutation: call TW.flushState() with no argument. (tests/test_v2_new_estimate_test_flag.py runs the
    same exit through the real shared.js and requires the row on the server.)"""
    p = ran["pagehideFlush"]
    assert p["wired"], "polish-intake.js registers no pagehide handler at all"
    assert p["armedBeforeLeaving"] == 1, "typing did not arm a timer for pagehide to catch"
    assert p["savedSynchronously"] == 1, "pagehide did not push the pending save through"
    assert p["armedAfterLeaving"] == 0, "pagehide left the 600ms timer armed behind it"
    assert p["flushedTheNetwork"] == 1, "pagehide saved locally but never called TW.flushState()"
    assert p["flushedAsKeepalive"] == [True], "the pagehide flush is not a keepalive request: %r" % p["flushedAsKeepalive"]
    assert p["quietWhenNothingArmed"], (
        "leaving with nothing typed must not manufacture a save or a flush out of thin air")


@needs_node
def test_the_intake_tells_shared_js_when_its_own_pagehide_save_will_send_and_sends_even_if_its_save_throws(ran):
    """X1, round 4, F4. shared.js registers its own pagehide handler FIRST, and with the page's own timer and shared.js's both pending it
    sent the shared blob as it stood (the older copy) and then the page's handler saved and sent the newest: two keepalive PUTs of one
    draft, which a server can finish out of order and a browser counts against ONE 64 KiB budget (tests/test_v2_new_estimate_test_flag.py runs
    that through the real shared.js). So the page tells shared.js, through TW.pageSavesOnLeave, whether its own handler is about to save and
    send: while its timer is pending, and not otherwise (so shared.js still sends its own when the page has nothing pending).

    And because shared.js stands down on the page's word, the handler must not be able to fail before it has asked for the flush: a save that
    throws on the way out still sends what is pending (try ... finally), or nothing would be sent at all.

    Mutations: do not register the check (or register one that is always true, or always false); let a throwing save skip the flush."""
    p = ran["pagehideFlush"]
    lc = p["leaveCheck"]
    assert lc["registered"], "the page never tells shared.js that its own pagehide handler saves and sends"
    assert lc["armed"] is True, "the page says its pagehide handler will send nothing while its save is pending: %r" % (lc, )
    assert lc["afterLeaving"] is False and lc["quiet"] is False, (
        "the page says its pagehide handler will send when it has nothing pending, so shared.js would stand down and nothing would be sent: %r" % (lc, ))
    t = p["whenTheSaveThrows"]
    assert t["threw"] and t["flushed"] == 1 and t["asKeepalive"] == [True], (
        "a save that threw on the way out left what was pending unsent: %r" % (t, ))


@needs_node
def test_a_refused_cross_tab_write_now_tells_the_estimator(ran):
    """shared.js silently refuses a write when another browser tab has re-stamped the shared
    localStorage blob onto a different draft — a console.warn only, invisible to an estimator, and
    a literal match for "switches to a different tab and it doesn't save." paintSaveBlocked()
    surfaces TW.saveBlocked() into its own #save-note element, deliberately separate from
    #sandbox-note (the test-copy identity banner set once at boot, which this must never
    overwrite).

    Mutation: make paintSaveBlocked a no-op, or have it write into #sandbox-note instead, and this
    fails."""
    s = ran["saveBlockedNote"]
    assert s["shownWhenBlocked"], "a refused save leaves no visible warning"
    assert s["textMentionsAnotherTab"], "the warning doesn't explain what happened"
    assert s["hiddenWhenNotBlocked"], "the warning stays shown even once a save actually lands"


# ── the sandbox settles first ────────────────────────────────────────────────
@needs_node
def test_nothing_renders_before_the_sandbox_has_settled(ran):
    """The whole point of the beta sandbox: this page opens on whatever project you came from and
    saves a toggle within a second of the first click, so it must not have a toggle to click until
    it knows which draft it may write to.

    Mutation: render the form first and enter the sandbox after. On screen it looks identical, and
    a fast click writes a condition onto a live customer bid."""
    b = ran["bootOrder"]
    assert not b["anyPaintBeforeSandbox"], (
        "the page rendered before the sandbox was even asked: %r" % b["log"])
    assert b["sandboxFirst"], "the first paint happens before the sandbox settles: %r" % b["log"]
    assert b["loadingHidden"] and b["mainShown"], "the form is never revealed at all"
    assert b["repointedAfterSandbox"], (
        "the step links are stamped with the draft id BEFORE the sandbox may have moved the page "
        "onto a test copy, so they would carry the real project's id")


@needs_node
def test_a_sandbox_that_could_not_settle_stops_the_page(ran):
    """enterSandbox returns false when it could not decide safely. Rendering the form anyway would
    offer an estimator a box to type a real customer's job into.

    Mutation: ignore the return value."""
    s = ran["bootOrder"]["stopped"]
    assert s["renders"] == [], "the page rendered after the sandbox refused: %r" % s["renders"]
    assert s["mainStillHidden"], "the form was revealed after the sandbox refused"
    assert s["noListeners"], "click handlers were wired even though the draft was never settled"
    assert s["formNeverRead"] and s["nothingSaved"] == 0


@needs_node
def test_the_page_renders_the_copy_the_sandbox_moved_it_onto(ran):
    """The sandbox can switch this page onto a test copy mid-boot. Rendering the copy with the real
    project's values still in the boxes is the same silent mix-up in the other direction.

    Mutation: hydrate from the blob read before enterSandbox ran."""
    c = ran["copyAdopted"]
    assert c["hydratedFrom"] == "Nearman Creek (beta test)", (
        "the form was filled from the project that was clicked, not the copy being edited")
    assert c["hydratedIntoTheForm"], "writeForm was handed something that is not the form"
    assert c["projLine"] == "Nearman Creek (beta test) · Bonner Springs, KS"
    assert c["rendered"][:3] == [
        ["prevailing_wage", False],
        ["taxable", True], ["remodel_tax", False]], (
        "the toggles show the source project's conditions, not the copy's")
    # And the cell-borne answer is re-read from the COPY's cell_values on the same pass --
    # adoptModel reassigns the model on every boot, because a page that switched drafts mid-boot
    # and left the old one in place would mix the copy's answers with the source project's.
    #
    # JOINT FILLER IS WHERE THIS SHOWS. It came off this form on 2026-09-16 and comes back onto
    # M.conditions instead, where nothing on this page renders it -- so its half of the re-read is
    # invisible here and has to be asserted against the model, or the copy would quietly inherit
    # the source project's joint filler and write it into the copy's workbook. Polish!E29 says "No"
    # on the copy, the opposite of freshModel's default, so this cannot pass by accident.
    assert c["rendered"][3:] == [["bond", False]]
    assert c["modelConds"]["joint_filler"] is False, (
        "the model kept the source project's joint filler after the sandbox switched drafts — "
        "Polish!E29 on the COPY says No")
    # The engine four on the model came from the copy too, and the three moved ones that the copy
    # says nothing about fall back to freshModel's answers rather than to the source project's.
    assert c["modelConds"] == {
        "local": False, "prevailing_wage": False, "taxable": True,
        "remodel_tax": False, "bond": False,
        "dye": False, "joint_filler": False, "remove_existing_jf": False}
    assert json.loads(c["savedTakeoff"]) == [{"area": "Copy bay", "sf": 500}], (
        "a save after the switch wrote the wrong draft's takeoff")
    assert c["savedRemodel"] is True


@needs_node
def test_every_pill_link_carries_the_draft_the_page_settled_on(ran):
    """The REAL frontend/js/polish-sandbox.js, run over the anchors parsed out of this page, after
    shared.js's own rule (read out of shared.js, so the two cannot drift) has had its turn.

    Two halves, and both are load-bearing. shared.js stamps the three wizard pages with the id the
    page opened on and skips the beta pages entirely — _WIZARD_PATH does not list them. So "2 ·
    Estimate" leaves this page with NO ?d= unless the sandbox gives it one, and the other two leave
    it carrying the id the estimator arrived with, which on a test copy is the real project's."""
    p = ran["pills"]
    # NOT VACUOUS, and said out loud because for one afternoon it nearly was. Every list below is
    # derived from this page's markup, and the harness used to slice the pills out with a pair of
    # bare indexOf calls: when the step row's markup changed, both missed, `slice(-1, -1)` returned
    # "", `raw` came back empty, and the harness did not crash. `withNoDraft == stampedBySharedJs`
    # would then have been [] == [] and reported green. The harness now throws on a missed slice;
    # this is the same guard on the test's side of the boundary, so neither half can go quiet alone.
    assert all(p.values()), "the harness handed back an empty pill list: %r" % p
    assert p["raw"] == ["/polish-estimate.html", "/generate.html", "/proposal-review.html",
                        "/done.html"]
    assert p["stampedBySharedJs"][0] == "/polish-estimate.html", (
        "shared.js has started stamping the beta pages; if _WIZARD_PATH now covers them this test "
        "and the sandbox's BETA_PATH rule both want revisiting")
    assert p["afterSandbox"] == [
        "/polish-estimate.html?d=proj-1-beta",
        "/generate.html?d=proj-1-beta",
        "/proposal-review.html?d=proj-1-beta",
        "/done.html?d=proj-1-beta"], (
        "a step link still points somewhere other than the draft this page settled on: %r"
        % p["afterSandbox"])
    assert p["withNoDraft"] == p["stampedBySharedJs"], (
        "with no draft id at all the links were rewritten anyway")


@needs_node
def test_the_bid_date_defaults_to_today_without_overwriting_one(ran):
    """Same default as the live intake, so nobody has to think about it — and a date already on the
    draft is left exactly as it is."""
    assert len(ran["bidDate"]["defaulted"]) == 10 and ran["bidDate"]["defaulted"][4] == "-", (
        "the bid date default is not an ISO yyyy-mm-dd value: %r" % ran["bidDate"]["defaulted"])
    assert ran["bidDate"]["keptWhatWasThere"] == "2026-12-24"


# ── the county, and the real remodel-tax rate ────────────────────────────────
#
# WHAT HANZ ASKED FOR, 2026-08-18: "For the Remodel tax please use the real state tax or city tax,
# DONT USE 10%."
#
# Kyle's workbook hardcodes the remodel tax at 10% (Polish!B75). That is not a real rate anywhere.
# Kansas charges sales tax on commercial remodel LABOR at the state rate plus the county portion
# only — 6.5% + 1.475% = 7.975% in Johnson County, less in most others — and the live estimating tool
# has looked it up per county since 2026-06-02. markupChain() now takes `remodel_rate` as an input,
# so the beta intake is where that rate comes from.
#
# ONE OPEN QUESTION, DELIBERATELY NOT DECIDED HERE. markupChain documents `null` ("nobody has said
# which county" → stand the Kansas state rate up) and an explicit `0` ("we know, and it is nothing":
# Missouri exempts remodel labor) as different inputs. js/polish-estimate.js hands it
# `B.num(state.county_remodel_rate)`, which flattens both to 0. The harness reports BOTH numbers —
# `enginePct.raw` and `enginePct.asWired` — so the divergence is visible instead of averaged away.
# The assertions below pin only what is not in question: a Kansas job is charged its county's real
# rate, and a Missouri job is not charged a Kansas one.
@needs_node
def test_the_county_list_comes_from_the_api_and_never_from_the_page(ran):
    """backend/reference_tax.py is the county table, pulled county-by-county out of the KS DOR
    Address Tax Rate Locator. A copy of it inside the page would be a second table to keep in step
    with the DOR — silently wrong the first time a county changes its portion.

    Executed rather than grepped: the page is asked to search BEFORE the fetch resolves, and again
    with reference data down. A hardcoded list would answer both."""
    assert ran["county"]["searchedBeforeTheListArrived"] == 0, (
        "the search box matched rows before /api/reference/counties had answered, so the county "
        "table is baked into the page")
    assert ran["countyHydrated"]["searchWithReferenceDataDown"] == 0, (
        "the search still returns rows with reference data down — there is a fallback table in "
        "the page")
    assert ran["county"]["fetched"], "the page never fetched the county list at all"
    for f in ran["county"]["fetched"]:
        assert f["url"] == "/api/reference/counties", (
            "the page fetched something other than the reference endpoint: %r" % f["url"])
        assert f["headers"] is not None, (
            "the fetch carries no headers, so it goes out without the bearer token and 401s")


@needs_node
def test_picking_a_kansas_county_writes_the_four_keys_the_live_screen_writes(ran):
    """THE CONTRACT. `county`, `county_tax_rate`, `county_remodel_rate`, `county_notes` are the live
    estimate screen's own keys, in its own "<Name> County, ST" shape, so a project that picked its
    county on either screen is understood by both — js/polish-estimate.js reads
    `county_remodel_rate` off the draft without caring which screen set it.

    The expected rate is read out of backend/reference_tax.py by the harness, not retyped here: a
    fixture with an invented rate would keep passing after the table it pins had changed.

    Mutation: write the rate under `remodel_rate`, or store the bare county name. The pick looks
    perfect on screen and the estimate page prices at the state fallback for ever."""
    keys = ran["county"]["keys"]
    table = ran["johnsonKs"]
    assert keys == {
        "county": "Johnson County, KS",
        "county_tax_rate": table["rate"],
        "county_remodel_rate": table["remodel_rate"],
        "county_notes": table["notes"],
    }, "the four draft keys are not the live screen's: %r" % keys
    assert keys["county_remodel_rate"] == 0.07975, (
        "Johnson County, KS is not charging the KS DOR's 7.975%")
    # Priced through the real engine, both the way its contract reads and the way the estimate page
    # calls it. A real rate survives either, which is why this is the case that must be exact.
    assert ran["county"]["enginePct"] == {"raw": 0.07975, "asWired": 0.07975}, (
        "the rate this page wrote does not reach the bid as 7.975%: %r"
        % ran["county"]["enginePct"])


@needs_node
def test_both_johnson_counties_are_offered_because_they_charge_different_rates(ran):
    """There is a Johnson County in Kansas and a Johnson County in Missouri, and they are not the
    same bid. The picker has to show both and say which is which.

    Mutation: match on name only and take the first hit — every Johnson County job in Overland Park
    gets priced as Warrensburg."""
    assert ran["county"]["offeredForJohnson"] == [
        ["Johnson County, MO", "remodel labor exempt"],
        ["Johnson County, KS", "remodel 7.975%"]], (
        "the two Johnsons are not both offered, with their rates: %r"
        % ran["county"]["offeredForJohnson"])
    assert ran["county"]["clicked"] == "Johnson County, KS", "the harness clicked the wrong row"


@needs_node
def test_choosing_a_county_does_not_delete_the_takeoff(ran):
    """THE MERGE, from the county's direction. A pick rides the same debounced save as everything
    else on this page, and that save PUTs the whole blob — including `polish_estimate`, where the
    calculator's finished takeoff and labor rows live.

    Mutation: write the four keys with a setState that drops polish_estimate, and choosing a county
    deletes a finished takeoff. Nobody finds out until the bid comes back at zero."""
    c = ran["county"]
    assert json.loads(c["takeoffKept"]) == [
        {"assembly_id": "asm-sp", "assembly_name": "Salt & Pepper polish",
         "measurement": 12500, "unit": "SF"},
        {"assembly_id": "asm-edge", "assembly_name": "Edge grind",
         "measurement": 900, "unit": "LF"}], "the takeoff did not survive picking a county"
    assert json.loads(c["laborKept"]) == [
        {"id": "polishing", "label": "Polishing", "guys": 4, "days": 3, "rate": 32.2},
        {"id": "mockup", "label": "Mock-up", "guys": 3, "days": 0.5, "rate": 32.2},
        # Backfilled by migrateModel() at boot — see the toggle test above.
        {"id": "travel", "label": "Travel Labor", "guys": "", "days": "", "rate": 33,
         "unit": "hours", "guys_auto": True}], (
        "the labor rows did not survive picking a county")
    assert c["versionKept"] == 2, "the model's version was dropped by a county pick"
    # All EIGHT of the model's conditions, not just the five this form renders. Since 2026-09-16
    # the model also carries dye, joint_filler and remove_existing_jf, answered on the Takeoff
    # step — and a county pick is exactly the kind of unrelated save that would drop them if it
    # wrote the model from this page's own list instead of merging into what was there.
    assert c["conditionsKept"] == {
        "local": True, "prevailing_wage": False,
        "taxable": True, "remodel_tax": False, "bond": False,
        "dye": False, "joint_filler": False, "remove_existing_jf": False}, (
        "the job conditions did not survive picking a county")
    assert c["debounced"] and c["savedOnce"], (
        "a pick does not go through the page's own 600ms debounce, so it either writes on every "
        "keystroke or not at all")


@needs_node
def test_a_missouri_county_is_left_without_a_remodel_rate_and_says_why(ran):
    """Missouri rows carry no `remodel_rate`, and that is CORRECT rather than missing data: MO taxes
    the contractor on materials and leaves remodel labor exempt. So the key stays null instead of
    being filled in with a Kansas number, and the note says the rule out loud.

    Also the search that found it: "warrensburg" is a TOWN, matched out of the county's notes,
    because nobody writes the county on a drawing set.

    Mutation: fall back to the state rate when a row has no remodel_rate, and every Missouri bid
    quietly grows a Kansas tax."""
    mo = ran["countyMo"]
    assert mo["offered"] == [["Johnson County, MO", "remodel labor exempt"]], (
        "searching the notes for a town did not find its county: %r" % mo["offered"])
    assert mo["keys"]["county"] == "Johnson County, MO"
    assert mo["keys"]["county_remodel_rate"] is None, (
        "a Missouri county was given a remodel rate: %r" % mo["keys"]["county_remodel_rate"])
    for note in (mo["noteWithRemodelOff"], mo["noteWithRemodelOn"]):
        assert "generally exempt" in note, (
            "the note does not say Missouri remodel labor is generally exempt: %r" % note)
    assert "turn it off for a missouri job" in mo["noteWithRemodelOn"].lower(), (
        "with Remodel tax left on for a Missouri job the note gives no instruction: %r"
        % mo["noteWithRemodelOn"])
    # What the bid is actually charged today, priced through the real engine off the key this page
    # wrote. The number that must not appear here is the Kansas one.
    assert mo["enginePct"]["asWired"] == 0, (
        "a Missouri job is being charged a remodel rate of %r — see the note above this section "
        "about null vs 0; if polish-estimate.js starts handing markupChain the raw key, a Missouri "
        "county has to be written as 0 here rather than null" % mo["enginePct"]["asWired"])


@needs_node
def test_remodel_tax_with_no_county_names_the_kansas_state_rate(ran):
    """The engine stands the Kansas state rate up when the remodel toggle is on and nobody has said
    which county. The page has to name that rate, because the estimator is about to price a job on
    it — and the alternative they would otherwise assume is the workbook's 10%.

    Mutation: leave the field silent. The bid is 6.5% and every estimator who knows the sheet reads
    it as 10%."""
    fb = ran["countyFallback"]
    assert "6.5%" in fb["note"], (
        "the fallback note does not name the Kansas state rate: %r" % fb["note"])
    assert "no county" in fb["note"].lower(), (
        "the note does not say that no county has been picked: %r" % fb["note"])
    assert fb["keys"] == {"county": "", "county_tax_rate": None,
                          "county_remodel_rate": None, "county_notes": ""}, (
        "a county nobody picked was invented on the draft: %r" % fb["keys"])
    assert fb["field"]["clearShown"] is False, "there is a Clear button with nothing to clear"
    # The rate the note promises is the engine's own fallback, and the engine's constant is the same
    # 6.5% the server's reference table calls the Kansas state rate.
    from reference_tax import KS_STATE_RATE
    assert ran["ksStateRate"] == KS_STATE_RATE == 0.065, (
        "js/bid-model.js and backend/reference_tax.py disagree about the Kansas state rate, "
        "so the note names a rate the bid does not use: %r vs %r"
        % (ran["ksStateRate"], KS_STATE_RATE))
    assert fb["enginePct"]["raw"] == KS_STATE_RATE, (
        "the engine does not fall back to the Kansas state rate for the keys this page wrote")


@needs_node
def test_the_note_says_when_the_county_is_not_affecting_the_price_yet(ran):
    """The county only moves money when Remodel tax is on. Saying so is what stops an estimator
    picking a county, seeing the total not budge, and assuming the field is broken.

    Mutation: print the rate and nothing else."""
    off = ran["county"]["field"]["note"]
    assert "7.975%" in off and "Johnson County, KS" in off, (
        "the note does not say which rate the picked county would use: %r" % off)
    assert "not affecting the price yet" in off, (
        "with Remodel tax off the note does not say the county is not affecting the price: %r" % off)
    on = ran["county"]["noteWithRemodelOn"]
    assert "7.975%" in on and "not affecting the price" not in on, (
        "with Remodel tax on the note still says the county is doing nothing: %r" % on)
    nothing = ran["countyFallback"]["noteWithRemodelOff"]
    assert "not affecting the price yet" in nothing, (
        "with no county and Remodel tax off the field says nothing useful at all: %r" % nothing)


@needs_node
def test_nothing_this_page_renders_offers_the_workbooks_ten_percent(ran):
    """Hanz, verbatim: "DONT USE 10%". Not as the rate, not as an option, not as a leftover of the
    sheet's own wording — this page is where an estimator decides what the remodel tax is, and 10%
    being visible anywhere on it is the instruction being ignored.

    Checked over everything the page painted in every scenario in the harness, not over the source:
    the string that matters is the one an estimator can read."""
    painted = ran["rendered"]
    assert painted, "the harness collected no rendered output, so this test is vacuous"
    offenders = [s for s in painted if "10%" in s]
    assert offenders == [], "the page rendered the workbook's 10%%: %r" % offenders
    # And the check is looking at real output: the rates that SHOULD be there are.
    joined = " ".join(painted)
    assert "7.975%" in joined, "no county rate was rendered anywhere — the sweep above is vacuous"
    assert "6.5%" in joined, "the Kansas state fallback was never rendered"


@needs_node
def test_the_county_is_hydrated_from_the_draft_on_load(ran):
    """A project that picked its county on the LIVE estimate screen has to show that county here.
    Otherwise the estimator picks one a second time, and the second pick is the one that counts.

    Read off the DRAFT, not out of the API: with reference data down the field still shows it, which
    is the difference between "reference data is unavailable" and "your county was lost".

    Mutation: hydrate from the county list by matching names, and the field is empty on every load
    until the fetch lands."""
    h = ran["countyHydrated"]
    assert h["field"]["input"] == "Wyandotte County, KS", (
        "the county on the draft is not in the field: %r" % h["field"]["input"])
    assert "7.5%" in h["field"]["note"], (
        "the hydrated county's rate is not on screen: %r" % h["field"]["note"])
    assert h["field"]["clearShown"] is True, "a hydrated county cannot be cleared"
    assert h["field"]["resultsHidden"] is True, "the search list is open before anybody typed"
    assert h["withReferenceDataDown"] == "Wyandotte County, KS", (
        "the field is empty when /api/reference/counties is down, so a project looks like it lost "
        "its county")
    # THE CLOBBER. Every save on this page PUTs the whole blob, so a county set on the other screen
    # has to be written back by a save this page makes for an entirely unrelated reason.
    assert h["keysAfterAnUnrelatedToggle"] == {
        "county": "Wyandotte County, KS", "county_tax_rate": 0.01,
        "county_remodel_rate": 0.075, "county_notes": "KCK, Bonner Springs."}, (
        "flipping an unrelated toggle wiped the county the live estimate screen had set: %r"
        % h["keysAfterAnUnrelatedToggle"])


@needs_node
def test_the_search_is_keyboard_usable_and_enter_never_leaves_the_page(ran):
    """The input lives INSIDE the form, and the form's submit handler navigates to the estimate. So
    Enter on a highlighted row has to be swallowed — otherwise choosing a county with the keyboard
    leaves the page instead, carrying whatever was there before.

    Mutation: drop the preventDefault. With a mouse it is perfect; with a keyboard it walks the
    estimator to step 2 mid-search."""
    k = ran["countyKeyboard"]
    assert k["openedOnTyping"], "typing does not open the list"
    assert k["highlightSteps"] == [0, 1, 0, 1, 1], (
        "the arrow keys do not walk the rendered rows: %r" % k["highlightSteps"])
    assert k["preventedDefaults"] == 5, (
        "an arrow or Enter reached the page unprevented — Enter submits the form and the arrows "
        "move the caret instead of the cursor")
    assert k["picked"] == "Johnson County, KS", (
        "Enter did not choose the highlighted row: %r" % k["picked"])
    assert k["savedOnce"] and k["closedAfterPick"] is True
    assert k["navigated"] == [], (
        "choosing a county with the keyboard navigated to %r" % k["navigated"])
    assert k["escapeClosed"] is True and k["escapeSaved"] == 0, (
        "Escape either leaves the list open or writes something")
    assert k["escapeRestoredTheField"] == "Johnson County, KS", (
        "an abandoned search left its typed text in a field whose draft says a different county — "
        "the field would be naming the wrong county: %r" % k["escapeRestoredTheField"])


@needs_node
def test_clear_puts_the_four_keys_back_the_way_a_project_with_no_county_has_them(ran):
    """A wrong county is a wrong price, so it has to be removable — and removing it has to write,
    not just blank the box.

    Mutation: clear the input and leave countyPick alone. The screen says no county and the bid is
    still priced on the old one."""
    c = ran["countyClear"]
    assert c["keys"] == {"county": "", "county_tax_rate": None,
                         "county_remodel_rate": None, "county_notes": ""}, (
        "Clear did not write the county away: %r" % c["keys"])
    assert c["field"]["input"] == "" and c["field"]["clearShown"] is False
    assert "not affecting the price yet" in c["field"]["note"], (
        "after Clear the note still describes a county: %r" % c["field"]["note"])


@needs_node
def test_the_list_closes_on_a_click_away_and_not_on_a_click_into_it(ran, html):
    """Clicking back into the box the estimator is typing in must not shut the list they are
    choosing from. Marked with an attribute rather than measured against the element, because a
    click lands on the row's inner span as often as on the row.

    The stand-in in the harness sets that attribute, so the page's own markup is pinned here — a
    fixture agreeing with itself would prove nothing."""
    assert 'id="county-input"' in html and "data-county-keep" in html, (
        "the county field carries no data-county-keep, so every click on it closes the list")
    field = html[html.index('id="county-field"'):html.index('id="county-note"')]
    assert field.count("data-county-keep") == 2, (
        "data-county-keep is not on both the input and the results box: %r" % field)
    o = ran["countyOutside"]
    assert o["openAfterClickingTheBox"], "clicking into the search box closes its own list"
    assert o["closedAfterClickingAway"] is True, "clicking elsewhere leaves the list open"
    assert o["inputAfterClickingAway"] == "", (
        "an abandoned search stayed in the box, where it reads as a chosen county: %r"
        % o["inputAfterClickingAway"])
    assert o["savedNothing"] == 0, "closing the list queued a save"


@needs_node
def test_the_offered_list_is_typed_down_rather_than_scrolled(ran):
    """Every row in the table matches "county". Offering all thirty-odd of them is a scroll, and the
    estimator knows the name — they type it."""
    assert ran["county"]["cappedRows"] == ran["county"]["cap"] == 12, (
        "the picker offered %r rows for a search that matches everything"
        % ran["county"]["cappedRows"])


# ── the static shell ─────────────────────────────────────────────────────────
# Legitimately source-level: these are facts about the page's <head> and <nav>, not behaviour.
def test_the_page_carries_no_inline_script(html):
    """The CSP refuses inline <script> and onclick=, and the refusal is silent — the page renders
    and then nothing works, which reads exactly like a logic bug."""
    for chunk in html.split("<script")[1:]:
        head, _, body = chunk.partition(">")
        if "src=" in head:
            continue
        assert not body.split("</script>")[0].strip(), "inline <script> block"
    assert "onclick=" not in html.lower()


def test_the_sandbox_loads_before_the_page_script(html):
    """polish-intake.js reads window.TWPolishSandbox as it runs. Loaded the other way round it is
    undefined, boot() throws on its first line, and the page renders a loading message for ever.

    Mutation: swap the two tags."""
    assert "/js/polish-sandbox.js" in html, "the page never loads the sandbox at all"
    assert html.index("/shared.js") < html.index("/js/polish-sandbox.js"), (
        "the sandbox module reads TW.* as it runs")
    assert html.index("/js/polish-sandbox.js") < html.index("/js/polish-intake.js")


def test_the_page_loads_no_formula_engine(html):
    """It writes eight text boxes and five toggles onto a draft. HyperFormula is a megabyte off a
    CDN plus a whole workbook load, and it belongs to the calculator.

    Read past the comments, which say the same thing in words."""
    markup = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    assert "hyperformula" not in markup.lower(), "the beta intake form loads a formula engine"
    assert "xl-core.js" not in markup, "the beta intake form loads the workbook helpers"
    srcs = re.findall(r'<script[^>]*src="([^"]+)"', markup)
    # polish-verbal.js joined the list on 2026-08-25 — the verbal intake panel. It is browser
    # dictation (Web Speech API, no library) plus one fetch, and it loads AFTER polish-intake.js
    # because it calls window.TWPolishIntake.applyVerbal, which that file publishes as it boots.
    # The order is asserted, not just the membership: swapped, the panel would find no hook and
    # silently fill nothing.
    # /js/icons.js is FIRST, ahead of auth.js: the sidebar auth.js draws asks it for every glyph
    # in the rail. See the house rule at the top of frontend/js/icons.js.
    # /js/reveal.js (2026-10-30) sits alone in <head>: it holds the page-to-page cross-fade and must
    # hear `pagereveal`, which fires before the first frame (test_wizard_page_fade.py).
    assert srcs == ["/js/reveal.js", "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.45.0",
                    "/js/icons.js", "/auth.js", "/shared.js", "/js/excel-math.js", "/js/work-types.js",
                    "/js/intake-scope.js",
                    "/js/markup-core.js", "/js/bid-profiles.js", "/js/bid-engine.js",
                    "/js/bid-model.js", "/js/address-lookup.js",
                    "/js/polish-sandbox.js", "/js/county-picker.js",
                        # 2026-10-13: fills the county box from the job address. After the picker it drives.
                        "/js/county-autofill.js",
                    # 2026-10-12: shows the Drawings & specs box only for a GC. BEFORE polish-intake.js,
                    # which calls window.TWAudienceBox.sync() once it has filled the Audience radios.
                    "/js/audience-box.js", "/js/polish-intake.js",
                    "/js/polish-verbal.js"], (
        "the page's script list has changed: %r" % srcs)
    # bid-model is the model's shape and the condition keys, NOT a formula engine: no CDN, no
    # workbook fetch. It is here because this page writes the model the calculator prices, and the
    # version it stamps is what routes a resumed project back to this intake.
    assert html.index("/js/bid-model.js") < html.index("/js/polish-intake.js"), (
        "`var B = window.TWBidModel` runs at parse time")
    # work-types is the model's second dependency AND this page's own: `var T = window.TWWorkTypes` runs
    # at parse time too, and so does the sandbox's read of the cells a test copy keeps.
    assert html.index("/js/work-types.js") < html.index("/js/bid-model.js") < html.index("/js/polish-sandbox.js"), (
        "the vocabulary has to load before the model, and both before the sandbox")


def test_the_step_row_says_where_you_are_and_where_the_beta_goes(html):
    """Four pills, Intake current, and step 2 pointing at the BETA calculator rather than the
    spreadsheet screen — which is the confusion Hanz reported on 2026-08-11 ("it leads me to the
    excel sheet still").

    Re-expressed on 2026-09-10 against the live intake's shared `.progress` / `.step.active` shell,
    which this page adopted in place of its own `<nav class="steps">` / `<span class="on">`. Every
    claim above is unchanged; only the class names the shell uses are. The pills MUST carry
    `.progress` specifically: auth.js finds them by `pageHeader.querySelector(".progress")` and
    folds them into its one-line header, and a renamed container would silently leave them behind
    in a `header.topbar` whose children it then replaces."""
    nav = html[html.index('<div class="progress">'):html.index("</header>")]
    assert '<span class="step active">1 · Intake</span>' in nav, (
        "the Intake pill is not the current page")
    assert 'href="/polish-estimate.html">2 · Estimate' in nav, (
        "step 2 does not point at the beta calculator")
    assert 'href="/generate.html">3 · Generate Files' in nav
    assert 'href="/proposal-review.html">4 · Proposal' in nav
    assert 'href="/done.html">5 · Files' in nav
    assert nav.count("<a ") == 4, "an unexpected number of links in the step row"


def test_the_page_says_it_is_the_beta_and_a_separate_form(html):
    """Two intake forms is a surprise unless the page says so. Hanz: "Intake form of Beta and
    Active projects should be separate for now, since this is for testing.\""""
    assert '<span class="beta">BETA</span>' in html, "there is no BETA badge"
    assert "separate from the live intake" in html, (
        "the page never says it is separate from the live intake form")


def test_there_is_somewhere_for_the_sandbox_notice_to_render(html):
    """showCopyNote/showDirectNote are null-guarded, so a missing container is not a crash — it is
    a page that quietly stops telling the estimator it moved them onto a test copy."""
    assert 'id="sandbox-note"' in html
    assert 'id="loading"' in html, (
        "enterSandbox reports a stop it cannot recover from into #loading; without one, the page "
        "would sit on a blank screen with no explanation")


# ── the seam with the calculator ──────────────────────────────────────────────
# These two are the only tests that span both beta pages, and they exist because the seam was
# genuinely broken: on a brand-new project this page wrote `polish_estimate: {conditions: …}` with
# no version, and BOTH readers of that blob mishandled it without saying anything.
@needs_node
def test_a_brand_new_project_is_saved_as_a_model_the_calculator_can_read(ran):
    """The round trip, executed: what this page saved, read back through the real
    bid-model.js that the calculator prices with.

    THE BUG: a version-less blob fell through migrateModel's v2 and v1 branches to `return fresh`,
    so the estimator set prevailing wage and taxable here, clicked Continue, and the calculator
    priced the job at standard rates with sales tax on — while this screen still showed both
    switches the way they had left them. Nothing on either page said a word.

    Mutation: drop the `B.migrateModel(existing)` call in save() back to `Object.assign({}, existing)`
    and these conditions come back as the defaults."""
    seam = ran["seam"]
    assert seam["savedVersion"] == 2, (
        "the beta intake saved a model with no version stamp; the calculator reads that as "
        "unrecognised and replaces the estimator's conditions with defaults")
    assert seam["savedConditions"]["prevailing_wage"] is True
    assert seam["savedConditions"]["taxable"] is False
    assert seam["readBackConditions"] == seam["savedConditions"], (
        "the calculator did not read back the conditions this page saved: %r vs %r"
        % (seam["readBackConditions"], seam["savedConditions"]))


@needs_node
def test_a_brand_new_project_is_flagged_for_the_beta_intake_on_resume(ran):
    """backend/drafts.py._polish_beta() decides which intake a project reopens on by reading
    `data.polish_estimate.version`, which PostgREST hands back as TEXT.

    Without the version stamp a project CREATED in the beta reopened on the live spreadsheet
    intake — the exact complaint that started this work, in the other direction."""
    from drafts import _polish_beta
    assert _polish_beta(ran["seam"]["routingFlagSees"]) is True, (
        "a project created in the beta intake would resume on the live intake"
    )


@needs_node
def test_this_page_does_not_state_labor_it_has_no_screen_for(ran):
    """THE THIRD SEAM BUG, and the same shape as the two above it: this page writing something it
    has no business writing, and the calculator reading it.

    save() says out loud that only `conditions` is this page's to state -- there is no labor UI
    here at all. It stated labor anyway until 2026-09-17, by accident: `B.migrateModel(existing)`
    fills a missing `labor` in from freshModel() before handing the model back, so the very first
    save on a brand-new project persisted four crew rows nobody had been shown.

    Harmless on its own. Not harmless in the seam: js/polish-estimate.js adds the library's
    default labor lines to a bid whose labor has never been stated (B.laborUnstated), and a model
    minted here had already stated it -- so "+ Add a labor line" on Library -> Default Items &
    Assemblies could never reach a project that started where every beta project starts.

    ABSENT, NOT EMPTY, and asked of the real core rather than restated here: `calculatorWouldSeed`
    is B.laborUnstated run on what this page actually saved, which is the same call the calculator
    makes. Checked after a SECOND save too, because this page saves on every keystroke and the
    guard reads what is already saved.

    Mutation: drop the `if (B.laborUnstated(cur.polish_estimate)) delete model.labor;` line.
    `mintedHasLaborKey` goes true and `calculatorWouldSeed` goes false."""
    ln = ran["laborNotStated"]
    assert ln["mintedHasLaborKey"] is False, (
        "the beta intake stated labor rows for a project whose estimator has never seen a labor "
        "screen, which disqualifies it from its own defaults")
    assert ln["secondSaveHasLaborKey"] is False, "the second save put the labor rows back"
    assert ln["calculatorWouldSeed"] is True and ln["calculatorWouldSeedAfterTwoSaves"] is True, (
        "the calculator will not seed the library's defaults onto a project this page minted")
    # Everything this page IS responsible for still lands. Dropping the key must not turn into
    # dropping the model: without the version stamp the project reopens on the live spreadsheet
    # intake (see the two seam tests above), and without conditions it prices at defaults.
    assert ln["mintedVersion"] == 2 and ln["mintedStillHasConditions"] and ln["mintedHasTakeoff"]
    # NOTHING IS LOST ON SCREEN. The calculator fills the display copy in from freshModel(),
    # which is exactly what it did with the rows this page used to persist -- the three crew rows
    # off Kyle's Polish tab at $33, and Travel.
    assert [r[0] for r in ran["laborNotStated"]["readBackLabor"]] == \
        ["polishing", "mockup", "jointfill", "travel"], (
            "the calculator no longer reads back the built-in rows: %r" % ln["readBackLabor"])
    assert [r[2] for r in ln["readBackLabor"]] == [33, 33, 33, 33]


@needs_node
def test_a_bid_that_has_been_worked_on_keeps_its_labor_through_a_toggle(ran):
    """The guard's other direction, and the expensive one. The moment the calculator writes a real
    labor array -- an estimator's crew numbers, and any default line they kept and re-rated --
    flipping a switch on this page must leave it strictly alone. `takeoff` and `labor` live under
    the same key as `conditions`, which is why save() merges rather than replaces; a blanket
    `delete model.labor` would be that same regression wearing a new hat.

    Mutation: drop the `B.laborUnstated(...)` guard and delete unconditionally. The estimator
    comes back from setting prevailing wage to find their crew rows reset to the seed."""
    ln = ran["laborNotStated"]
    assert ln["keptHasLaborKey"] is True, (
        "flipping a toggle deleted the labor rows off a bid that had been priced")
    saved = ln["keptLabor"]
    assert [r["id"] for r in saved][:2] == ["polishing", "lab-densify"], (
        "the saved labor rows came back changed: %r" % saved)
    assert saved[0]["guys"] == 4 and saved[0]["days"] == 6, (
        "an estimator's crew numbers were reset to the seed: %r" % saved[0])
    assert saved[1]["rate"] == 55, (
        "a kept default was written back to the library's own rate: %r" % saved[1])
    assert ln["keptCalculatorWouldSeed"] is False, (
        "a worked-on bid reads as seedable, so opening it would append the defaults again")
    # The toggle that was actually clicked still landed.
    assert ln["keptTaxable"] is False


# ── the Takeoff conditions' company answers are minted here ───────────────────
@needs_node
def test_a_brand_new_project_is_minted_with_the_librarys_condition_answers(ran):
    """WHY THIS PAGE SEEDS CONDITIONS IT NO LONGER DRAWS, and it is the seam rather than the form.

    The three Takeoff conditions moved off this screen on 2026-09-16 and it shows none of them.
    But THIS PAGE MINTS THE MODEL: a brand-new project has no polish_estimate, and the first save
    here writes a well-formed v2 through migrateModel, which fills all nine conditions in from
    freshModel. By the time polish-estimate.html opens they are STATED, and its own gate
    (conditionsUnstated) correctly refuses to touch them. Seed only there and the Library page's
    Defaults tab reaches nothing but a project that skipped intake -- which is not the normal flow
    and is barely any flow at all. This is the same shape of gap as the labor one above, from the
    other end.

    EVERY STORED ANSWER DISAGREES WITH WHAT THE TOOL SHIPS -- joint filler ships ON and the
    library says off -- so a seeder that was never wired up fails here rather than passing.

    Mutation: delete the `B.conditionsUnstated(...)` block from boot(). The minted model carries
    freshModel's literals, the estimate page then reads them as stated, and nothing an admin sets
    ever reaches a bid."""
    c = ran["conditionDefaults"]
    assert c["fetched"], "a brand new project never asked for the stored answers"
    assert c["minted"]["joint_filler"] is True, (
        "the library's 'on' did not reach the model this page mints, so the Defaults tab is "
        "unreachable from the normal flow. All three ship OFF since 2026-09-19, so the fixture "
        "sets all three ON -- one that agreed with freshModel would prove nothing")
    assert c["minted"]["dye"] is True
    assert c["minted"]["remove_existing_jf"] is True
    # AND THE CELLS AGREE ON THE SAME SAVE. Both screens read these back with the CELL winning,
    # so a seeded answer the cells did not carry would be reverted on the very next load.
    # All three "Yes": the fixture's library rows set all three ON, and all three SHIP off since
    # 2026-09-19, so each literal here can only have come from the seed.
    assert c["mintedCells"] == {"Polish!E29": "Yes", "Polish!E25": "Yes", "Polish!F29": "Yes"}, (
        "the seeded answers did not reach Kyle's workbook cells: %r" % c["mintedCells"])


@needs_node
def test_a_project_that_has_been_worked_on_keeps_its_own_conditions(ran):
    """THE HARD CONSTRAINT, on the page that mints the model. Hanz, verbatim: changing a default
    must not change any estimate that already exists.

    THE GATE IS OBSERVABLE, not inferred: a project that already has a polish_estimate never even
    asks for the defaults.

    Mutation: seed unconditionally in boot(). Flipping any switch on a worked project then writes
    today's defaults over the three answers somebody already gave, and conditionCellWrites puts
    them into Polish!E25/E29/F29 on the same save."""
    c = ran["conditionDefaults"]
    assert c["keptFetched"] is False, (
        "a project with a saved estimate asked for the condition defaults")
    assert c["kept"]["joint_filler"] is False, (
        "a saved 'off' was replaced by the library's 'on'")
    assert c["kept"]["dye"] is False
    assert c["kept"]["remove_existing_jf"] is False
    # …and the switch that was actually pressed did move, or this would pass against a save that
    # never happened.
    assert c["kept"]["taxable"] is False


@needs_node
def test_an_answer_already_in_a_cell_beats_the_library(ran):
    """THE CELL WINS WHERE THERE IS ONE, which is the rule both screens already follow and the
    reason conditionsFromCells runs OUTSIDE the seed rather than before it.

    A project that reached this page from the live intake has no polish_estimate at all -- exactly
    the blob conditionsUnstated calls seedable -- while an answer the AI autofill or an earlier
    visit gave sits in cell_values. Seeding last would overwrite it and the next save would make
    that permanent.

    ALL THREE CELLS ANSWERED, not one -- exactly what a real step-1 save on the live intake screen
    leaves behind (Polish!E29=Yes, Polish!E25=No, Polish!F29=No), and the library's stored default
    is the OPPOSITE of every one of them. A fixture that answered only one of the three could pass
    against a page that seeded the other two from the library regardless of what their cells said.

    Mutation: swap the two calls so seedConditionDefaults runs outermost. All three come back
    flipped and every cell answer already given is gone."""
    # THE FIXTURE IS TWO SHAPES, because one shape cannot prove both halves now that all three
    # ship OFF. joint_filler and dye have a library row saying ON against a cell saying "No", so
    # `False` here can only mean the cell beat the library. remove_existing_jf has NO library row
    # and a cell saying "Yes", so `True` there can only have come from the cell being read at
    # all -- which the first pair cannot show, because `False` is also what a page that read
    # neither would produce.
    c = ran["conditionDefaults"]["celled"]
    assert c["fetched"], "the library was never asked for its stored answers"
    assert c["dye"] is False, "the library's 'on' was written over the 'No' in Polish!E25"
    assert c["jointFiller"] is False, (
        "the library's 'on' was written over the 'No' in Polish!E29")
    assert c["removeExistingJf"] is True, (
        "the 'Yes' in Polish!F29 never reached the model, so the cells are not being read")


@needs_node
def test_the_defaults_table_being_absent_mints_the_model_anyway(ran):
    """`condition_defaults` is applied to NEITHER database as of 2026-09-18. A project that could
    not be created because a table nobody has promoted is missing would be a far worse outcome
    than one created with the answers the tool ships.

    Mutation: let the exception out of loadConditionDefaults. boot() then throws before hydrate(),
    and the intake form never appears on production."""
    d = ran["conditionDefaults"]["down"]
    for key in ("joint_filler", "dye", "remove_existing_jf"):
        assert d["conditions"][key] == d["shipped"][key], (
            "%s did not fall back to what the tool ships" % key)


def test_the_intake_page_snapshots_which_condition_cards_a_new_bid_shows(ran):
    """The intake page mints the first polish_estimate, so the Defaults tab's "listed" answer
    (Hanz, 2026-10-01) has to be snapshotted here and saved, or it never reaches the estimate.
    A worked project takes no snapshot.

    Mutation: drop the M.conditions_shown seed in boot, or its carry in the save."""
    s = ran["conditionsShown"]
    assert s["minted"] == {"dye": False}, s["minted"]
    assert s["survivesReadBack"] == {"dye": False}, s["survivesReadBack"]
    assert s["worked"] == "absent", s["worked"]


# ── Scope (quick): the same box as the live intake, SF seeded into the takeoff ───────────────
#
# Hanz, 2026-10-05, on seeing the two intakes side by side: "scope of beta and active projects are
# not the same", and chose "Add SF, seed the takeoff". These run the real page code (harness
# section "Scope (quick)") against the real readForm lifted out of shared.js.


def _node(code):
    proc = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _drawn_systems():
    return _node("const S=require(%s);console.log(JSON.stringify(S.systemsMarkup(S.systemCount())))"
                 % json.dumps(str(FRONTEND / "js" / "intake-scope.js")))


def _shown_for(job):
    """The quantity-field names the job type shows, read off the vocabulary the way the page reads it."""
    return _node("const W=require(%s);console.log(JSON.stringify(W.fieldsFor(%s).map(f=>f.name)))"
                 % (json.dumps(str(FRONTEND / "js" / "work-types.js")), json.dumps(job)))


def _scope_fieldset():
    html = (FRONTEND / "polish-intake.html").read_text(encoding="utf-8")
    start = html.index("<legend>Scope (quick)</legend>")
    return html[start:html.index("</fieldset>", start)]


def test_the_beta_scope_box_reads_like_the_live_one_for_a_polish_job():
    """The live intake, for a polish job, shows: the hint, System 1 and System 2 (optional) with a
    Polish floor SF box each (polish_sf, polish_2_sf), then Area, then Approx. start date. The
    beta shows the same, in the same order, with the live form's classes. No Epoxy SF, no Cove LF.

    Mutation: delete the polish_2_sf input, or move Area above the systems."""
    box = _scope_fieldset()
    assert "Pre-fills the estimate. You can refine on the next screen." in box
    # Since Phase 9b the System boxes are DRAWN by js/intake-scope.js, the live intake's own renderer, so
    # the page's static markup holds the container, the areas note, Area and the start date, and the drawn
    # markup is read off the module itself.
    names = re.findall(r'name="([a-z0-9_]+)"', box)
    # The gypsum box (three area boxes) is the live intake's own and is drawn after the systems, hidden until the job
    # type is Gyp (Phase 14); a polish job sees none of it.
    assert names == ["gyp_soft_sf", "gyp_hard_sf", "gyp_corridor_sf", "work_areas", "approx_start_date"], names
    assert 'id="systems-container"' in box and 'id="sf-areas-note"' in box
    assert box.index('id="systems-container"') < box.index('id="gyp-sf-container"') < box.index("work_areas")
    assert 'id="gyp-sf-container" style="display:none;"' in box, "a polish job must not see the gypsum areas"
    drawn = _drawn_systems()
    assert drawn.index("System 1") < drawn.index("System 2 (optional)")
    assert drawn.count('class="system-block"') == 2 and drawn.count('class="system-tag"') == 2
    assert drawn.count("Polish floor SF") == 2
    # The epoxy and cove boxes are drawn too, as on the live intake, and hidden for a polish job.
    assert "Epoxy floor SF" in drawn and "Cove LF" in drawn
    assert _shown_for("polish") == ["polish_sf", "polish_2_sf"]
    # Area explains itself in the title tooltip only, as on the live form -- no visible span.
    assert 'title="Prints on the cover letter as the Area line.' in box
    assert '<span class="hint">' not in box
    # The live form styles these two classes in its inline <style>; the beta carries identical rules.
    html = (FRONTEND / "polish-intake.html").read_text(encoding="utf-8")
    assert ".system-tag" in html and ".system-block + .system-block" in html


def test_the_scope_card_has_the_takeoff_link_and_no_em_dash_and_no_read_only_box():
    """The note about areas 3 and on links to the Takeoff from a row the page keeps hidden until it is
    needed, the card's own copy carries no em dash (house rule), and nothing in the page or its script
    can make an SF box read-only (Hanz, 2026-10-12). The live intake's own Area
    label is a different page and is left as it is.

    Mutation: remove the link row, put &mdash; back in the Area label, or add a readOnly assignment."""
    box = _scope_fieldset()
    assert 'id="sf-takeoff-row" hidden' in box and 'id="sf-takeoff-link" href="/polish-estimate.html"' in box
    assert 'id="sf-areas-note" hidden' in box
    assert "&mdash;" not in box and "—" not in box
    js = (FRONTEND / "js" / "polish-intake.js").read_text(encoding="utf-8")
    html = (FRONTEND / "polish-intake.html").read_text(encoding="utf-8")
    assert "readOnly" not in js and "readonly" not in js.lower()
    assert "readonly" not in html.lower()


@needs_node
def test_with_nothing_measured_both_boxes_are_editable_and_seed_as_they_always_did(ran):
    """Nothing measured (or a takeoff of linear-foot rows alone, which has no SF to mirror): both boxes
    editable, no note, and what is typed is the draft's polish_sf / polish_2_sf, the seed for step 2.
    A saved draft writes its boxes back on reload.

    Mutation: leave polish_2_sf off the form, or let the new sync path run with no measured area."""
    s = ran["sfAreas"]
    assert s["freshPaint"]["ro1"] is False and s["freshPaint"]["ro2"] is False
    assert s["freshPaint"]["noteHidden"] is True
    assert s["hydratedWith"] == {"sf1": 4000, "sf2": 1500}
    assert s["freshSaved"] == {"sf1": 4000, "sf2": 1500}
    assert s["reloadWritten"] == {"sf1": 4000, "sf2": 1500}
    assert s["seeded"] == {"sf1": 52000, "sf2": 1500}
    assert s["lfOnly"]["ro1"] is False and s["lfOnly"]["v1"] == ""


@needs_node
def test_with_one_measured_area_system_1_is_that_row_and_typing_changes_it(ran):
    """The takeoff holds ONE measured SF row (plus a linear-foot row, which has no SF): System 1 shows
    that row, System 2 is blank, nothing is read-only, opening the bid writes nothing. Typing 50000
    moves THAT row to 50000, leaves the LF row alone, writes polish_sf = 50000, and the estimate priced
    through the real priceSection from the saved model moves with it. The model the page was handed is
    not edited in place and a second save changes nothing.

    Mutation: delete the sf_areas branch in patchModel (bid-model.js), or the `patch.sf_areas` line in
    save(): the row stays 12,500 and the total does not move."""
    o = ran["sfAreas"]["one"]
    b = o["boot"]
    assert (b["v1"], b["v2"], b["ro1"], b["ro2"]) == (12500, "", False, False)
    assert b["note"]["hidden"] is True and b["writesAtBoot"] == 0, "opening a bid writes nothing"
    assert o["armed"] == 1, "typing arms the debounced save"
    a = o["after"]
    assert a["sf"] == [50000] and a["lf"] == [900] and a["rows"] == 2
    assert a["polishSf"] == 50000 and a["polishSf2"] == ""
    assert a["totalAfter"] > a["totalBefore"] * 2, (a["totalBefore"], a["totalAfter"])
    assert a["pageInput"] == 12500
    assert o["second"] == {"sf": [50000], "polishSf": 50000}


@needs_node
def test_system_2_adds_the_second_area_and_clearing_it_deletes_nothing(ran):
    """Typing in System 2 when the takeoff has one measured area ADDS a second SF row, the shape the
    new-bid seeding makes (blank assembly, SF), leaves the first row alone, and polish_sf becomes the
    total of both. A reload shows 12,500 and 8,000. Clearing System 2 while it mirrors a row deletes
    nothing: the row stays, and on leaving the box its figure is shown back.

    Mutation: make setAreaSf(model, 1, ...) do nothing when there is no second row, or delete the
    `change` listener in wire()."""
    s = ran["sfAreas"]
    ad = s["added"]
    assert ad["rows"] == [["SF", 12500], ["LF", 900], ["SF", 8000]]
    assert ad["newRow"] == {"assembly_id": "", "assembly_name": "", "measurement": 8000, "unit": "SF"}
    assert ad["polishSf"] == 20500 and ad["polishSf2"] == ""
    assert ad["totalAfter"] > ad["totalBefore"]
    assert (ad["reloadBoxes"]["v1"], ad["reloadBoxes"]["v2"]) == (12500, 8000)
    c = s["cleared"]
    assert c["rows"] == [12500, 8000] and c["saveHasSf"] is False
    assert c["beforeBlur"] == "" and c["afterBlur"] == 8000


@needs_node
def test_with_two_measured_areas_each_box_changes_its_own_row(ran):
    """System 1 mirrors the first measured row and System 2 the second, both editable. Typing 9000 in
    System 2 changes the second row only, and typing 30000 in System 1 then changes the first only;
    polish_sf is the total of the takeoff each time, and no third row appears.

    Mutation: point both boxes at the first row, or let System 2 add a row instead of updating."""
    t = ran["sfAreas"]["two"]
    b = t["boot"]
    assert (b["v1"], b["v2"], b["ro1"], b["ro2"]) == (12500, 11000, False, False)
    assert b["note"]["hidden"] is True
    assert t["after2"] == {"sf": [12500, 9000], "polishSf": 21500}
    assert t["after1"] == {"sf": [30000, 9000], "polishSf": 39000, "polishSf2": "", "rowCount": 3}


@needs_node
def test_a_third_area_is_left_alone_with_a_plain_note_and_a_link_to_the_takeoff(ran):
    """Three measured areas: both boxes still editable and still mirror the first and second; the
    note names the count and the total and says areas 3 and on are changed on the Takeoff, with a link
    that carries the draft. Typing in System 1 changes the first row only and polish_sf is the total of
    all three. Four areas read "4".

    Mutation: let the note show for two areas, drop the link row, or let a save touch row 3."""
    t = ran["sfAreas"]["three"]
    b = t["boot"]
    assert (b["v1"], b["v2"], b["ro1"], b["ro2"]) == (12500, 11000, False, False)
    assert b["note"]["text"] == ("The takeoff has 3 measured areas, 27,500 SF in total. "
                                 "Areas 3 and on are changed on the Takeoff.")
    assert b["note"]["hidden"] is False and b["note"]["linkRowHidden"] is False
    assert b["note"]["href"].startswith("/polish-estimate.html") and "d=proj-1" in b["note"]["href"]
    assert t["after"] == {"sf": [70000, 11000, 4000], "polishSf": 85000, "rowCount": 4}
    assert t["fourNote"].startswith("The takeoff has 4 measured areas, 40,500 SF in total.")


@needs_node
def test_same_floor_rows_follow_the_total_they_carried(ran):
    """A defaults load makes one carrier row plus same_floor rows holding the whole floor. Changing
    System 1 moves the carrier and the same-floor row with it, markers intact; adding a second area
    moves the same-floor row to the new total, so a per-SF default still prices the whole floor.

    Mutation: drop the same_floor loop in setAreaSf."""
    s = ran["sfAreas"]["same"]
    assert s["rows"] == [["SF", 30000, False], ["SF", 30000, True], ["LF", 900, False]]
    assert s["polishSf"] == 30000
    assert s["rows2"] == [["SF", 12500, False], ["SF", 17500, True], ["LF", 900, False], ["SF", 5000, False]]
    assert s["polishSf2"] == 17500


@needs_node
def test_a_stale_untyped_or_empty_box_never_overwrites_the_takeoff(ran):
    """The one-source guarantee. (a) a box painted and never typed in, holding a different number than
    the takeoff, writes nothing, even through the REAL readForm that hands over 999 and 5; (b) a stale
    untyped box after another tab added areas writes nothing; (c) a box typed into after another tab
    changed the takeoff goes to the first row of what is saved NOW, and polish_sf is that takeoff's
    total; (d) typing blank, 0 or a negative number never wipes a row; (e) the pagehide flush goes
    through the same save().

    Mutation: save() applies a box whenever it differs from the takeoff, or drops the `sfTyped` mark
    test: (a) becomes 999."""
    s = ran["sfAreas"]
    assert s["untouched"] == {"sf": [12500], "saveHasSf": False, "polishSf": 12500}
    assert s["stale"] == {"sf": [12500, 11000, 4000], "saveHasSf": False, "polishSf": 27500}
    assert s["staleTyped"] == {"sf": [999, 11000, 4000], "polishSf": 15999}
    r = s["real"]
    assert r["leaks"] == {"sf1": 999, "sf2": 5, "unnamedRead": False}, (
        "readForm no longer takes every named input -- the guard in save() may be simplifiable")
    assert r["saveKeys"] == {"hasSf1": False, "hasSf2": False}
    assert r["flushKeys"] == {"hasSf1": False, "hasSf2": False}
    assert r["blobAfter"] == {"sf1": 12500, "sf2": ""}
    for k in ("blank", "0", "-5"):
        assert s["junk"][k] == {"sf": [12500], "hasKey": False}, k


@needs_node
def test_a_typed_mark_is_good_for_one_save_even_when_nothing_was_measured(ran):
    """Typed while the takeoff is empty (the seed save), the box's typed mark used to stay on. The takeoff
    was then measured elsewhere, and the next unrelated save from this page (Back, a second tab: not
    re-booted, the box still reads the old figure) wrote the old number over the first row. The mark
    is cleared by every save that read it. A box typed into AGAIN is a fresh figure and still reaches
    the row.

    Mutation: clear the mark only inside `if (sfTyped)` in save(): sf comes back [4000], polishSf 4000."""
    s = ran["sfAreas"]["staleMark"]
    assert s["seeded"] == 4000
    assert (s["sf"], s["polishSf"]) == ([12500], 12500)
    assert s["retyped"] == {"sf": [7000], "polishSf": 7000}


@needs_node
def test_adding_a_second_area_to_a_floor_held_only_by_same_floor_rows_grows_the_floor(ran):
    """The carrier row was deleted, so two same_floor rows (8,000) hold the floor. System 2 = 3,000
    must ADD an area: the first same_floor row becomes the counted one, the other follows to the new
    floor of 11,000. It used to shrink the whole floor to 3,000 (and after a reload System 1 read 3,000).

    Mutation: drop the same_floor promotion in setAreaSf's add branch: rows come back
    [3000 same, 3000 same, 3000], polishSf 3000."""
    s = ran["sfAreas"]["onlySame"]
    assert s["rows"] == [["SF", 8000, False], ["SF", 11000, True], ["SF", 3000, False]]
    assert s["polishSf"] == 11000
    assert (s["reloadBoxes"]["v1"], s["reloadBoxes"]["v2"]) == (8000, 3000)


@needs_node
def test_system_1_and_system_2_are_separate_areas_from_the_start(ran):
    """Hanz, 2026-10-13 ("Separate areas"). A bid seeded with System 1 5,000 and System 2 3,000 holds two
    areas (a carrier plus the rows that follow it, each marked with its area). The boxes show 5,000 and
    3,000; typing System 2 = 3,500 changes only area 2 (no third row, polish_sf 8,500) and a reload reads
    5,000 / 3,500 back; typing System 1 = 4,000 changes only area 1; and with both areas on 4,000, System 1
    = 5,000 leaves area 2 on 4,000.

    Mutation: drop the follower's area test in B.setAreaSf's drag loop: the equal case drags area 2 to 5,000."""
    s = ran["sfAreas"]["separate"]
    assert (s["boot"]["v1"], s["boot"]["v2"]) == (5000, 3000), s["boot"]
    assert s["sys2"]["rows"] == [[5000, 1, 0], [5000, 0, 1], [3500, 2, 0], [3500, 0, 2]], s["sys2"]
    assert s["sys2"]["polishSf"] == 8500
    assert (s["sys2"]["reloadBoxes"]["v1"], s["sys2"]["reloadBoxes"]["v2"]) == (5000, 3500)
    assert s["sys1"]["rows"] == [[4000, 1, 0], [4000, 0, 1], [3000, 2, 0], [3000, 0, 2]], s["sys1"]
    assert s["sys1"]["polishSf"] == 7000
    assert s["equal"]["rows"] == [[5000, 1, 0], [5000, 0, 1], [4000, 2, 0], [4000, 0, 2]], s["equal"]
    assert s["equal"]["polishSf"] == 9000


@needs_node
def test_the_only_row_switched_off_is_still_a_measured_editable_floor(ran):
    """The slider is a price choice, not a measurement. With the only SF row OFF, System 1 still shows
    its figure and is editable; typing changes that row (it stays off) and polish_sf is the measured
    floor, as the estimate page's own save keeps it.

    Mutation: count only ON rows as measured: the box is blank and the typed figure seeds instead."""
    o = ran["sfAreas"]["off"]
    assert (o["boot"]["v1"], o["boot"]["ro1"]) == (12500, False)
    assert o["after"] == {"sf": [40000], "enabled": False, "polishSf": 40000}


# ── B1: the beta intake carries everything the live intake asks a polish job ─────────────────────
INDEX_HTML = FRONTEND / "index.html"
ADDRESS_HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "address-lookup-harness.js"


def _named_fields(path):
    """{name: [(tag, type, required), ...]} for every named control in the page's markup."""
    text = path.read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"<(input|select|textarea)\b([^>]*?)/?>", text, re.I):
        attrs = m.group(2)
        name = re.search(r'name="([^"]*)"', attrs)
        if not name:
            continue
        typ = re.search(r'type="([^"]*)"', attrs)
        out.setdefault(name.group(1), []).append(
            (m.group(1).lower(), typ.group(1) if typ else "", "required" in re.findall(r"\b\w+\b", attrs)))
    return out


# What a polish job does NOT see on the live form, and why each stays off the beta: the Work Type
# radio (the beta is polish by construction), the gyp SF buckets and System thickness (hidden for
# polish on the live form too). Renovation, Dye, Joint filler and Remove-existing are SWITCHES drawn
# by JS, not named inputs, so they are compared in the conditions test below.
LIVE_ONLY_FOR_OTHER_WORK_TYPES = {"work_type", "gyp_soft_sf", "gyp_hard_sf", "gyp_corridor_sf",
                                  "system_thickness"}


def test_every_field_a_polish_job_sees_on_the_live_intake_is_on_the_beta_with_the_same_name():
    """Field-by-field, from the two pages' own markup. The live form's SF boxes are drawn by
    js/index.js (the systems container), so polish_sf / polish_2_sf are added to its side by hand.

    Mutation: delete any of the five Drawings & specs inputs from polish-intake.html."""
    live = set(_named_fields(INDEX_HTML)) - LIVE_ONLY_FOR_OTHER_WORK_TYPES
    live |= {"polish_sf", "polish_2_sf"}
    # The SF boxes are drawn by js/intake-scope.js now (Phase 9b), so the beta's side is its markup plus
    # what a polish job shows of the drawn fields.
    beta = set(_named_fields(FRONTEND / "polish-intake.html")) | set(_shown_for("polish"))
    # The gypsum areas are in the beta's markup since Phase 14 (a Gyp job asks for them), hidden for a polish job
    # as on the live form, so they are on the beta's side and not on a polish job's.
    gyp = {"gyp_soft_sf", "gyp_hard_sf", "gyp_corridor_sf"}
    assert gyp <= beta, "the beta's gypsum box lost its fields"
    beta -= gyp
    assert live - beta == set(), "the live intake asks for fields the beta does not: %r" % (live - beta)
    assert beta - live == set(), "the beta asks for fields the live intake does not: %r" % (beta - live)


def test_shared_fields_have_the_same_control_type_required_flag_and_options():
    """Same name is not enough: a date box that became text, or a Project name that stopped being
    required, would pass the name check and fail the estimator. Bid date and Project name are
    required on both (Kyle, 2026-10-05).

    Mutation: remove `required` from either input on the beta."""
    live, beta = _named_fields(INDEX_HTML), _named_fields(FRONTEND / "polish-intake.html")
    for name in sorted(set(live) & set(beta)):
        assert live[name] == beta[name], "%s differs: live %r vs beta %r" % (name, live[name], beta[name])
    for name in ("bid_date", "project_name"):
        assert beta[name][0][2] is True, name + " must be required on the beta"

    def src(p):
        sel = re.search(r'<select name="source".*?</select>', p.read_text(encoding="utf-8"), re.S).group(0)
        return re.findall(r'<option[^>]*value="([^"]*)"', sel)

    assert src(INDEX_HTML) == src(FRONTEND / "polish-intake.html")


def test_the_drawings_and_specs_box_is_the_live_one_between_project_info_and_contact(html):
    live = INDEX_HTML.read_text(encoding="utf-8")

    def box(text):
        i = text.index('<fieldset id="drawings-specs-box">')
        return re.sub(r"\s+", " ", text[i:text.index("</fieldset>", i)])

    assert box(html) == box(live), "the beta's Drawings & specs box drifted from the live one"
    assert html.index("<legend>Project Info</legend>") < html.index('id="drawings-specs-box"') \
        < html.index("<legend>Contact</legend>")


def test_the_intro_no_longer_claims_more_than_the_page_does(html):
    """It used to say 'It asks for the same fields' while five were missing. Now it says what it
    asks and what it leaves off.

    Mutation: restore the old sentence."""
    flat = re.sub(r"\s+", " ", html)
    assert "It asks for the same fields, under the same names, so" not in flat
    assert "the same fields a polish job sees on the live form" in flat


@needs_node
def test_the_beta_conditions_differ_from_the_live_ones_only_where_decided(ran):
    """Switches are drawn by JS, so they are compared from the two scripts. For a polish job the
    live form shows local, prevailing_wage, taxable, remodel_tax, reno, dye, joint_filler and
    remove_existing_jf. The beta asks four of them here; Dye / Joint filler / Remove-existing are
    asked on the takeoff (2026-09-16) and Renovation is removed (2026-09-23, Hanz). Bond is the
    beta's own and is flagged open in the B1 report.

    The beta's list is the page's own CONDITIONS as the harness ran it: since Phase 7 it is the rows of
    the one conditions table that this form asks (js/work-types.js), no longer a literal in the script.
    The live form's literal is still read out of js/index.js until Phase 9; test_work_types.py executes it
    and holds it equal to the same table.

    Mutation: add a key to either list without deciding where it belongs."""
    live_js = (FRONTEND / "js" / "index.js").read_text(encoding="utf-8")
    beta = ran["conditions"]["pageKeys"]
    live = [k for k, scope in re.findall(r'\{ key: "(\w+)", label: "[^"]*", scope: \[([^\]]*)\]', live_js)
            if "polish" in scope]
    assert beta == ["prevailing_wage", "taxable", "remodel_tax", "bond"], beta
    assert sorted(set(live) - set(beta)) == ["dye", "joint_filler", "local", "remove_existing_jf", "reno"], live
    assert set(beta) - set(live) == {"bond"}


def test_the_address_lookup_is_mounted_on_the_beta_and_loaded_before_its_script(html):
    for ident in ("address-input", "address-results", "business-input", "business-results",
                  "city-input", "state-input", "zip-input"):
        assert 'id="%s"' % ident in html, ident
    assert "/js/address-lookup.js" in html
    assert html.index("/js/address-lookup.js") < html.index("/js/polish-intake.js")
    js = (FRONTEND / "js" / "polish-intake.js").read_text(encoding="utf-8")
    assert "window.TWAddress.mount({" in js
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    assert ".addr-results.open" in css, "the dropdown's rules must live in the shared stylesheet"


@pytest.fixture(scope="module")
def addr():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", str(ADDRESS_HARNESS), str(FRONTEND)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, "the harness itself failed:\n" + proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


@needs_node
def test_the_shared_lookup_queries_fills_and_tells_the_form_so_it_can_save(addr):
    """Executed. A pick fills Address, City, State, Zip and fires `input` on City, State and Zip so
    the beta's autosave runs; NOT on Address or Project name (that would re-open the dropdown).
    Under four characters no request is made; a duplicate row is collapsed; non-US rows are dropped.

    Mutation: delete the ping() calls in fillLocation and cityEvents is empty."""
    assert addr["shortQuery"] == {"calls": 0, "open": False}
    q = addr["query"]
    assert q["calls"] == 1 and q["open"] and q["rows"] == 1 and not q["hasParis"]
    from urllib.parse import urlparse
    assert urlparse(q["url"]).hostname == "photon.komoot.io"
    p = addr["pick"]
    assert (p["address"], p["city"], p["state"], p["zip"]) == ("123 W 5th St", "Olathe", "KS", "66061")
    assert p["closed"] is True
    assert p["cityEvents"] == p["stateEvents"] == p["zipEvents"] == ["input:bubbles"]
    assert p["addressEvents"] == [] and p["businessEvents"] == []
    b = addr["business"]
    assert b["name"] == "Acme warehouse retrofit" and b["city"] == "Olathe" and b["zip"] == "66061"
    assert addr["clickAway"] == {"stayedOpenOnInputClick": True, "closedElsewhere": True}


@needs_node
def test_leaving_the_address_box_closes_its_list_and_a_late_answer_never_reopens_it(addr):
    """Browser walk on staging, 2026-10-20: an address typed and then Tab-bed out of left the suggestion list open over
    City, State and Zip, Escape did nothing, and clicks on those boxes landed on the list's rows.

    Mutation: drop the blur listener in leaveCloses and closedOnLeave is False; drop the mayOpen check in renderAddr and
    lateStaysShut is False."""
    lv = addr["leave"]
    assert lv["openWhileIn"] is True, "the fixture never opened the list, so this proves nothing"
    assert lv["closedOnLeave"] is True, "leaving the address box left its list open over the boxes below"
    assert lv["lateStaysShut"] is True, "an answer that landed after the box was left opened the list"
    assert lv["reopened"] is True and lv["closedOnEsc"] is True and lv["escPrevented"] is True
    assert lv["downPrevented"] is True, "a press on a row would blur the box first and lose the pick"
    assert lv["bizOpen"] is True and lv["bizClosedOnLeave"] is True
    assert addr["noBusinessBox"] == {"threw": False}


# ── NEAREST FIRST (Hanz, 2026-11-05) ─────────────────────────────────────────────────────────────
# "it is suggesting places that are far away from Kansas... the first suggestions should be the nearest
# ones. And there are some addresses that are missing... when we type in Treadwell it's in Delaware,
# Berryville, Murray, Aquila." The harness drives the real module with Photon answers recorded live
# that day; the server half (POST /api/address-suggest) is tests/test_address_suggest.py.

def test_the_page_and_the_server_name_the_same_office(addr):
    """The office lives in ONE place on each side: js/address-lookup.js OFFICE and backend/distance.py.
    A move of the office that updates one of them and not the other fails here.

    Mutation: change OFFICE.zip (or the lat) in the page and this goes red."""
    import distance
    o = addr["office"]
    street, city, st_zip = [p.strip() for p in distance.OFFICE_ADDRESS.split(",")]
    st, zip5 = st_zip.split()
    assert o["line1"] == street.replace(".", ""), (o["line1"], street)
    assert (o["city"], o["state"], o["zip"]) == (city, st, zip5)
    assert (o["lat"], o["lon"]) == (distance.OFFICE_LAT, distance.OFFICE_LON)
    assert o["county"] == "Johnson"           # Olathe is the Johnson County seat


@needs_node
def test_the_photon_question_is_asked_around_the_office_inside_the_us(addr):
    """The old question was downtown KC, limit 6, no box, foreign rows dropped AFTER the limit:
    "8200 Nieman" filled its six slots with France and Finland and then showed nothing.

    Mutation: put the old lat/lon back, or drop &bbox, and this fails."""
    u = addr["near"]["url"]
    o = addr["office"]
    assert u["host"] == "photon.komoot.io" and u["calls"] == 1
    assert (float(u["lat"]), float(u["lon"])) == (o["lat"], o["lon"])
    w, s, e, n = [float(x) for x in u["bbox"].split(",")]
    assert w <= -124 and e >= -67 and s <= 25 and n >= 49, "the box must hold the continental US"
    assert int(u["limit"]) >= 15
    assert 0 < float(u["bias"]) <= 0.3, "0 makes text relevance collapse; it must lean local, not dominate"
    assert int(u["zoom"]) == addr["photon"]["zoom"]
    assert u["q"] == "8200 Nieman Road", "the abbreviation is spelled out for Photon"
    assert u["box"] == "8200 Nieman Rd", "the box keeps what the estimator typed"


@needs_node
def test_foreign_rows_and_transit_stops_never_reach_the_list(addr):
    nr = addr["near"]
    assert [r["l1"] for r in nr["foreign"]["rows"]] == ["Nieman Road"] * 3
    assert not any("Montauban" in r["l2"] or "Joensuu" in r["l2"] for r in nr["foreign"]["rows"])
    oak = [r["l1"] for r in nr["oak"]["rows"]]
    assert not any("Southbound" in l or "201 North Oak" in l or "Platform" in l for l in oak), oak
    olathe = [r["l2"] for r in nr["olathe"]["rows"]]
    assert len(olathe) == 2, "the railway yard and the junction named Olathe are clutter: %s" % olathe


@needs_node
def test_the_nearest_rows_come_first_and_show_their_miles(addr):
    """Photon's own order for "N Oak Street" started in Kansas City, 16 miles out; the street a mile
    from the office was tenth. Ranked here by straight-line miles, at most 8 shown.

    The streets that carry the typed word (Oak, Oakview, Oakmont) come first, nearest first; the rows
    Photon matched some other way follow, nearest first too.

    Mutation: drop the sort in rankFeatures and the first row is Kansas City."""
    rows = addr["near"]["oak"]["rows"]
    assert len(rows) == 8, "at most 8 rows"
    assert rows[0]["l1"] == "North Oakview Street" and rows[0]["l2"].endswith("· under 1 mi")
    miles = [0 if r["l2"].endswith("under 1 mi") else int(re.search(r"· (\d+) mi$", r["l2"]).group(1))
             for r in rows]
    oak = [i for i, r in enumerate(rows) if "Oak" in r["l1"]]
    assert oak == list(range(len(oak))) and len(oak) == 6, rows
    assert miles[:6] == sorted(miles[:6]) and miles[6:] == sorted(miles[6:]), miles


@needs_node
def test_the_typed_house_number_and_a_town_typed_by_name_come_first(addr):
    nr = addr["near"]
    assert nr["prairie"]["rows"][0]["l1"] == "600 East Prairie Street"
    assert [r["l1"] for r in nr["prairie"]["rows"][1:]] == ["West Prairie Street", "Prairie Street"]
    assert nr["prairie"]["server"] == 0, "Photon had the number, so the Census was not asked"
    w = nr["wichita"]["rows"]
    assert w[0] == {"l1": "Wichita", "l2": "Sedgwick, KS · 162 mi"}, w
    assert nr["rankPure"][0] == "Wichita", "a half-typed town name still finds the town"
    # Wichita County, Texas (~410 mi) is past TOWN_BOOST_MILES, so it no longer outranks the nearer road.
    assert nr["rankPure"][1] == "Wichita Road", nr["rankPure"]


@needs_node
def test_the_treadwell_office_is_pinned_first_and_fills_every_box(addr):
    """OSM has no "Treadwell" in Olathe (it names 1707 East 123rd Terrace after a tenant), so typing the
    company's name found hamlets in New York, Virginia, Georgia and Texas.

    Mutation: drop the officeRow push in renderAddr and row 0 is Murray, GA."""
    nr = addr["near"]
    a = nr["officeAddr"]
    assert a["rows"][0] == {"l1": "1707 E 123rd Ter", "l2": "Treadwell · Olathe, KS 66061"}
    assert not any("Ontario" in r["l2"] or "Alfred" in r["l2"] for r in a["rows"]), "Canada is not the US"
    assert a["pick"] == {"address": "1707 E 123rd Ter", "city": "Olathe", "state": "KS", "zip": "66061",
                         "business": "Treadwell", "onPick": {"county": "Johnson", "state": "KS", "place": "Olathe"}}
    # Hanz, 2026-11-05: "make sure to put the Treadwell as company as well" -- an empty company box is
    # filled; a name already typed there is kept.
    assert nr["officeKeepsName"] == "Smith Warehouse remodel"
    assert a["server"] == 0
    s = nr["officeStreet"]
    assert s["rows"] == [{"l1": "1707 E 123rd Ter", "l2": "Treadwell · Olathe, KS 66061"}], \
        "the tenant's OSM row at the same address is dropped under the pin"
    assert s["server"] == 0, "the office needs no Census question"
    assert s["q"] == "1707 East 123rd Terrace"
    b = nr["officeBiz"]
    assert b["rows"][0] == {"l1": "Treadwell office", "l2": "Olathe, KS 66061"}
    assert b["pick"]["business"] == "Treadwell office", "the project name is never replaced"
    assert (b["pick"]["address"], b["pick"]["zip"], b["pick"]["onPick"]["county"]) == ("1707 E 123rd Ter", "66061", "Johnson")
    assert b["server"] == 0
    assert nr["officePhotonDown"] == {"rows": [{"l1": "1707 E 123rd Ter", "l2": "Treadwell · Olathe, KS 66061"}], "open": True}
    assert nr["isOffice"] == [True, True, True, True, True, True, False, False]


@needs_node
def test_a_far_town_with_the_typed_name_is_not_lifted_above_nearer_rows(addr):
    """Browser walk, 2026-11-05: "Treadwell" still listed the Treadwell hamlets in Georgia, Virginia and
    New York (617-1,059 mi) above Treadwell Drive in Galesburg (274 mi), because a town typed by name is
    lifted. The lift now stops at TOWN_BOOST_MILES; past it a town is ranked by distance like the rest.

    Mutation: drop the miles condition on group 1 and Galesburg falls below Murray, GA."""
    rows = addr["near"]["officeAddr"]["rows"]
    assert rows[0]["l1"] == "1707 E 123rd Ter"
    places = [r["l2"] for r in rows[1:]]
    assert places[0].startswith("Galesburg, IL"), places
    miles = [int(r.rsplit("·", 1)[1].split()[0].replace(",", "")) for r in places]
    assert miles == sorted(miles), ("nearest first once the office is pinned", places)


@needs_node
def test_street_abbreviations_are_spelled_out_but_saint_is_not_a_street(addr):
    """Photon does not expand abbreviations: "Nieman Rd" found nothing, "Nieman Road" the street.

    Mutation: make every St after a word a Street (ignore the period) and "Lake St. Louis" becomes
    "Lake Street Louis"."""
    x = addr["near"]["expand"]
    assert x["8200 Nieman Rd"] == "8200 Nieman Road"
    assert x["1707 e 123rd ter"] == "1707 East 123rd Terrace"
    assert x["1707 E. 123rd Terr"] == "1707 East 123rd Terrace"
    assert x["St. Joseph"] == "St. Joseph"
    assert x["St Joseph Ave"] == "St Joseph Avenue"
    assert x["Lake St. Louis"] == "Lake St. Louis"
    assert x["100 St Louis Ave"] == "100 St Louis Avenue"
    assert x["Main St"] == "Main Street" and x["Main St."] == "Main Street"
    assert x["Main St, Olathe"] == "Main Street, Olathe"
    assert x["100 Main St Olathe KS"] == "100 Main Street Olathe KS"
    assert x["Dr Martin Luther King Jr Blvd"] == "Dr Martin Luther King Jr Boulevard"
    assert x["8200 Nieman Rd, KS"] == "8200 Nieman Road, KS"
    assert x["Roadhouse Rd"] == "Roadhouse Road", "whole words only"
    for typed, want in [("500 Oak Dr", "500 Oak Drive"), ("12 Elm Ln", "12 Elm Lane"), ("3 Pine Ct", "3 Pine Court"),
                        ("9 Ward Pkwy", "9 Ward Parkway"), ("10 Old Hwy 7", "10 Old Highway 7"),
                        ("4 Rose Pl", "4 Rose Place"), ("5 Lake Cir", "5 Lake Circle"), ("6 Bike Trl", "6 Bike Trail"),
                        ("7 Town Sq", "7 Town Square"), ("8 Metcalf Av", "8 Metcalf Avenue"),
                        ("1 Lee's Summit Expy", "1 Lee's Summit Expressway")]:
        assert x[typed] == want, (typed, x[typed])
    assert addr["near"]["houseNumber"] == {"nieman": "8200", "dir": "8200", "thin": "", "none": ""}


@needs_node
def test_census_rows_land_on_top_when_the_server_answers(addr):
    """OSM lacks the house number for 8200 Nieman Rd; the server asks the Census, which has it. Photon's
    rows show first (300 ms); the Census step waits longer (600 ms) so typing does not fire one per key.

    Mutation: drop the `addr.census.forEach` in renderAddr and the first row stays the bare street."""
    c = addr["near"]["census"]
    assert c["before"]["server"] == 0 and c["before"]["pending"] == [600]
    assert [r["l1"] for r in c["before"]["rows"]] == ["Nieman Road"] * 3
    assert c["calls"] == 1 and c["method"] == "POST" and c["body"] == {"q": "8200 Nieman Rd"}
    assert c["auth"] == "Bearer t" and c["type"] == "application/json" and c["signal"] is True
    assert c["rows"][0]["l1"] == "8200 Nieman Rd"
    assert c["rows"][0]["l2"].startswith("Overland Park, KS, 66214") and c["rows"][0]["l2"].endswith("US Census")
    assert [r["l1"] for r in c["rows"][1:]] == ["Nieman Road"] * 3
    assert c["pick"] == {"address": "8200 Nieman Rd", "city": "Overland Park", "state": "KS", "zip": "66214",
                         "business": "", "onPick": {"county": "", "state": "KS", "place": "Overland Park"}}
    assert addr["near"]["authReady"] == {"readyResolved": True, "calls": 1, "census": True}


@needs_node
def test_census_rows_never_land_for_a_text_that_moved_on_or_a_box_that_was_left(addr):
    """Mutation: drop the `gen !== addr.gen` check in censusStep and the Nieman row lands on the Oak list."""
    nr = addr["near"]
    assert nr["movedOn"]["calls"] == 1
    assert not any("Nieman" in r["l1"] for r in nr["movedOn"]["rows"]), nr["movedOn"]["rows"]
    assert nr["leftBox"] == {"openBefore": True, "open": False, "calls": 1}
    assert nr["photonHasIt"]["calls"] == 0, "Photon had the number: no server question"
    assert nr["photonHasIt"]["first"]["l1"] == "8200 Nieman Road"
    assert nr["businessNoCensus"] == {"calls": 0, "rows": 3}, "the business box never asks the Census"


@needs_node
def test_a_failing_server_leaves_photons_rows_and_throws_nothing(addr):
    for mode, got in addr["near"]["fails"].items():
        assert got == {"threw": False, "rows": 3, "census": 0, "open": True}, (mode, got)


@needs_node
def test_the_typed_number_on_another_street_is_not_the_address(addr):
    """Review, live 2026-11-05: "123 Main St, Lees Summit" brought back a bar at 123 SE 3rd Street.
    Matching the number alone ranked it first AND stopped the Census question, so the real
    123 NE / SW / SE Main St were never offered.

    Mutation: compare only the housenumber in hasTypedNumber and calls is 0, row 0 is the bar."""
    lm = addr["near"]["leesMain"]
    assert lm["pure"] is False and lm["onMain"] is True
    assert lm["calls"] == 1, "the Census was not asked"
    assert [r["l1"] for r in lm["rows"][:3]] == ["123 NE Main St", "123 SW Main St", "123 SE Main St"]
    assert lm["rows"][-1]["l1"] == "123 Southeast 3rd Street", "the bar is the least likely row"
    assert lm["rows"][-1]["l2"].startswith("Third Street Social · "), "a shop row says whose it is"
    assert addr["near"]["keyWord"] == ["main", "75th", "oak", "123rd", "treadwell", "joseph", "niem"]


@needs_node
def test_streets_with_the_typed_word_come_before_shops_named_after_it(addr):
    """Review, live 2026-11-05: "Oak St" listed eight nearby shops and shelters Photon matched on their
    own NAME, shown as their street ("15241 West 119th Street"), and cut the real Red Oak Street.

    Mutation: drop the group-2 rule in rankFeatures and Red Oak Street is not in the list at all."""
    rows = addr["near"]["oakSt"]["rows"]
    assert [r["l1"] for r in rows[:2]] == ["Red Oak Street", "Oak Street"], rows
    assert len(rows) == 8
    pizza = [r for r in rows if r["l1"] == "15241 West 119th Street"]
    assert pizza and pizza[0]["l2"].startswith("Smokin Oak Wood-fired Pizza · "), pizza


@needs_node
def test_a_pick_ends_the_census_question_still_out(addr):
    """Review, 2026-11-05: the Census answer (600 ms wait + ~1.6 s) landed after the estimator had
    picked a Photon street, re-opened the list over City, State and Zip, and a second click overwrote
    the pick.

    Mutation: drop `addr.gen++` (and the timer clears) in fillBoxes and openAfter is True."""
    p = addr["near"]["pickThenLate"]
    assert p["asked"] == 1, "the Census question was never out, so this proves nothing"
    assert p["openAfter"] is False, "the late Census answer re-opened the list over the picked address"
    assert (p["box"], p["zip"], p["picks"]) == ("Nieman Road", "66213", 0)
    b = addr["near"]["pickBeforeCensus"]
    assert b == {"calls": 0, "open": False, "box": "Nieman Road", "zip": "66210"}, b


@needs_node
def test_a_click_picks_the_row_it_shows_below_the_inserted_rows(addr):
    """The office and Census rows are inserted ABOVE Photon's rows; a click on any row must fill that
    row's own text. The harness reads each row's data-idx from the markup, as the browser does.

    Mutation: draw data-idx as i - 1 for i > 0 and row 1 fills the Census row."""
    def zip_in(shown):
        m = re.search(r"\b(\d{5})\b", shown)
        return m.group(1) if m else ""
    for got in addr["near"]["pickIdx"]["census"] + addr["near"]["pickIdx"]["office"]:
        assert got["shown"].startswith(got["address"] + " | "), got
        assert got["city"] in got["shown"] and got["zip"] == zip_in(got["shown"]), got
    cities = [g["city"] for g in addr["near"]["pickIdx"]["office"]]
    assert cities == ["Olathe", "Galesburg", "Aquilla"], cities   # nearest first under the office pin
    zips = [g["zip"] for g in addr["near"]["pickIdx"]["census"]]
    assert zips == ["66214", "66213", "66210", "66221"], zips


@needs_node
def test_the_local_job_switch_is_gone_but_the_hidden_answer_still_reaches_b4(ran):
    """Kyle 9/18, Hanz 2026-10-05: distance decides local. No switch is drawn and none can flip it,
    yet the model keeps `local` and every save still writes both B4 cells from it.

    Mutation: put the Local job entry back in CONDITIONS, or stop writing `local` in conditionCells."""
    h = ran["hiddenLocal"]
    assert h["drawn"] is False
    assert "local" not in h["switchKeys"]
    assert h["modelLocal"] is False and h["modelLocalAfterToggle"] is False
    assert h["polishB4"] == "No" and h["epoxyB4"] == "No"


@needs_node
def test_a_typed_spec_section_reaches_the_saved_draft_from_the_beta_intake(ran):
    """Will, 2026-10-12: a spec typed on the intake has to reach the proposal. Run through the REAL
    readForm over the REAL page's named inputs: the spec section is saved as typed (a leading zero
    and a suffix intact), comes back on reopening, and clearing the box saves a blank so the draft
    does not hold on to a spec nobody wants.

    Mutation: rename the input or move it out of #intake-form (the harness stops finding it), or
    stop spreading the form in save()."""
    g = ran["gcSpec"]
    assert g["savedSpec"] == "033543-A" and g["savedAudience"] == "GC"
    assert g["reopenedWith"] == "033543-A" and g["reopenedAudience"] == "GC"
    assert g["blankSaved"] == ""
    for name in ("spec_section", "drawings_dated", "addenda_count", "finish_tag", "plan_sheet", "architect"):
        assert name in g["formNames"], name


@needs_node
def test_the_company_box_saves_reloads_and_saves_blank_from_the_v2_intake(ran):
    """#1030: the v2 intake's Company box, through the REAL readForm over the REAL page's inputs: a typed
    company reaches the saved draft, comes back on reopening, and a cleared box saves a blank.

    Mutation: rename the input or move it out of #intake-form (the harness stops finding it)."""
    c = ran["company"]
    assert "missing" not in c, "polish-intake.html has no contact_company input in #intake-form"
    assert c["saved"] == "Nearman Builders"
    assert c["reopenedWith"] == "Nearman Builders"
    assert c["blankSaved"] == ""


@needs_node
def test_the_beta_intake_repaints_the_drawings_box_after_it_fills_the_audience(ran):
    """js/audience-box.js looks at the radios when it loads, and this page fills them later, once
    its sandbox has settled, so hydrate() has to ask for a repaint after writeForm.

    Mutation: delete the TWAudienceBox.sync() call from hydrate() and a GC draft opens with the box
    hidden."""
    assert ran["gcSpec"]["syncsAfterBoot"] == 1


# -- FASTER (Hanz, 2026-11-05: "why is the lookup taking a bit some time") ------------------------------
# Measured that day: the public Photon answered in 3-5 s, the Census in 0.14 s from the VPS. The Census
# step used to wait for Photon, so an exact address was ~4 s away.

@needs_node
def test_a_slow_photon_no_longer_holds_up_the_census_row(addr):
    """Mutation: make censusStep wait for addr.photonDone again and the server is not asked while
    Photon is held (server == 0)."""
    s = addr["near"]["slowPhoton"]
    assert s["server"] == 1, "the Census is asked at its own 600 ms, not after Photon"
    assert s["rows"][0]["l1"] == "8200 Nieman Rd" and "US Census" in s["rows"][0]["l2"], s
    assert s["searching"], "while Photon is out the list says it is still searching"
    assert s["after"]["rows"][0] == "8200 Nieman Rd" and "Nieman Road" in s["after"]["rows"]
    assert not s["after"]["searching"], "once Photon has answered the line goes"


@needs_node
def test_an_address_both_find_is_shown_once_as_the_census_row(addr):
    rows = addr["near"]["dupOnce"]
    assert len(rows) == 1 and "US Census" in rows[0], rows


@needs_node
def test_the_office_row_is_drawn_on_the_keystroke(addr):
    """Mutation: drop the renderAddr() call in the input handler and the list is empty until Photon."""
    o = addr["near"]["officeNow"]
    assert o["photon"] == 0, "no timer has run yet"
    assert o["rows"] and o["rows"][0]["l1"] == "1707 E 123rd Ter", o
    assert o["searching"]


@needs_node
def test_a_text_already_asked_is_answered_from_memory(addr):
    """Mutation: drop the PHOTON_CACHE lookup and the third question goes to Photon again (3)."""
    c = addr["near"]["cached"]
    assert c["photon"] == 2, c
    assert c["rows"] > 0


@needs_node
def test_a_question_the_box_moved_past_is_aborted(addr):
    """Mutation: drop nextAbort's abort() and the first question is left running."""
    a = addr["near"]["aborted"]
    assert a["asked"] == 2 and a["firstAborted"] and not a["lastAborted"], a


@needs_node
def test_an_empty_photon_with_the_census_still_out_says_searching(addr):
    c = addr["near"]["censusOut"]
    assert c["searching"] and not c["noMatches"], c
    assert c["after"]["rows"] == ["8200 Nieman Rd"] and not c["after"]["searching"], c

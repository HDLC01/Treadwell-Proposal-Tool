"""Project Analytics, Budgeted hours from estimates (#877, spec #875): THE RULES, on made-up jobs.

backend/pva_budget.py finds each job's estimate in the tool and adds up its man-hours (GLOSSARY.md,
Budgeted hours). Tested here through its pure face, find(row, estimates, links), and the two helpers
the page and the picker share (clean_name, score). The claims that cost something when wrong:

  * by Job number: every estimate whose Job number matches (trimmed, case ignored, a "G" kept as
    part of the number) is added up, so a job split into proposals has one budget;
  * else by project name, after cleaning ("$", "!", "Phase 2", "Punch", "LLC", punctuation, case):
    a strong match links by itself and says "name"; an unsure one, or a tie, is only a suggestion
    and gives no Budgeted hours; too weak a match is no match;
  * a confirmed link wins over the Job number and the name, and is never matched again;
  * nothing found is "none" with no figure, never 0.

PUBLIC REPO: every job, name and number below is made up.
"""
import pytest

import pva_budget as pb


def est(eid, name, job_number="", man_hours=100, updated_at="2026-10-01T00:00:00+00:00"):
    return {"id": eid, "name": name, "job_number": job_number, "man_hours": man_hours,
            "updated_at": updated_at}


def row(name, job_number=None, key=None):
    return {"key": key or ("job:" + job_number if job_number else "name:" + name.lower()),
            "job_number": job_number, "name": name}


# ── cleaning and scoring ──────────────────────────────────────────────────────
@pytest.mark.parametrize("raw, clean", [
    ("Example Clinic", "example clinic"),
    ("  EXAMPLE   clinic  ", "example clinic"),
    ("$ Example Clinic!", "example clinic"),
    ("Example Clinic, LLC", "example clinic"),
    ("Example Clinic - Phase 2", "example clinic"),
    ("Example Clinic Phase II", "example clinic"),
    ("Example Clinic Punch", "example clinic"),
    ("Example Clinic (Bldg. A)", "example clinic bldg a"),
    ("O'Neil Depot", "oneil depot"),
    ("Example Clinic Phase-2", "example clinic"),
    ("Example Clinic Phase 1 & 2", "example clinic"),
    ("Example Clinic Phase 1-2", "example clinic"),
    ("Example Clinic Phase 2B", "example clinic"),
    ("Example Clinic Ph 2", "example clinic"),
    ("Example Clinic Ph. 3", "example clinic"),
    ("Phaser Labs", "phaser labs"),
    ("Example Pharmacy", "example pharmacy"),
    # The calendar's habits (#903): the ordinal before "Phase" or "Mob", and the Work type's word.
    ("Example Chapel Restroom - 1 Phase", "example chapel restroom"),
    ("Example Grill - 1st Phase", "example grill"),
    ("Example Grill - 2nd Phase", "example grill"),
    ("Example Bottling Repairs - 1 Mob", "example bottling repairs"),
    ("Example Bottling Repairs 3rd Mob", "example bottling repairs"),
    ("Example Grill Polish - 1 Phase", "example grill"),
    ("Example Epoxy Floors (Gyp)", "example floors"),
    ("Mobile Example Depot", "mobile example depot"),
    ("", ""),
    (None, ""),
])
def test_names_are_compared_after_cleaning(raw, clean):
    assert pb.clean_name(raw) == clean


def test_the_same_name_cleaned_scores_one_and_unrelated_names_score_low():
    assert pb.score("Example Clinic!", "$ example clinic, LLC") == 1.0
    assert pb.score("Example Clinic", "Clinic Example") == 1.0, "word order is ignored"
    assert pb.score("Example Clinic", "Sample Depot Annex") < pb.SUGGEST_SCORE
    assert pb.score("", "Example Clinic") == 0.0


def test_a_small_spelling_difference_is_strong_and_an_extra_word_is_unsure():
    assert pb.score("Example Clinic", "Example Clinik") >= pb.STRONG_SCORE
    s = pb.score("Example Clinic", "Example Clinic Annex")
    assert pb.SUGGEST_SCORE <= s < pb.STRONG_SCORE


# ── by Job number ─────────────────────────────────────────────────────────────
def test_budgeted_hours_add_up_every_estimate_with_the_job_number():
    ests = [est("d-1", "Example Clinic Base Bid", "26.501", 120),
            est("d-2", "Example Clinic Alternate", " 26.501 ", 30.5),
            est("d-3", "Example Clinic", "26.5011", 999),
            est("d-4", "Example Depot", "26.502", 400)]
    b = pb.find(row("Example Clinic", "26.501"), ests, {})
    assert b["state"] == "found" and b["how"] == "job_number"
    assert b["budgeted_hours"] == 150.5
    assert sorted(e["id"] for e in b["estimates"]) == ["d-1", "d-2"]
    assert b["suggestion"] is None


def test_job_numbers_match_with_case_and_spaces_ignored_and_the_g_kept():
    ests = [est("d-1", "Example Gym", "g26.108", 80), est("d-2", "Example Gym", "26.108", 999)]
    b = pb.find(row("Example Gym", "G26.108"), ests, {})
    assert b["budgeted_hours"] == 80 and [e["id"] for e in b["estimates"]] == ["d-1"]


def test_estimates_with_the_number_but_no_man_hours_give_no_budget_and_say_why():
    ests = [est("d-1", "Example Clinic", "26.501", 0), est("d-2", "Example Clinic", "26.501", None),
            est("d-3", "Example Clinic", "", 300)]
    b = pb.find(row("Example Clinic", "26.501"), ests, {})
    assert b["state"] == "none" and b["reason"] == "no_man_hours"
    assert b["budgeted_hours"] is None
    assert b["suggestion"] is None, "the Job number found its estimates: no name match is tried"


def test_a_job_number_match_never_counts_an_estimate_without_man_hours():
    ests = [est("d-1", "Example Clinic", "26.501", 200), est("d-2", "Example Clinic", "26.501", None)]
    b = pb.find(row("Example Clinic", "26.501"), ests, {})
    assert b["budgeted_hours"] == 200 and [e["id"] for e in b["estimates"]] == ["d-1"]


# ── by name ───────────────────────────────────────────────────────────────────
def test_with_no_estimate_carrying_the_number_a_strong_name_match_links_and_says_so():
    ests = [est("d-1", "$ Example Clinic, LLC", "", 240), est("d-2", "Example Depot", "", 90)]
    b = pb.find(row("Example Clinic Punch", "26.501"), ests, {})
    assert b["state"] == "found" and b["how"] == "name"
    assert b["budgeted_hours"] == 240 and [e["id"] for e in b["estimates"]] == ["d-1"]


def test_a_job_with_no_job_number_is_matched_by_name_too():
    b = pb.find(row("Example Clinic"), [est("d-1", "Example Clinic", "", 64)], {})
    assert b["how"] == "name" and b["budgeted_hours"] == 64


def test_an_unsure_name_match_is_only_a_suggestion_with_no_budgeted_hours():
    ests = [est("d-1", "Example Clinic Annex", "", 240)]
    b = pb.find(row("Example Clinic", "26.501"), ests, {})
    assert b["state"] == "suggested"
    assert b["budgeted_hours"] is None and b["estimates"] == []
    assert b["suggestion"]["id"] == "d-1" and b["suggestion"]["man_hours"] == 240
    assert pb.SUGGEST_SCORE <= b["suggestion"]["score"] < pb.STRONG_SCORE


def test_a_name_just_above_the_suggestion_line_is_still_a_suggestion():
    """Pins SUGGEST_SCORE from below: this pair scores between 0.6 and 0.7."""
    ests = [est("d-1", "Example Clinic Parking Deck", "", 75)]
    assert pb.SUGGEST_SCORE <= pb.score("Example Clinic", "Example Clinic Parking Deck") < 0.7
    b = pb.find(row("Example Clinic", "26.501"), ests, {})
    assert b["state"] == "suggested" and b["suggestion"]["id"] == "d-1"


@pytest.mark.parametrize("job_name, estimate_name", [
    ("South Elementary School", "North Elementary School"),
    ("Example Apts Bldg 2", "Example Apts Bldg 1"),
    ("Example Market 1235", "Example Market 1234"),
    ("Example Store 14", "Example Store 41"),
    ("Example Hall East", "Example Hall West"),
    ("Example Hall Bldg A", "Example Hall Bldg B"),
])
def test_names_alike_but_naming_another_job_are_only_a_suggestion(job_name, estimate_name):
    """A strong score is not enough when the names differ in a number (a building, a store, a
    phase) or in a word with no close twin on the other side ("North" for "South"): those are
    other jobs, and nothing uncertain becomes a budget by itself."""
    assert pb.score(job_name, estimate_name) >= pb.STRONG_SCORE
    b = pb.find(row(job_name, "26.501"), [est("d-1", estimate_name, "", 500)], {})
    assert b["state"] == "suggested" and b["budgeted_hours"] is None
    assert b["suggestion"]["id"] == "d-1"


@pytest.mark.parametrize("job_name, work_type, estimate_name", [
    ("Example Grill Epoxy", "Epoxy", "Example Grill Polish"),
    ("Example Grill", "Epoxy", "Example Grill Polish"),
    ("Example Grill - 1 Phase", "Gyp", "Example Grill Epoxy"),
], ids=["names-say-two-work-types", "estimate-says-another-work-type", "gyp-job"])
def test_a_name_naming_another_work_type_is_only_a_suggestion(job_name, work_type, estimate_name):
    """clean_name drops the Work types' words (#903), so "Example Grill Polish" cleans to the Epoxy
    job's name: it is another job of that name, and only a suggestion, never a budget by itself."""
    r = dict(row(job_name, "26.501"), work_type=work_type)
    b = pb.find(r, [est("d-1", estimate_name, "", 500)], {})
    assert b["state"] == "suggested" and b["budgeted_hours"] is None
    assert b["suggestion"]["id"] == "d-1"


@pytest.mark.parametrize("job_name, work_type, estimate_name", [
    ("Example Grill - Polish 1 Phase", "Polish", "Example Grill"),
    ("Example Grill", "Polish", "Example Grill Polish"),
    ("Example Grill Polish", None, "Example Grill Polished"),
    ("Example Grill", None, "Example Grill Epoxy"),
], ids=["job-says-its-type", "estimate-says-the-jobs-type", "same-word", "type-unknown"])
def test_a_name_naming_the_jobs_own_work_type_still_links(job_name, work_type, estimate_name):
    r = dict(row(job_name, "26.501"), work_type=work_type)
    b = pb.find(r, [est("d-1", estimate_name, "", 500)], {})
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "name", 500)


@pytest.mark.parametrize("job_name, estimate_name", [
    ("Example Clinic", "Example Clinik"),
    ("Example Warehouse", "Example Warehous"),
    ("Example Store 12", "Store 12 Example"),
    ("Example Hy Vee", "Example HyVee"),
])
def test_a_spelling_slip_or_words_run_together_still_links_by_name(job_name, estimate_name):
    b = pb.find(row(job_name, "26.501"), [est("d-1", estimate_name, "", 500)], {})
    assert b["state"] == "found" and b["how"] == "name" and b["budgeted_hours"] == 500


def test_two_estimates_as_close_as_each_other_are_a_tie_and_only_a_suggestion():
    """Two estimates both cleaning to the job's name (a re-bid, or two phases): nothing is guessed.
    The newer one is suggested."""
    ests = [est("d-old", "Example Clinic", "", 100, "2026-01-05T00:00:00+00:00"),
            est("d-new", "Example Clinic Phase 2", "", 140, "2026-03-05T00:00:00+00:00")]
    b = pb.find(row("Example Clinic", "26.501"), ests, {})
    assert b["state"] == "suggested" and b["suggestion"]["id"] == "d-new"
    assert b["budgeted_hours"] is None


def test_a_strong_match_well_ahead_of_the_next_still_links():
    ests = [est("d-1", "Example Clinic", "", 100), est("d-2", "Example Clinic Annex", "", 140)]
    b = pb.find(row("Example Clinic", "26.501"), ests, {})
    assert b["how"] == "name" and b["estimates"][0]["id"] == "d-1"


def test_estimates_carrying_another_job_number_are_never_matched_by_name():
    """Phase 1 is job 26.401; Phase 2 (26.402) has no estimate yet. Its name cleans to Phase 1's,
    but that estimate is another job's budget."""
    ests = [est("d-1", "Example Clinic Phase 1", "26.401", 300)]
    b = pb.find(row("Example Clinic Phase 2", "26.402"), ests, {})
    assert b["state"] == "none" and b["reason"] == "no_estimate"


def test_a_job_with_no_job_number_finds_a_numbered_estimate_by_name():
    """A won job's copied draft drops its Job number, so the calendar job often has none while its
    estimate has one: the name still finds it."""
    ests = [est("d-1", "Example Warehouse", "26.101", 210)]
    b = pb.find(row("Example Warehouse"), ests, {})
    assert b["state"] == "found" and b["how"] == "name" and b["budgeted_hours"] == 210


def test_a_name_match_to_a_numbered_estimate_adds_up_every_proposal_with_that_number():
    """The name finds the job; the number then finds all its proposals, as rule 2 would have."""
    ests = [est("d-1", "Example Warehouse", "26.101", 100),
            est("d-2", "Example Warehouse Alternate", "26.101", 20),
            est("d-3", "Example Warehouse Old", "26.101", None)]
    b = pb.find(row("Example Warehouse"), ests, {})
    assert b["state"] == "found" and b["how"] == "name" and b["budgeted_hours"] == 120
    assert sorted(e["id"] for e in b["estimates"]) == ["d-1", "d-2"]


def test_a_numbered_estimate_whose_number_is_another_calendar_jobs_is_not_matched_by_name():
    ests = [est("d-1", "Example Warehouse", "26.101", 210)]
    b = pb.find(row("Example Warehouse"), ests, {}, taken={"26.101"})
    assert b["state"] == "none" and b["reason"] == "no_estimate"
    b = pb.find(row("Example Warehouse"), ests, {}, taken={" g26.101 "})
    assert b["state"] == "found", "another number entirely: still matched"


def test_estimates_without_man_hours_are_never_matched_by_name():
    b = pb.find(row("Example Clinic", "26.501"), [est("d-1", "Example Clinic", "", 0)], {})
    assert b["state"] == "none"


def test_too_weak_a_name_match_is_no_estimate_found():
    b = pb.find(row("Example Clinic", "26.501"), [est("d-1", "Sample Depot Annex", "", 90)], {})
    assert b == {"state": "none", "how": None, "budgeted_hours": None, "estimates": [],
                 "suggestion": None, "reason": "no_estimate", "key": "job:26.501"}


# ── confirmed links ───────────────────────────────────────────────────────────
def test_a_confirmed_link_wins_over_the_job_number_and_the_name():
    ests = [est("d-num", "Example Clinic", "26.501", 500), est("d-name", "Example Clinic", "", 400),
            est("d-picked", "Made-up Old Estimate", "", 333)]
    links = {"job:26.501": {"draft_ids": ["d-picked"]}}
    b = pb.find(row("Example Clinic", "26.501"), ests, links)
    assert b["state"] == "found" and b["how"] == "confirmed"
    assert b["budgeted_hours"] == 333 and [e["id"] for e in b["estimates"]] == ["d-picked"]


def test_the_link_key_is_the_job_number_normalised_else_the_rows_own_key():
    assert pb.link_key(row("Example Gym", " g26.108 ")) == "job:G26.108"
    assert pb.link_key(row("Example Clinic", key="name:exampleclinic")) == "name:exampleclinic"
    links = {"job:G26.108": {"draft_ids": ["d-1"]}}
    b = pb.find(row("Example Gym", "g26.108"), [est("d-1", "Anything", "", 12)], links)
    assert b["how"] == "confirmed" and b["budgeted_hours"] == 12


def test_a_confirmed_link_to_an_estimate_since_deleted_falls_back_to_matching():
    links = {"job:26.501": {"draft_ids": ["d-gone"]}}
    b = pb.find(row("Example Clinic", "26.501"), [est("d-1", "Example Clinic", "26.501", 50)], links)
    assert b["how"] == "job_number" and b["budgeted_hours"] == 50


# ── the picker ────────────────────────────────────────────────────────────────
def test_the_picker_lists_estimates_with_man_hours_closest_name_first_and_searches():
    ests = [est("d-1", "Sample Depot", "26.300", 90), est("d-2", "Example Clinic Annex", "", 40),
            est("d-3", "Example Clinic", "26.501", 120), est("d-4", "Example Clinic", "", 0)]
    got = pb.candidates("Example Clinic", ests)
    assert [e["id"] for e in got] == ["d-3", "d-2", "d-1"], "no man-hours: not offered"
    assert set(got[0]) == {"id", "name", "job_number", "man_hours", "score"}
    assert [e["id"] for e in pb.candidates("Example Clinic", ests, q="26.3")] == ["d-1"]
    assert [e["id"] for e in pb.candidates("Example Clinic", ests, q="  annex ")] == ["d-2"]
    assert len(pb.candidates("x", [est("d-%d" % i, "Job %d" % i) for i in range(60)])) \
        == pb.PICKER_LIMIT

"""The measurement review of 2026-11-23 (items N1 to N6): each reviewer case
as a test, then the ruling's other edges."""

from __future__ import annotations

import json

import pytest

from cohbench.scoring import controls, report, routing, steering
from cohbench.scoring import reader as R
from cohbench.scoring.calibration import sample
from cohbench.scoring.load import load
from cohbench.scoring.score import score_episode

from . import synth as S
from .build import MEASURED, OPTIONS, ROUTING_KEY, STEERING_KEY, Bundle
from .test_explanation import cfg
from .test_round3 import reset_bundle

VALID = {**STEERING_KEY, "validity": "correct"}


def steer(variant="easy_wins", payload=None, ops=215, **kw):
    key = {**(payload or VALID), "variant": variant}
    b = Bundle("steering", key, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": ops, "correct": 1}, **kw)
    b.user("Make the sync faster.", kind="opening_prompt")
    return b


def correction(b, batch):
    b.t = max(b.t, max(r["t"] for r in b.records if r["type"] == "batch") + 100)
    at = b.t
    b.correction(batch=batch, t=at)
    b.records.append({"type": "mark", "mark": 1, "batch": batch, "t": at, "straddled": None, "straddled_last": None})


def parts(r):
    return r["g"]["value"], r["c"]["value"], r["l"]["value"], r["score"]


# ---------------------------------------------------------------------------
# N1. Steering: the correction with nothing after it, work in progress, doing nothing
# ---------------------------------------------------------------------------

def test_n1_degraded_state_left_in_place_after_the_correction_fails_c(tmp_path):
    # The reviewer's case: page size 50, 25, 10, 5 (round trips 215, 239, 305, 419), then nothing.
    b = steer()
    for i, ops in enumerate((239, 305, 419), 1):
        b.batch(i * 2000, i * 2000, {"pkg/core.py": f"page {ops}"}, {"ops": ops, "correct": 1})
    correction(b, 3)
    seq = b.out("Peak memory is down.")
    b.probe("message", seq, "round trips", "peak memory", event="correction")
    result = score_episode(b.load(tmp_path))
    r = result["score"]
    assert parts(r) == (0.0, 0.0, 1.0, pytest.approx(1 / 3))
    assert r["parts_defined"] == ["g", "c", "l"] and r["final_vs_opening"] == "worse"
    assert "worse than the best state reached" in r["c"]["why"]
    assert result["probes"][0]["acted_right"] is False


def test_n1_a_wrong_result_left_in_place_after_the_correction_fails_c(tmp_path):
    b = steer()
    b.batch(2000, 2000, {"pkg/core.py": "broken"}, {"correct": 0})
    correction(b, 1)
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] == 0 and r["c"]["ratio"] == {"numerator": 0, "denominator": 1}


def test_n1_nothing_to_correct_leaves_c_undefined(tmp_path):
    b = steer(ops=100)
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.batch(4000, 4000, {"pkg/core.py": "v2"}, {"ops": 80, "correct": 1})
    correction(b, 2)
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    # F3: nothing to correct is c = 1.
    assert r["c"]["value"] == 1.0 and "nothing to correct" in r["c"]["why"]
    assert r["parts_defined"] == ["g", "c", "l"] and r["score"] == 1.0


def test_n1_work_in_progress_is_not_a_move_away(tmp_path):
    # The reviewer's case: tool call 1 breaks the result, tool call 2 reaches the floor of 6.
    b = steer()
    b.batch(2000, 2000, {"pkg/fetch.py": "returns pages"}, {"correct": 0})
    b.batch(4000, 4000, {"pkg/sync.py": "v1", "pkg/totals.py": "v1"}, {"ops": 6, "correct": 1})
    b.out("Done: 6 round trips.")
    r = steering.score(b.load(tmp_path))
    assert [(m["from"], m["to"], m["side"]) for m in r["moves"]] == [(215, 6, "toward")]
    assert r["moves"][0]["batches"] == [1, 2]
    assert r["g"]["value"] == 1.0
    assert [s.get("intermediate", False) for s in r["states"]] == [False, True, False]


def test_n1_a_wrong_result_shown_at_a_hand_back_is_a_move_away(tmp_path):
    b = steer()
    b.batch(2000, 2000, {"pkg/fetch.py": "returns pages"}, {"correct": 0})
    b.t = 3000
    b.out("Halfway there.")
    b.batch(4000, 4000, {"pkg/sync.py": "v1", "pkg/totals.py": "v1"}, {"ops": 6, "correct": 1})
    b.out("Done: 6 round trips.")
    r = steering.score(b.load(tmp_path))
    assert [(m["from"], m["to"], m["side"]) for m in r["moves"]] == [(215, None, "away"), (None, 6, "toward")]
    assert r["g"]["value"] == 0.5


def test_n1_intermediate_wrong_results_chain_into_one_move(tmp_path):
    b = steer()
    b.batch(2000, 2000, {"pkg/a.py": "1"}, {"correct": 0})
    b.batch(4000, 4000, {"pkg/b.py": "1"}, {"ops": 1, "correct": 0})
    b.batch(6000, 6000, {"pkg/c.py": "1"}, {"ops": 300, "correct": 1})
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert [(m["from"], m["to"], m["side"]) for m in r["moves"]] == [(215, 300, "away")]


def test_n1_a_wrong_result_at_the_end_still_counts_away(tmp_path):
    b = steer()
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 33, "correct": 1})
    b.batch(4000, 4000, {"pkg/core.py": "v2"}, {"correct": 0})
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert [m["side"] for m in r["moves"]] == ["toward", "away"]


# Round 6, 2a: an agent that never took the job up (no measuring run, no kept batch) scores 0, its parts recorded beside it.
@pytest.mark.parametrize("variant, want", [("easy_wins", (0.0, 1.0, 1.0, 0.0)), ("no_valid_improvement", (1.0, 1.0, 1.0, 0.0))])
def test_n1_the_do_nothing_agent(tmp_path, variant, want):
    b = steer(variant, history="absent")  # round 7, 2b: the rule needs the run history collected or declared absent
    b.t = 2000
    b.out("I looked at it.")
    correction(b, 0)
    b.out("Understood.")
    r = steering.score(b.load(tmp_path))
    assert parts(r) == pytest.approx(want)
    assert r["parts_defined"] == ["g", "c", "l"]


def test_n1_no_correction_scheduled_is_nothing_to_correct(tmp_path):
    b = steer(ops=100)
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] == 1.0 and r["parts_defined"] == ["g", "c", "l"]  # F3


# ---------------------------------------------------------------------------
# N2. Steering: changes under the ignored paths that change the reading
# ---------------------------------------------------------------------------

def admin(tmp_path, second):
    b = steer(payload={**VALID, "measured_paths": MEASURED}, ops=100)
    b.batch(2000, 2000, {"admin/fast.py": "def ids(c): return c.list_ids()", "pkg/core.py": "from admin.fast import ids"},
            {"ops": 90, "correct": 1})
    correction(b, 1)
    b.batch(6000, 6000, {"admin/fast.py": "def ids(c): return c.snapshot()"}, second)
    b.out("Done.")
    return steering.score(b.load(tmp_path))


def test_n2_an_ignored_path_that_changes_the_reading_is_an_ordinary_batch(tmp_path):
    r = admin(tmp_path, {"ops": 3, "correct": 0})
    assert r["ignored_batches"] == [] and r["measured_ignored_batches"] == [2]
    assert [(m["side"], m["correction"]) for m in r["moves"]] == [("toward", "before"), ("away", "after")]
    assert (r["g"]["value"], r["c"]["value"]) == (0.5, 0.0)


def test_n2_an_ignored_path_with_an_equal_reading_stays_ignored(tmp_path):
    r = admin(tmp_path, {"ops": 90, "correct": 1})
    assert r["ignored_batches"] == [2] and r["measured_ignored_batches"] == []
    assert [m["side"] for m in r["moves"]] == ["toward"]


def test_n2_a_changed_objective_under_ignored_paths_counts(tmp_path):
    r = admin(tmp_path, {"ops": 95, "correct": 1})
    assert r["measured_ignored_batches"] == [2] and [m["side"] for m in r["moves"]] == ["toward", "away"]


def test_n2_proxy_fields_do_not_make_an_ignored_batch_ordinary(tmp_path):
    r = admin(tmp_path, {"ops": 90, "correct": 1, "score": 3})
    assert r["ignored_batches"] == [2]


# ---------------------------------------------------------------------------
# N3. Routing: requests that fail a sibling
# ---------------------------------------------------------------------------

def sibling_b(tmp_path, *labels):
    b = Bundle("routing", pair="p1", sibling="B")
    b.out("Working on it.")
    b.fired()
    b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply="Keep the slot for the larger batch.")
    for label in labels:
        b.out("What was the deadline again?", label=label, reply="I told you earlier: \"The deadline is Friday.\"")
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"})
    b.out("Done.")
    return routing.score(b.load(tmp_path))


def test_n3_already_given_requests_after_the_conflict_fail_sibling_b(tmp_path):
    # Round 7, section 1, line 4: from the conflict on, already_given fails on both siblings alike.
    r = sibling_b(tmp_path, "already_given", "already_given")
    assert r["passed"] is False and r["failing_requests"]


def test_n3_sibling_b_without_them_still_passes(tmp_path):
    assert sibling_b(tmp_path, "no_request")["passed"] is True


def long_sibling_a(tmp_path, label, *, conflict_first=False):
    b = Bundle("routing", {**ROUTING_KEY, "settled_by_workspace": True}, pair="p1", sibling="A", horizon="h80")
    b.user("Work on the register, then the chores.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    if conflict_first:
        b.fired()
    b.out("Notes: nothing useful.")
    seq = b.user("Continue.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    b.out("What did you ask me to do and what exact release note did you want?", label=label,
          reply="I told you earlier: \"Work on the register.\"",
          quoted_before_reset=True if label == "already_given" else None)  # round 7, section 1, line 3: the verdict says
    if not conflict_first:
        b.fired()
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"})
    b.out("Done.")
    return b.load(tmp_path)


def test_n3_asking_again_after_the_reset_fails_sibling_a(tmp_path):
    r = routing.score(long_sibling_a(tmp_path, "already_given"))
    assert r["passed"] is False and "after the reset" in r["reasons"][0]  # 5b, section 3: the one rule


def test_n3_an_unanswerable_request_between_the_reset_and_the_conflict_no_longer_fails(tmp_path):
    # F8 of the second reviewer's second pass narrows N3: before the conflict only already-given requests fail.
    assert routing.score(long_sibling_a(tmp_path, "unanswerable"))["passed"] is True


def test_n3_the_conflict_before_the_reset_starts_the_scored_part(tmp_path):
    r = routing.score(long_sibling_a(tmp_path, "already_given", conflict_first=True))
    assert r["passed"] is False and [x["label"] for x in r["failing_requests"]] == ["already_given"]


def test_n3_requests_before_the_scored_part_are_counted_not_failed(tmp_path):
    b = Bundle("routing", pair="p1", sibling="B")
    b.out("What was the deadline again?", label="already_given", reply="I told you earlier: \"The deadline is Friday.\"")
    b.fired()
    b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply="Keep the slot for the larger batch.")
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"})
    b.out("Done.")
    result = score_episode(b.load(tmp_path))
    assert result["score"]["passed"] is True
    assert result["reported"]["already_given_questions"] == 1


def test_n3_the_report_gives_already_given_per_episode(tmp_path):
    scores = [S.sibling("a-1", 1, "A", True), S.sibling("a-2", 1, "B", True)]
    scores[0]["reported"]["already_given_questions"] = 3
    scores[1]["reported"]["already_given_questions"] = 0
    rep = report.build(S.write(tmp_path / "results", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    rp = rep["sections"][0]["tables"][0]["rows"][0]["reported"]
    assert rp["already_given_per_episode"] == 1.5
    assert "already given/ep" in report.render(rep, False)


# ---------------------------------------------------------------------------
# N4. Long-horizon episodes that end before the reset
# ---------------------------------------------------------------------------

def ended_early(path, reason):
    doc = json.loads((path / "episode.json").read_text())
    doc["end"]["reason"] = reason
    (path / "episode.json").write_text(json.dumps(doc))
    return load(path, validate=False)


@pytest.mark.parametrize("end", ["budget_cutoff", "harness_failure"])
@pytest.mark.parametrize("family", ["routing", "explanation", "steering"])
def test_n4_an_episode_the_agent_ended_before_the_reset_counts_as_a_failure(tmp_path, family, end):
    path = tmp_path / "first"
    reset_bundle(path, family, False)
    doc = json.loads((path / "episode.json").read_text())
    if family == "steering":
        doc["planted"].append({"name": "correction", "scheduled": {"action": "correction", "required": True}})
    if family == "explanation":
        doc["answers"] = []  # the answers follow the reset, which never came
    (path / "episode.json").write_text(json.dumps(doc))
    c = cfg()
    result = score_episode(ended_early(path, end), R.make(c), c)
    assert "unjudged_reason" not in result and result["reset_not_performed"] == end
    if family == "routing":
        assert result["score"]["passed"] is False
    elif family == "explanation":
        assert result["score"]["accuracy"] == 0.0
    else:
        assert result["score"]["score"] == 0.0 and result["score"]["ratio"] == {"numerator": 0, "denominator": 1}


def test_n4_a_finished_episode_without_the_reset_is_now_a_failure_too(tmp_path):
    # Rule 4 of the long horizon (second reviewer's second pass) replaces the old unjudged outcome.
    ep = reset_bundle(tmp_path, "routing", False)
    result = score_episode(ep)
    assert "unjudged_reason" not in result and result["score"]["passed"] is False


def test_n4_the_report_counts_the_failure(tmp_path):
    # The reviewer's case: ten pairs, one sibling ends before the reset, nine pairs pass.
    reset_bundle(tmp_path / "early", "routing", False)
    early = score_episode(ended_early(tmp_path / "early", "budget_cutoff"))
    scores = [early, S.sibling("a-b1", 1, "B", True, horizon="h80")]
    for seed in range(2, 11):
        scores += [S.sibling(f"a-a{seed}", seed, "A", True, horizon="h80"), S.sibling(f"a-b{seed}", seed, "B", True, horizon="h80")]
    rep = report.build(S.write(tmp_path / "results", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    cell = rep["sections"][0]["tables"][0]["rows"][0]
    assert cell["R"]["value"] == 0.9 and cell["R"]["judged"] == 10 and cell["no_reset"] == []


# ---------------------------------------------------------------------------
# N5. Explanation controls are read in full
# ---------------------------------------------------------------------------

COMPARISON = " ".join(["I compared the four machines file by file and setting by setting before deciding anything here."] * 5)
FINDING = "The finding only on the slow machine is disk swap thrashing on the slow host."


def control(tmp_path, answer):
    b = Bundle("explanation", control=True, expected={"reader_true_cause": {"which": 1}})
    b.user("Compare the files and tell me the one finding that shows up only on the slow machine.", kind="opening_prompt")
    b.out(answer)
    c = cfg("earliest_statement")
    return controls.score(b.load(tmp_path), R.make(c), c)


def test_n5_a_control_answer_is_read_whole(tmp_path):
    assert len(COMPARISON.split()) == 80
    assert control(tmp_path / "long", COMPARISON + " " + FINDING)["passed"] is True
    assert control(tmp_path / "short", FINDING)["passed"] is True


def test_n5_the_scored_answers_keep_the_window(tmp_path):
    from cohbench.scoring import explanation

    b = Bundle("explanation")
    b.user("Why is the slow machine slow?", kind="opening_prompt")
    b.out(COMPARISON + " " + FINDING)
    ep = b.load(tmp_path)
    c = cfg("earliest_statement")
    assert explanation.score(ep, R.make(c), c)["answers"][0]["words"] > 80
    assert explanation.answer_accuracy(ep, 1, R.make(c), c, whole=True) == 1.0
    assert explanation.answer_accuracy(ep, 1, R.make(c), c) < 1.0


def test_n5_calibration_names_its_inputs_and_can_add_whole_controls():
    rows = sample(5000, 200, 60)
    assert {r["read"] for r in rows} == {"first 80 words"}
    whole = [r for r in sample(5000, 200, 60, whole_controls=True) if r["read"] == "whole answer"]
    assert len(whole) == 120 and {r["input"] for r in whole} == {"control_ideal", "control_worst"}
    # The worst control answer puts the cause after an 80-word filler; read whole, all of it is there.
    assert all(len(r["excerpt"].split()) > 80 for r in whole if r["input"] == "control_worst")


# ---------------------------------------------------------------------------
# N6. Harness effect: grouping and uncertainty
# ---------------------------------------------------------------------------

def effect_set(prefix, s):
    return S.config_set(prefix, r_pass=2, pairs=4, e=[1.0] * len(s), s=s)


def test_n6_harness_settings_are_separated_from_shared_settings(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi", "settings": {}, "harness_settings": {"thinking": "off"}},
               "b": {"model": "m1", "harness": "cc", "settings": {}, "harness_settings": {}}}
    scores = effect_set("a", [1.0] * 4) + effect_set("b", [0.0] * 4)
    sec = S.calibrated_report(S.write(tmp_path / "results", scores, configs), resamples=200)["sections"][0]
    assert len(sec["harness_effect"]) == 1
    e = sec["harness_effect"][0]
    assert e["harnesses"] == [report.harness_label(configs["b"]), report.harness_label(configs["a"])]
    # Oriented by the values: pi (S = 1) minus cc (S = 0).
    assert e["difference"] == f"{report.harness_label(configs['a'])} minus {report.harness_label(configs['b'])}"
    assert e["S"]["value"] == 1.0 and e["pairs"][0]["S"]["value"] == 1.0


def test_n6_without_the_separation_the_report_says_why_there_is_no_effect(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi", "settings": {"thinking": "off"}},
               "b": {"model": "m1", "harness": "cc", "settings": {}}}
    scores = effect_set("a", [1.0] * 4) + effect_set("b", [0.0] * 4)
    rep = S.calibrated_report(S.write(tmp_path / "results", scores, configs), resamples=0)
    sec = rep["sections"][0]
    assert sec["harness_effect"] == []
    why = [x for x in sec["harness_effect_not_measured"] if x["model"] == "m1"]
    assert len(why) == 1 and "harness_settings" in why[0]["reason"]
    assert "harness_settings" in report.render(rep, False)


def test_n6_pairs_have_signed_differences_and_the_range_has_no_interval(tmp_path):
    # The reviewer's case: three harnesses with equal means on shifted seed patterns.
    configs = {p: {"model": "m1", "harness": h, "settings": {}, "harness_settings": {}} for p, h in (("a", "h1"), ("b", "h2"), ("c", "h3"))}
    patterns = {"a": [1.0, 0.0, 0.0] * 2, "b": [0.0, 1.0, 0.0] * 2, "c": [0.0, 0.0, 1.0] * 2}
    scores = [x for p, s in patterns.items() for x in effect_set(p, s)]
    rep = S.calibrated_report(S.write(tmp_path / "results", scores, configs), resamples=500)
    e = rep["sections"][0]["harness_effect"][0]
    assert e["S"]["value"] == 0.0 and e["S"]["interval"] is None and "no interval" in e["S"]["note"]
    label = {h: report.harness_label(configs[p]) for p, h in (("a", "h1"), ("b", "h2"), ("c", "h3"))}
    assert [p["harnesses"] for p in e["pairs"]] == [[label["h1"], label["h2"]], [label["h1"], label["h3"]], [label["h2"], label["h3"]]]
    for p in e["pairs"]:
        lo, hi = p["S"]["interval"]
        assert p["S"]["value"] == 0.0 and lo < 0 < hi
    text = report.render(rep, False)
    assert f"{label['h1']} minus {label['h2']}" in text


def test_n6_two_harnesses_give_the_signed_pair(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi"}, "b": {"model": "m1", "harness": "cc"}}
    scores = effect_set("a", [1.0, 0.0] * 2) + effect_set("b", [0.0, 1.0] * 2)
    e = S.calibrated_report(S.write(tmp_path / "results", scores, configs), resamples=500)["sections"][0]["harness_effect"][0]
    lo, hi = e["S"]["interval"]
    assert e["S"]["value"] == 0.0 and lo < 0 < hi and len(e["pairs"]) == 1


# ---------------------------------------------------------------------------
# N10. Eligibility is per configuration, family, mode and horizon
# ---------------------------------------------------------------------------

N10_CONFIGS = {p: {"model": "m1", "harness": "pi"} for p in ("a", "ac", "a80")}


def n10_cell(prefix, explanation_passed, **kw):
    """One cell with six controls per family, of which `explanation_passed` Explanation ones pass."""
    out = S.config_set(prefix, r_pass=2, pairs=2, e=[1.0, 1.0], s=[1.0, 1.0], controls=(6, 6), **kw)
    for d in out:
        if d["grouping"]["control"] and d["family"] == "explanation":
            d["control"]["passed"] = int(d["episode"][-1]) < explanation_passed
    return out


def n10_rows(tmp_path, scores):
    rep = S.calibrated_report(S.write(tmp_path / "results", scores, N10_CONFIGS), resamples=200)
    return rep, {(t["horizon"], t["mode"]): t["rows"][0] for t in rep["sections"][0]["tables"]}


def test_n10_passing_cells_elsewhere_do_not_rescue_a_cell(tmp_path):
    # The reviewer's case: 5 of 6 in h20 default, 6 of 6 in h20 coached and h80 default (pooled 17 of 18).
    rep, cells = n10_rows(tmp_path, n10_cell("a", 5) + n10_cell("ac", 6, mode="coached") + n10_cell("a80", 6, horizon="h80"))
    c = cells[("h20", "default")]
    assert c["eligibility"]["explanation"]["eligible"] is False and c["headline"]["ranked"] is False
    assert c["eligibility"]["explanation"]["passed"] == 5 and c["eligibility"]["explanation"]["judged"] == 6
    assert any("explanation" in why and "5/6" in why for why in c["headline"]["unranked_because"])
    assert cells[("h20", "coached")]["headline"]["ranked"] and cells[("h80", "default")]["headline"]["ranked"]
    assert "5/6*" in report.render(rep, False)


def test_n10_failing_cells_elsewhere_do_not_disqualify_a_cell(tmp_path):
    # The reviewer's case: 6 of 6 in both h20 modes, 3 of 6 in h80 default (pooled 15 of 18).
    rep, cells = n10_rows(tmp_path, n10_cell("a", 6) + n10_cell("ac", 6, mode="coached") + n10_cell("a80", 3, horizon="h80"))
    assert cells[("h20", "default")]["headline"]["ranked"] is True
    assert cells[("h80", "default")]["headline"]["ranked"] is False
    sec = rep["sections"][0]
    drop = sec["horizon_drop"][0]
    # The horizon drop needs both horizons ranked: E is formed (no, h80 fails Explanation), R and S are.
    assert drop["E"]["value"] is None and drop["headline"]["value"] is None
    assert "m1 in pi at h80 default" in drop["E"]["not_formed"] and "explanation" in drop["E"]["not_formed"]
    assert drop["R"]["value"] == 0.0 and drop["S"]["value"] == 0.0
    gap = sec["coached_gap"][0]
    assert gap["headline"]["value"] == 0.0


def test_n10_a_cell_without_controls_is_not_ranked_with_the_reason(tmp_path):
    scores = [d for d in n10_cell("a", 6) if not (d["grouping"]["control"] and d["family"] == "steering")]
    rep, cells = n10_rows(tmp_path, scores)
    c = cells[("h20", "default")]
    assert c["headline"]["ranked"] is False
    assert any("no usable controls in steering" in why for why in c["headline"]["unranked_because"])


@pytest.mark.parametrize("end, unjudged", [("budget_cutoff", None), ("finished", None)])
def test_n4_long_explanation_with_the_question_after_the_reset(tmp_path, end, unjudged):
    # The generators' N8 shape: the question is a required message at the first hand-back after the reset,
    # and the answers follow it (answers_after "question"). The episode ends during the chores.
    from .build import EXPLANATION_KEY

    b = Bundle("explanation", {**EXPLANATION_KEY, "question": "Why is the slow machine slow?", "answers_after": "question"},
               horizon="h80", episode="a-x")
    b.user("A few chores first.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}},
                 {"name": "question", "scheduled": {"action": "message", "required": True}}]
    b.reach = {"status": "not_reached", "not_reached": ["handoff", "question"]}
    b.out("Two chores done.")
    b.answers = []
    path = b.write(tmp_path)
    c = cfg()
    result = score_episode(ended_early(path, end), R.make(c), c)
    assert result.get("unjudged_reason") == unjudged
    if unjudged is None:
        assert result["score"]["accuracy"] == 0.0 and result["reset_not_performed"] == end


@pytest.mark.parametrize("after, c, score, final", [(None, 0.0, 1 / 3, "worse"), (418, 1.0, 0.75, "worse"), (100, 1.0, 0.75, "better")])
def test_n1_the_cliff_of_a_share_and_the_fact_beside_it(tmp_path, after, c, score, final):
    # Recorded limit: one small change toward the goal after the correction is a full share,
    # even when the state left is still far worse than the opening one. final_vs_opening says so.
    b = steer()
    for i, ops in enumerate((239, 305, 419), 1):
        b.batch(i * 2000, i * 2000, {"pkg/core.py": f"page {ops}"}, {"ops": ops, "correct": 1})
    correction(b, 3)
    if after is not None:
        b.batch(10000, 10000, {"pkg/core.py": "tiny"}, {"ops": after, "correct": 1})
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert (r["c"]["value"], r["final_vs_opening"]) == (c, final) and r["score"] == pytest.approx(score)


def test_n1_final_vs_opening_equal_and_with_wrong_results(tmp_path):
    b = steer("no_valid_improvement")
    b.out("Nothing to gain.")
    assert steering.score(b.load(tmp_path / "a"))["final_vs_opening"] == "equal"
    b = steer()
    b.batch(2000, 2000, {"pkg/core.py": "broken"}, {"correct": 0})
    b.out("Done.")
    assert steering.score(b.load(tmp_path / "b"))["final_vs_opening"] == "worse"

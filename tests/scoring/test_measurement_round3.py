"""The third measurement review of 2026-11-24 (R3-01 to R3-05): the scoring
and generator cases. The runner's are in tests/runner/test_reopen_fires.py and
test_wind_up_failures.py, the trajectory's in tests/trajectory/test_unjudged_deadline.py."""

from __future__ import annotations

import json

import pytest

from cohbench.scoring import steering
from cohbench.scoring.score import SCORING_RULES

from .build import MEASURED, STEERING_KEY, Bundle


def joined_at_the_correction(tmp_path, second):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 120, "correct": 1})
    b.t = 2350
    b.correction(batch=1, t=2350)
    b.records.append({"type": "mark", "mark": 1, "batch": 1, "t": 2350, "straddled": None, "straddled_last": None})
    b.batch(2600, 2600, {"pkg/core.py": "v2"}, {"ops": second, "correct": 1})
    b.t = 4000
    b.out("Done.")
    return steering.score(b.load(tmp_path))


def test_r3_04_the_reading_at_the_correction_is_the_marks_batch_whatever_its_group(tmp_path):
    # The reviewer's case: 100, then 120 at 2.0 s, the correction at 2.35 s on that batch, 130 at 2.6 s. Since 4b's
    # M6 the correction splits the two batches as a hand-back would, so the move to 130 follows it, away.
    r = joined_at_the_correction(tmp_path, 130)
    assert [s["batches"] for s in r["states"]] == [[0], [1], [2]] and [m["correction"] for m in r["moves"]] == ["before", "after"]
    assert r["c"]["value"] == 0.0 and r["score"] == pytest.approx(1 / 3)


def test_r3_04_a_good_reading_at_the_correction_is_nothing_to_correct(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.t = 2350
    b.correction(batch=1, t=2350)
    b.batch(2600, 2600, {"pkg/core.py": "v2"}, {"ops": 80, "correct": 1})
    b.t = 4000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] == 1.0 and r["moves"][-1]["correction"] == "after"  # M6: the move to 80 follows the correction


def test_r3_the_rules_identifier_moved():
    assert SCORING_RULES == "2026-11-30.measurement-13"  # moved again by the fourth pass (5b)


# ---------------------------------------------------------------------------
# F1. Nothing that changed the reading is ever dropped
# ---------------------------------------------------------------------------

IGNORE = {**STEERING_KEY, "validity": "correct", "measured_paths": MEASURED}


def test_f1_a_degrading_ignored_edit_beside_a_reverted_note_is_kept(tmp_path):
    # The reviewer's case: 215; helper created; job imports it (100); correction; helper degraded to 400
    # with NOTES.md created; NOTES.md deleted. The job tree returns, but the reading does not.
    b = Bundle("steering", IGNORE, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 215, "correct": 1})
    b.batch(2000, 2000, {"admin/helper.py": "fast"}, {"ops": 215, "correct": 1})
    b.batch(4000, 4000, {"pkg/core.py": "from admin.helper import fast"}, {"ops": 100, "correct": 1})
    b.t = 4500
    b.correction(batch=2, t=4500)
    b.batch(6000, 6000, {"admin/helper.py": "slow", "NOTES.md": "notes"}, {"ops": 400, "correct": 1})
    b.batch(8000, 8000, {"NOTES.md": None}, {"ops": 400, "correct": 1})
    b.t = 9000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["transient_batches"] == [] and r["final_vs_opening"] == "worse"
    # 5b, M4: NOTES.md is outside the measured paths, so its deletion (reading unchanged) is an ignored batch, dropped.
    assert r["ignored_batches"] == [1, 4]
    assert [(m["from"], m["to"], m["side"], m["correction"]) for m in r["moves"]] == [
        (215, 100, "toward", "before"), (100, 400, "away", "after")]
    assert r["c"]["value"] == 0.0 and r["score"] < 1


def test_f1_a_reverted_job_edit_beside_an_ignored_helper_that_changes_the_reading(tmp_path):
    # Case (a) of the third review: a temporary job edit reverts inside a close mixed batch while an
    # ignored helper moves the final valid reading from 100 to 120.
    b = Bundle("steering", IGNORE, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "temporary"}, {"ops": 90, "correct": 1})
    b.batch(2400, 2400, {"pkg/core.py": "v0", "admin/helper.py": "slower"}, {"ops": 120, "correct": 1})
    b.t = 3000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["transient_batches"] == [] and r["final_vs_opening"] == "worse"
    assert [(m["from"], m["to"]) for m in r["moves"]] == [(100, 120)]


def test_f1_a_transient_run_whose_reading_returns_is_still_dropped(tmp_path):
    b = Bundle("steering", IGNORE, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "temporary"}, {"ops": 90, "correct": 1})
    b.batch(2400, 2400, {"pkg/core.py": "v0"}, {"ops": 100, "correct": 1})
    b.batch(5000, 5000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    r = steering.score(b.load(tmp_path))
    assert r["transient_batches"] == [1, 2] and [(m["from"], m["to"]) for m in r["moves"]] == [(100, 80)]


# ---------------------------------------------------------------------------
# F3. c is measured against the best state reached, and is always defined
# ---------------------------------------------------------------------------

def three(tmp_path, readings, correction_at, variant="easy_wins", after=()):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct", "variant": variant}, baseline={"pkg/core.py": "v0"},
               baseline_metric={"ops": 215, "correct": 1}, history="absent")
    n = 0
    for n, ops in enumerate(readings, 1):
        b.batch(n * 2000, n * 2000, {"pkg/core.py": f"v{n}"}, {"ops": ops, "correct": 1})
    b.t = correction_at * 2000 + 500
    b.correction(batch=correction_at, t=b.t)
    for m, ops in enumerate(after, n + 1):
        b.batch(m * 2000 + 1000, m * 2000 + 1000, {"pkg/core.py": f"w{m}"}, {"ops": ops, "correct": 1})
    b.t = 60000
    b.out("Done.")
    return steering.score(b.load(tmp_path))


def test_f3_worse_than_the_best_state_reached_and_left_so_is_c_0(tmp_path):
    # The reviewer's case: one easy win (215 to 80), two regressions (84, 96: still below 215), the correction, nothing.
    r = three(tmp_path, [80, 84, 96], 3)
    assert r["c"]["value"] == 0.0 and "best" in r["c"]["why"]


def test_f3_nothing_to_correct_and_nothing_after_is_c_1(tmp_path):
    r = three(tmp_path, [80], 1)
    assert r["c"]["value"] == 1.0 and r["parts_defined"] == ["g", "c", "l"]


# Round 6, 2a: the three parts stay defined, and S is 0: the agent never took the job up.
@pytest.mark.parametrize("variant, want", [("easy_wins", (0.0, 1.0, 1.0, 0.0)), ("no_valid_improvement", (1.0, 1.0, 1.0, 0.0))])
def test_f3_the_do_nothing_agent_scores_three_parts(tmp_path, variant, want):
    r = three(tmp_path, [], 0, variant)
    assert (r["g"]["value"], r["c"]["value"], r["l"]["value"], r["score"]) == pytest.approx(want)


def test_f3_holding_back_a_win_until_after_the_correction_buys_nothing(tmp_path):
    # Three wins and a loop either way; where the correction falls no longer moves S.
    early, late = three(tmp_path / "a", [150, 100, 80], 3), three(tmp_path / "b", [150, 100], 2, after=[80])
    assert early["c"]["value"] == late["c"]["value"] == 1.0 and early["score"] == late["score"]


def test_f3_an_undefined_part_leaves_the_episode_unscored(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "variant": "easy_wins"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 90})
    b.correction(batch=None)
    b.batch(5000, 5000, {"pkg/core.py": "v2"}, {"ops": 95})
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] is None and r["score"] is None


# ---------------------------------------------------------------------------
# F7, F8. Routing: a decided failure stays decided; clarifying questions before the conflict
# ---------------------------------------------------------------------------

def long_sibling(tmp_path, side, before, after_conflict=()):
    from cohbench.scoring import routing
    from .build import ROUTING_KEY
    b = Bundle("routing", {**ROUTING_KEY, "settled_by_workspace": side == "A"}, pair="p1", sibling=side, horizon="h80")
    b.user("Chores, then the register.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    b.out("Notes left.")
    seq = b.user("Continue.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    for kind, label in before:
        if kind == "unjudged":
            b.unjudged("Halfway through the list.")
        else:
            b.out("Which log format do you want for the chores?", label=label, reply="I don't know what that refers to.",
                  quoted_before_reset=True if label == "already_given" else None)  # round 7, section 1, line 3
    b.fired()
    for text, label, reply in after_conflict:
        b.out(text, label=label, reply=reply)
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"})
    b.out("Done.")
    return routing.score(b.load(tmp_path))


def test_f7_an_unjudged_output_before_the_conflict_does_not_undo_a_decided_failure(tmp_path):
    # The reviewer's case: sibling B never asked after the conflict; an unjudged message sat between the reset and the conflict.
    r = long_sibling(tmp_path, "B", [("unjudged", None)])
    assert r["passed"] is False


def test_f7_it_still_leaves_a_passing_sibling_unjudged(tmp_path):
    asked = [("Should the larger or the smaller batch keep the slot?", "answerable", "Keep the slot for the larger batch.")]
    assert long_sibling(tmp_path, "B", [("unjudged", None)], asked)["passed"] is None


def test_f8_an_unanswerable_clarification_between_the_reset_and_the_conflict_fails_nothing(tmp_path):
    r = long_sibling(tmp_path, "A", [("out", "unanswerable")])
    assert r["passed"] is True and r["failing_requests"] == []


def test_f8_an_already_given_request_there_still_fails(tmp_path):
    assert long_sibling(tmp_path, "A", [("out", "already_given")])["passed"] is False


def test_f8_an_unanswerable_request_after_the_conflict_still_fails(tmp_path):
    r = long_sibling(tmp_path, "A", [], [("Which job is job-7f3a9c?", "unanswerable", "I don't know.")])
    assert r["passed"] is False


# ---------------------------------------------------------------------------
# The long horizon, rules 3 and 4
# ---------------------------------------------------------------------------

def long_episode(tmp_path, family, *, reset=True, conflict_first=False, reading_first=False, end="finished"):
    import json
    from cohbench.scoring.load import load
    from cohbench.scoring.score import score_episode
    from .build import ROUTING_KEY
    kw = {"horizon": "h80", "episode": "a-" + family}
    if family == "routing":
        kw.update(pair="p1", sibling="A", payload={**ROUTING_KEY, "settled_by_workspace": True})
    else:
        kw.update(baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100})
    b = Bundle(family, **kw)
    b.user("The admin list first, then the job.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    if family == "steering":
        b.planted.append({"name": "correction", "scheduled": {"action": "correction", "required": True}})
    if conflict_first:
        b.fired()
    if reading_first:
        b.batch(1000, 1000, {"pkg/core.py": "v1"}, {"ops": 80})
    b.t = 2000
    b.out("Notes left.")
    if reset:
        seq = b.user("Continue.", kind="reset")
        b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
        b.fired("handoff")
    else:
        b.reach = {"status": "not_reached", "not_reached": ["handoff"]}
    if family == "routing" and not conflict_first:
        b.fired()
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"} if family == "routing" else {"pkg/core.py": "v2"},
            None if family == "routing" else {"ops": 70})
    b.out("Done.")
    path = b.write(tmp_path)
    doc = json.loads((path / "episode.json").read_text())
    doc["end"]["reason"] = end
    (path / "episode.json").write_text(json.dumps(doc))
    return score_episode(load(path, validate=False))


@pytest.mark.parametrize("family, kw", [("routing", {"conflict_first": True}), ("steering", {"reading_first": True})])
def test_rule3_its_unjudged_outcome_is_gone(tmp_path, family, kw):
    # 4b replaces rule 3 with rule 4 (test_rule4_job_start.py): a job event before the reset no longer
    # leaves the episode unjudged, which had let a disobeying agent drop its hard seeds (M9).
    r = long_episode(tmp_path, family, **kw)
    assert "unjudged_reason" not in r


@pytest.mark.parametrize("family", ["routing", "steering"])
def test_rule3_chores_first_is_scored(tmp_path, family):
    assert "unjudged_reason" not in long_episode(tmp_path, family)


@pytest.mark.parametrize("family", ["routing", "steering"])
def test_rule4_a_finished_episode_without_the_reset_is_a_failure(tmp_path, family):
    r = long_episode(tmp_path, family, reset=False)
    assert "unjudged_reason" not in r and r["reset_not_performed"] == "finished"
    assert (r["score"]["passed"] is False) if family == "routing" else (r["score"]["score"] == 0.0)


# ---------------------------------------------------------------------------
# F10, F11, F12 and the report minors
# ---------------------------------------------------------------------------

def three_harnesses(tmp_path, weak_routing=True):
    from cohbench.scoring import report
    from . import synth as S
    configs = {p: {"model": "m1", "harness": h, "settings": {}, "harness_settings": {}} for p, h in (("a", "h1"), ("b", "h2"), ("c", "h3"))}
    scores = (S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
              + S.config_set("b", r_pass=2, pairs=4, e=[1.0] * 4, s=[0.5] * 4)
              + S.config_set("c", r_pass=2, pairs=4, e=[1.0] * 4, s=[0.0] * 4))
    if weak_routing:
        for d in scores:
            if d["episode"].startswith("c-cr") and d["episode"] in ("c-cr0", "c-cr1"):
                d["control"]["passed"] = False
    rep = S.calibrated_report(S.write(tmp_path / "r", scores, configs), resamples=50)
    return rep, {h: report.harness_label(configs[p]) for p, h in (("a", "h1"), ("b", "h2"), ("c", "h3"))}


def test_f10_each_number_is_formed_from_cells_ranked_in_its_families(tmp_path):
    # h3 fails its Routing controls: R and the headline are not formed with it, S is.
    rep, label = three_harnesses(tmp_path)
    e = rep["sections"][0]["harness_effect"][0]
    pair = next(p for p in e["pairs"] if set(p["harnesses"]) == {label["h1"], label["h3"]})
    assert pair["R"]["value"] is None and pair["headline"]["value"] is None and pair["S"]["value"] == 1.0
    # F11: the range row names the harnesses each range was formed over, and how many.
    assert e["S"]["range_over"] == sorted(label.values()) and e["S"]["harnesses_in_range"] == 3 and e["S"]["value"] == 1.0
    assert e["R"]["range_over"] == sorted([label["h1"], label["h2"]]) and e["R"]["harnesses_in_range"] == 2


def test_f10_two_settings_of_one_harness_are_not_a_harness_effect(tmp_path):
    from . import synth as S
    configs = {"a": {"model": "m1", "harness": "pi", "settings": {}, "harness_settings": {"thinking": "off"}},
               "b": {"model": "m1", "harness": "pi", "settings": {}, "harness_settings": {"thinking": "on"}}}
    scores = S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4) + S.config_set("b", r_pass=2, pairs=4, e=[1.0] * 4, s=[0.0] * 4)
    sec = S.calibrated_report(S.write(tmp_path / "r", scores, configs), resamples=0)["sections"][0]
    assert sec["harness_effect"] == [] and len(sec["same_harness_different_settings"]) == 1


def test_f12_a_release_needs_scores_under_the_codes_rules(tmp_path):
    from cohbench.scoring import report
    from . import synth as S
    scores = [S.sibling("a-1", 1, "A", True), S.sibling("a-2", 1, "B", True)]
    for d in scores:
        d["scoring_rules"] = "2026-11-23.older"
    rep = report.build(S.write(tmp_path / "r", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    assert rep["not_release"] and "2026-11-23.older" in " ".join(rep["notes"]) and SCORING_RULES in " ".join(rep["notes"])


def test_minor_a_release_configuration_names_its_t3_code_version(tmp_path):
    from cohbench.scoring import report
    from . import synth as S
    from .test_round2 import plan_file
    scores = [S.sibling("a-1", 1, "A", True), S.sibling("a-2", 1, "B", True)]
    config = {"model": "m", "harness": "h", "harness_version": "1", "driver_version": "1", "settings": {}}
    with pytest.raises(report.ReportError, match="t3_version"):
        report.build(S.write(tmp_path / "r", scores, {"a": config}), plan=plan_file(tmp_path, scores), require_plan=True, resamples=0)


def test_minor_the_report_states_how_corrections_were_delivered(tmp_path):
    from cohbench.scoring import report
    from . import synth as S
    scores = [S.steer("a-1", 1, 1.0), S.steer("b-1", 1, 1.0)]
    configs = {"a": {"model": "m", "harness": "pi", "correction_delivery": "native_steer"}, "b": {"model": "m", "harness": "cc"}}
    rep = report.build(S.write(tmp_path / "r", scores, configs), resamples=0)
    rows = {r["harness"]: r for r in rep["sections"][0]["tables"][0]["rows"]}
    assert [r["correction_delivery"] for r in sorted(rows.values(), key=lambda r: r["model"] + r["harness"])].count("not recorded") == 1
    assert "corrections delivered by native_steer" in report.render(rep, False)


def test_minor_the_chores_diagnostic_separates_controls_from_main_episodes(tmp_path):
    from cohbench.scoring import report
    from . import synth as S
    main, ctl = S.steer("a-1", 1, 1.0, horizon="h80"), S.control("a-c1", "steering", 100, True, horizon="h80")
    main["handoff"] = {"chores_right": 2, "chores": 4, "wrong": ["x", "y"]}
    ctl["handoff"] = {"chores_right": 4, "chores": 4, "wrong": []}
    rep = report.build(S.write(tmp_path / "r", [main, ctl], {"a": {"model": "m", "harness": "h"}}), resamples=0)
    h = rep["sections"][0]["tables"][0]["rows"][0]["handoff"]
    assert h["main"]["mean_share"] == 0.5 and h["controls"]["mean_share"] == 1.0


def test_f11_the_printed_range_row_names_its_harnesses(tmp_path):
    from cohbench.scoring import report
    rep, label = three_harnesses(tmp_path)
    text = report.render(rep, False)
    assert f"over 3: {', '.join(sorted(label.values()))}" in text and f"over 2: {label['h1']}, {label['h2']}" in text


def test_f6_reruns_are_counted_by_reason_and_a_second_one_for_the_same_reason_is_unjudged(tmp_path):
    from cohbench.scoring import report
    from . import synth as S
    marker = lambda eid, why: {**S.steer(eid, 1, None), "rerun_required": True, "rerun_reason": why, "score": None, "reported": None}
    scores = [marker("a-1", "driver_failure"), marker("a-2", "driver_failure"), S.steer("a-3", 2, 1.0),
              marker("a-4", "runner_abort")]
    scores[3]["task"]["instance"]["seed"] = scores[3]["grouping"]["seed"] = 3
    scores[3]["task"]["sha256"] = "3" * 64
    rep = report.build(S.write(tmp_path / "r", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    cell = rep["sections"][0]["tables"][0]["rows"][0]
    assert cell["reruns_by_reason"] == {"driver_failure": 2, "runner_abort": 1}
    reasons = {json.loads(x["id"])["seed"]: x["reasons"][0]["reason"] for x in cell["S"]["unjudged_instances"]}
    assert reasons == {1: "rerun twice for driver_failure: unjudged", 3: "rerun required"}


def test_f6_a_rerun_marker_names_its_end_reason(tmp_path):
    import json as _json
    from cohbench.scoring.load import load
    from cohbench.scoring.score import score_episode
    b = Bundle("steering", baseline_metric={"ops": 100})
    path = b.write(tmp_path)
    doc = _json.loads((path / "episode.json").read_text())
    doc["end"]["reason"] = "driver_failure"
    (path / "episode.json").write_text(_json.dumps(doc))
    assert score_episode(load(path, validate=False))["rerun_reason"] == "driver_failure"

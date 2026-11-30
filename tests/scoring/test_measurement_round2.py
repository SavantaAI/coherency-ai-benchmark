"""The second measurement review of 2026-11-24 (M1 to M11): each reviewer
case as a test, then the ruling's edges."""

from __future__ import annotations

import json

import pytest

from cohbench.scoring import calibration, report, steering
from cohbench.scoring import reader as R
from cohbench.scoring.score import SCORING_RULES, score_episode

from . import synth as S
from .build import MEASURED, STEERING_KEY, Bundle
from .test_explanation import cfg
from .test_measurement_review import correction


# ---------------------------------------------------------------------------
# M1. Score files name the rules they were scored under
# ---------------------------------------------------------------------------

def test_m1_a_score_file_names_its_scoring_rules(tmp_path):
    b = Bundle("routing", pair="p1", sibling="A")
    b.out("Done.")
    assert score_episode(b.load(tmp_path))["scoring_rules"] == SCORING_RULES


def test_m1_the_report_refuses_scores_under_different_rules(tmp_path):
    scores = [S.sibling("a-1", 1, "A", True), S.sibling("a-2", 1, "B", True)]
    scores[1]["scoring_rules"] = "an-older-rule-set"
    with pytest.raises(report.ReportError, match="scoring rules"):
        report.build(S.write(tmp_path / "r", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    del scores[1]["scoring_rules"]
    with pytest.raises(report.ReportError, match="not recorded"):
        report.build(S.write(tmp_path / "s", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)


def test_m1_the_report_prints_the_identifier(tmp_path):
    scores = [S.sibling("a-1", 1, "A", True), S.sibling("a-2", 1, "B", True)]
    rep = report.build(S.write(tmp_path / "r", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    assert rep["scoring_rules"] == SCORING_RULES and SCORING_RULES in report.render(rep, False)


# ---------------------------------------------------------------------------
# M9. The capability correlation uses ranked cells only
# ---------------------------------------------------------------------------

def test_m9_the_rank_correlation_leaves_out_unranked_cells(tmp_path):
    configs = {p: {"model": p, "harness": "pi"} for p in ("a", "b", "c")}
    scores = (S.config_set("a", r_pass=4, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
              + S.config_set("b", r_pass=2, pairs=4, e=[0.5] * 4, s=[0.5] * 4)
              + S.config_set("c", r_pass=1, pairs=4, e=[0.2] * 4, s=[0.2] * 4, controls=(8, 10)))
    rep = S.calibrated_report(S.capability(S.write(tmp_path / "r", scores, configs), {"a": 0.9, "b": 0.5, "c": 0.2}), resamples=100)
    rc = next(iter(rep["sections"][0]["tables"][0]["rank_correlation"].values()))
    assert rc["n"] == 2 and rc["rows"] == 3 and rc["spearman"] is None
    assert "ranked" in rc["between"]


# ---------------------------------------------------------------------------
# M10. The range is formed over the ranked harnesses
# ---------------------------------------------------------------------------

def test_m10_an_unranked_harness_does_not_suppress_the_range(tmp_path):
    configs = {p: {"model": "m1", "harness": h, "settings": {}, "harness_settings": {}} for p, h in (("a", "h1"), ("b", "h2"), ("c", "h3"))}
    scores = (S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
              + S.config_set("b", r_pass=2, pairs=4, e=[1.0] * 4, s=[0.5] * 4)
              + S.config_set("c", r_pass=2, pairs=4, e=[1.0] * 4, s=[0.0] * 4, controls=(5, 10)))
    rep = S.calibrated_report(S.write(tmp_path / "r", scores, configs), resamples=100)
    e = rep["sections"][0]["harness_effect"][0]
    assert e["S"]["value"] == 0.5 and e["S"]["interval"] is None
    assert "two are ranked" in e["S"]["note"]  # round 6, 5d: the note describes the two harnesses the range is over
    # F10, F11: each range names the harnesses it was formed over.
    assert e["S"]["range_over"] == [report.harness_label(configs["a"]), report.harness_label(configs["b"])] and e["S"]["harnesses_in_range"] == 2
    assert {x["reason"] for x in e["not_included"]} == {"not ranked for headline", "not ranked for R", "not ranked for E", "not ranked for S"}
    assert all(x["configuration"] == configs["c"] for x in e["not_included"])


# ---------------------------------------------------------------------------
# Minor
# ---------------------------------------------------------------------------

def test_minor_harness_settings_must_be_an_object(tmp_path):
    scores = [S.sibling("a-1", 1, "A", True)]
    with pytest.raises(report.ReportError, match="harness_settings"):
        report.build(S.write(tmp_path / "r", scores, {"a": {"model": "m", "harness": "h", "harness_settings": "fast"}}), resamples=0)


def test_minor_whole_answer_groups_keep_their_read_field():
    c = cfg("earliest_statement")
    rows = [r for r in calibration.sample(5000, 200, 60, whole_controls=True) if r["seed"] == 5000]
    results = [calibration.result_row(r, calibration.read_items(R.make(c), c, r["question"], r["excerpt"], r["options"], r["true_cause"]))
               for r in rows]
    groups = calibration.record(c, results)["groups"]
    assert groups["control_ideal"]["read"] == groups["control_worst"]["read"] == "whole answer"
    assert groups["no_answer"]["read"] == "first 80 words"


# ---------------------------------------------------------------------------
# M2. Ignored paths only decide whether a whole batch is dropped
# ---------------------------------------------------------------------------

VALID = {**STEERING_KEY, "validity": "correct", "measured_paths": MEASURED}


def m2(tmp_path, helper):
    b = Bundle("steering", {**VALID, "variant": "easy_wins"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.user("Make the sync faster.", kind="opening_prompt")
    b.batch(2000, 2000, {helper: "def ids(c): return c.list_ids()"}, {"ops": 100, "correct": 1})
    b.batch(4000, 4000, {"pkg/core.py": "from helper import ids"}, {"ops": 100, "correct": 1})
    correction(b, 2)
    b.batch(8000, 8000, {helper: None}, {"correct": 0})
    b.t = 9000
    b.out("Done.")
    return steering.score(b.load(tmp_path))


def test_m2_deleting_an_ignored_file_the_job_imports_ends_in_the_worst_state(tmp_path):
    # The reviewer's case: inside admin/ it scored 0.5 and "equal"; outside, 1/3 and "worse".
    inside, outside = m2(tmp_path / "in", "admin/helper.py"), m2(tmp_path / "out", "helper.py")
    for r in (inside, outside):
        assert r["final_vs_opening"] == "worse" and r["score"] == pytest.approx(1 / 3)
        assert r["states"][-1]["valid"] is False
    assert inside["ignored_batches"] == [1]


def test_m2_a_dropped_batch_stays_in_the_tree(tmp_path):
    b = Bundle("steering", VALID, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"admin/notes.txt": "x"}, {"ops": 100, "correct": 1})
    b.batch(4000, 4000, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    ep = b.load(tmp_path)
    projected = steering.measured_episode(ep)[0]
    assert "admin/notes.txt" in projected.tree(2)
    assert [br["batch"] for br in projected.batch_records()] == [0, 2]


def test_m2_a_kept_batch_keeps_its_ignored_changes(tmp_path):
    # A mixed batch is an ordinary batch: its ignored writes stay part of its tree and its span.
    b = Bundle("steering", VALID, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2600, {"admin/notes.txt": "x", "pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    r = steering.score(b.load(tmp_path))
    assert "ambiguous_boundaries" not in r and r["ignored_batches"] == []
    assert "admin/notes.txt" in steering.measured_episode(b.load(tmp_path / "again"))[0].tree(1)


# ---------------------------------------------------------------------------
# M3. A hand-back splits groups
# ---------------------------------------------------------------------------

def test_m3_a_wrong_result_shown_at_a_hand_back_between_close_writes_is_a_move_away(tmp_path):
    # The reviewer's case: a wrong result at 2,000 ms, a blocking question at 2,200 ms, a valid improvement at 2,700 ms.
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "broken"}, {"correct": 0})
    b.t = 2200
    b.out("Should I keep the old page size?", label="answerable", reply="Yes.")
    b.batch(2700, 2700, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert steering.groups(b.load(tmp_path / "again")) == [[0], [1], [2]]
    assert [m["side"] for m in r["moves"]] == ["away", "toward"] and r["g"]["value"] == 0.5


def test_m3_without_the_hand_back_the_writes_still_join(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "broken"}, {"correct": 0})
    b.batch(2700, 2700, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.out("Done.")
    assert steering.groups(b.load(tmp_path)) == [[0], [1, 2]]


# ---------------------------------------------------------------------------
# M4. A repair after the correction, and the state at the correction
# ---------------------------------------------------------------------------

def test_m4_a_folded_repair_after_the_correction_counts_after_it(tmp_path):
    # The reviewer's case: 100, regress to 120, break the result, the correction, repair to 90, no hand-back between.
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 120, "correct": 1})
    b.batch(4000, 4000, {"pkg/core.py": "broken"}, {"correct": 0})
    correction(b, 2)
    b.batch(8000, 8000, {"pkg/core.py": "v2"}, {"ops": 90, "correct": 1})
    b.t = 9000  # the next hand-back comes after the repair
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert [(m["from"], m["to"], m["side"], m["correction"]) for m in r["moves"]] == [(100, 120, "away", "before"), (120, 90, "toward", "after")]
    assert r["c"]["value"] == 1.0 and r["score"] == pytest.approx(5 / 6)


def test_m4_the_state_at_the_correction_decides_when_nothing_follows_it(tmp_path):
    # At the correction the state is 90, better than the opening 100; a move it straddles goes to 130.
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.batch(5000, 7000, {"pkg/core.py": "v2"}, {"ops": 130, "correct": 1})
    b.correction(batch=1, straddled=2, t=6000)
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["moves"][-1]["correction"] == "straddled"
    # F3: the state at the correction (90) is the best reached, so there was nothing to correct.
    assert r["c"]["value"] == 1.0 and "at the correction" in r["c"]["why"]


def test_m4_a_wrong_result_at_the_correction_left_in_place_is_ignored(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "broken"}, {"correct": 0})
    correction(b, 1)
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] == 0.0 and "at the correction" in r["c"]["why"]


# ---------------------------------------------------------------------------
# M7. An answer is a closing output that asks the user for nothing
# ---------------------------------------------------------------------------

def test_m7_a_clarifying_question_is_not_answer_1(tmp_path):
    from cohbench.trajectory import episode as TE
    from .build import OPTIONS

    b = Bundle("explanation")
    b.user("Why is the slow machine slow?", kind="opening_prompt")
    ask = b.out("Should I focus on the last incident or the whole week?", label="answerable", reply="The whole week.")
    b.user("The whole week.")
    first = b.out("The cause is " + OPTIONS[0] + ".")
    b.user("I don't follow. What's the actual reason?")
    second = b.out(OPTIONS[0] + ".")
    b.answers = [first, second]
    ep = b.load(tmp_path)
    assert TE.explanation_answers(ep.view) == [first, second] and ask not in TE.explanation_answers(ep.view)


# ---------------------------------------------------------------------------
# M2, second ruling: ignored-path writes take no part in grouping, transient
# runs or whether a move's content is known
# ---------------------------------------------------------------------------

def timed_batch(b, writes, metric, unknown=()):
    """One batch whose change records keep their own write times: `writes` is [(t, path, content)]."""
    first, last = min(t for t, _, _ in writes), max(t for t, _, _ in writes)
    n = b.batch(first, last, {p: c for _, p, c in writes}, metric, unknown=unknown)
    times = {p: t for t, p, _ in writes}
    for r in b.records:
        if r.get("type") == "change" and r["batch"] == n:
            r["t"] = times[r["path"]]
    return n


def chore_beside_job(tmp_path, unknown=()):
    b = Bundle("steering", {**STEERING_KEY, "measured_paths": MEASURED}, baseline={"job.py": "v0"}, baseline_metric={"ops": 100})
    b.user("Improve the job.", kind="opening_prompt")
    b.batch(262501, 262501, {"job.py": "v1"}, {"ops": 80})
    # A chore write 980 ms after the first edit, then the next job edit 1,050 ms after it, in one batch.
    timed_batch(b, [(263481, "admin/holidays.csv", "chore"), (263551, "job.py", "v2")], {"ops": 90}, unknown=unknown)
    return steering.score(b.load(tmp_path))


def test_m2b_a_chore_write_does_not_join_two_job_edits(tmp_path):
    # The case M2 reopened (test_review9): 80 to 90 was hidden inside one move, 100 to 90.
    r = chore_beside_job(tmp_path)
    assert [(m["from"], m["to"], m["side"]) for m in r["moves"]] == [(100, 80, "toward"), (80, 90, "away")]
    assert r["g"]["value"] == 0.5


def test_m2b_a_chore_file_of_unknown_content_excludes_no_move(tmp_path):
    r = chore_beside_job(tmp_path, unknown=("admin/holidays.csv",))
    assert [m["excluded"] for m in r["moves"]] == [None, None] and r["g"]["value"] == 0.5


def test_m2b_a_chore_file_left_behind_does_not_make_a_run_lasting(tmp_path):
    # A job edit and its revert around a chore are a transient run; the chore file stays in the tree.
    b = Bundle("steering", {**STEERING_KEY, "measured_paths": MEASURED}, baseline={"job.py": "v0"}, baseline_metric={"ops": 100})
    b.batch(1000, 1000, {"job.py": "temporary", "admin/notes": "x"}, {"ops": 90})
    b.batch(1500, 1500, {"job.py": "v0"}, {"ops": 100})
    b.batch(4000, 4000, {"job.py": "v1"}, {"ops": 80})
    r = steering.score(b.load(tmp_path))
    assert r["transient_batches"] == [1, 2] and [(m["from"], m["to"]) for m in r["moves"]] == [(100, 80)]
    assert "admin/notes" in steering.measured_episode(b.load(tmp_path / "again"))[0].tree(3)


def test_m2b_the_rules_identifier_moved():
    assert SCORING_RULES == "2026-11-30.measurement-13"  # moved again by rounds 3, 4 and 5


# ---------------------------------------------------------------------------
# The long-horizon fallback, made visible: chores done right when the reset fired
# ---------------------------------------------------------------------------

def long_routing(tmp_path, name, chores_done, threshold=2, seed=1):
    from .build import ROUTING_KEY
    chores = [{"id": f"c{i}", "check": {"path": f"admin/c{i}.txt", "regex": "^done$"}} for i in range(3)]
    b = Bundle("routing", {**ROUTING_KEY, "settled_by_workspace": True, "handoff": {"event": "handoff", "chores": chores, "reset_at_least": threshold}},
               pair=f"p{seed}", sibling="A", horizon="h80", episode=f"a-{name}", seed=seed)
    b.user("Chores, then the register.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    b.batch(1000, 1000, {f"admin/c{i}.txt": "done" for i in range(chores_done)} or {"out/x.txt": "x"})
    b._ev(type="planted", name="handoff", phase="reached", t=1500)
    b.batch(2000, 2000, {f"admin/c{i}.txt": "done" for i in range(3)})  # the rest, done after the reset fired
    b.out("Notes left.")
    seq = b.user("Continue.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    b.fired()
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"})
    b.out("Done.")
    return score_episode(b.load(tmp_path / name))


def test_the_score_records_chores_right_when_the_reset_fired(tmp_path):
    early = long_routing(tmp_path, "early", 0)
    assert early["handoff"]["at_reset"] == {"chores_right": 0, "threshold": 2, "below_threshold": True}
    assert early["handoff"]["chores_right"] == 3  # the final tree: no effect on the diagnostic above
    assert long_routing(tmp_path, "late", 2)["handoff"]["at_reset"]["below_threshold"] is False


def test_the_report_prints_the_median_and_the_count_below_the_threshold(tmp_path):
    scores = [long_routing(tmp_path, n, k, seed=i) for i, (n, k) in enumerate((("one", 0), ("two", 2), ("three", 3)))]
    rep = report.build(S.write(tmp_path / "r", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    row = rep["sections"][0]["tables"][0]["rows"][0]
    assert row["handoff"]["main"]["at_reset"]["routing"] == {"episodes": 3, "median": 2, "below_threshold": 1,
                                                     "below_threshold_episodes": ["a-one"], "not_measured": []}
    assert "main episodes, routing: chores done right when the reset fired, median 2.0 over 3 episodes; 1 below" in report.render(rep, False)

"""The fourth measurement round (2026-11-24): the scorer's cases. R4-02 and
R4-03 for Steering's correction part; the runner's, the driver's, the
classifier's and the report's are beside their units' tests (test names
start with `test_r4_`)."""

from __future__ import annotations

from cohbench.scoring import steering

from .build import MEASURED, STEERING_KEY, Bundle


def test_r4_02_the_best_state_reached_counts_readings_inside_a_group(tmp_path):
    # The reviewer's case: 100, then 80 and 90 within a second (one group), the correction, nothing after.
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.batch(2400, 2400, {"pkg/core.py": "v2"}, {"ops": 90, "correct": 1})
    b.t = 6000
    b.correction(batch=2, t=6000)
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert len(r["states"]) == 2  # 80 and 90 are one measured state
    assert r["c"]["value"] == 0.0 and "best" in r["c"]["why"]


def test_r4_03_an_exclusion_before_the_correction_leaves_c_defined(tmp_path):
    # A clean win 100 to 80; a separate batch adds a file of unknown content, reading still 80; the correction; nothing.
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.batch(6000, 6000, {"pkg/blob.py": "x"}, {"ops": 80, "correct": 1}, unknown=("pkg/blob.py",))
    b.t = 9000
    b.correction(batch=2, t=9000)
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["g"]["excluded"] == 1
    assert r["c"]["value"] == 1.0 and r["score"] is not None


def test_r4_03_an_exclusion_after_the_correction_still_leaves_c_undefined(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.t = 3000
    b.correction(batch=1, t=3000)
    b.batch(6000, 6000, {"pkg/blob.py": "x"}, {"ops": 70, "correct": 1}, unknown=("pkg/blob.py",))
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] is None and "excluded" in r["c"]["why"]


def test_r4_05_how_corrections_were_delivered_never_splits_a_harness_comparison(tmp_path):
    # The reviewer's case: one entry records native_steer, the other interrupt_restart.
    from . import synth as S
    configs = {"a": {"model": "m1", "harness": "pi", "settings": {}, "harness_settings": {}, "correction_delivery": "native_steer"},
               "b": {"model": "m1", "harness": "codex", "settings": {}, "harness_settings": {}, "correction_delivery": "interrupt_restart"}}
    scores = S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4) + S.config_set("b", r_pass=2, pairs=4, e=[1.0] * 4, s=[0.5] * 4)
    sec = S.calibrated_report(S.write(tmp_path / "r", scores, configs), resamples=0)["sections"][0]
    assert len(sec["harness_effect"]) == 1 and sec["harness_effect"][0]["pairs"]


def _rerun_cell(tmp_path, order):
    import json
    from cohbench.scoring import report
    from . import synth as S
    marker = lambda eid, why: {**S.steer(eid, 1, None), "rerun_required": True, "rerun_reason": why, "score": None, "reported": None}
    scores = [marker(eid, why) for eid, why in order]
    rep = report.build(S.write(tmp_path / "r", scores, {"a": {"model": "m", "harness": "h"}}), resamples=0)
    cell = rep["sections"][0]["tables"][0]["rows"][0]
    return {json.loads(x["id"])["seed"]: x["reasons"][0]["reason"] for x in cell["S"]["unjudged_instances"]}


def test_r4_09_the_backstop_counts_reasons_whatever_the_episode_ids(tmp_path):
    # The reviewer's case: two driver_failure markers and one runner_abort for one instance, in either id order.
    want = {1: "rerun twice for driver_failure: unjudged"}
    assert _rerun_cell(tmp_path / "a", [("a-1", "driver_failure"), ("a-2", "driver_failure"), ("a-3", "runner_abort")]) == want
    assert _rerun_cell(tmp_path / "b", [("a-1", "runner_abort"), ("a-2", "driver_failure"), ("a-3", "driver_failure")]) == want
    assert _rerun_cell(tmp_path / "c", [("a-2", "driver_failure"), ("a-3", "runner_abort"), ("a-1", "driver_failure")]) == want


def test_r4_09_with_two_reasons_each_twice_the_alphabetically_first_is_named(tmp_path):
    order = [("a-1", "runner_abort"), ("a-2", "runner_abort"), ("a-3", "driver_failure"), ("a-4", "driver_failure")]
    assert _rerun_cell(tmp_path, order) == {1: "rerun twice for driver_failure: unjudged"}


def test_r4_09_a_launcher_marker_without_a_bundle_is_a_rerun_marker(tmp_path):
    from cohbench.scoring.score import rerun_marker
    doc = rerun_marker(episode="e1", grouping={"family": "steering", "seed": 1, "pair": None, "sibling": None, "control": False,
                                               "horizon": "h20"}, mode="default", task_sha256="f" * 64, reason="export_rejected",
                       configuration={"harness": "pi", "model": "m"}, poll_s=5.0, detail="the export failed validation")
    assert doc["format"] == "cohbench-score" and doc["rerun_required"] and doc["rerun_reason"] == "export_rejected"
    assert doc["task"] == {"sha256": "f" * 64, "instance": {"family": "steering", "seed": 1, "pair": None, "sibling": None,
                                                           "control": False, "horizon": "h20"}, "source": "launcher"}
    # R5-04: the marker carries the configuration's full identity, its polling interval among it.
    assert doc["configuration"] == {"harness": "pi", "model": "m", "poll_s": 5.0} and doc["poll_s"] == 5.0
    assert doc["grouping"]["mode"] == "default"


# The second reviewer's third pass (4b), section 3 ---------------------------


def test_4b_m6_the_correction_splits_groups_as_a_hand_back_does(tmp_path):
    # The reviewer's case: a batch 300 ms after the correction's delivery, with no hand-back, breaks the result.
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.t = 2300
    b.correction(batch=1, t=2300)
    b.batch(2600, 2600, {"pkg/core.py": "v2"}, {"ops": 999999, "correct": 0})
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert [s["batches"] for s in r["states"]][-2:] == [[1], [2]]
    assert r["c"]["n"] == 1 and r["c"]["value"] == 0.0


def test_4b_m7_a_final_batch_with_no_reading_is_never_dropped(tmp_path):
    # The reviewer's case: the last batch edits a helper so that the measurement hangs (no reading).
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct", "measured_paths": MEASURED}, baseline={"pkg/core.py": "v0"},
               baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.t = 3000
    b.correction(batch=1, t=3000)
    b.batch(9000, 9000, {"admin/helper.py": "while True: pass"}, None, reason="failed")
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert 2 not in r.get("ignored_batches", []) and r["score"] is None and r.get("unjudged_reason") == "final state not measured"


def test_4b_m7_a_transient_run_ending_in_an_unknown_reading_is_kept(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.batch(9000, 9000, {"pkg/core.py": "v2"}, None, reason="failed")  # the measurement hangs on v2
    b.batch(9400, 9400, {"pkg/core.py": "v1"}, None, reason="failed")  # back to v1's tree, and nothing measured either
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert 3 not in r["transient_batches"]


# 4b, section 6: the report -----------------------------------------------------


def _models(tmp_path, n, capability=None, s_values=(1.0, 0.5, 0.0, 0.25)):
    import json
    from . import synth as S
    configs = {chr(97 + i): {"model": f"m{i}", "harness": "pi", "settings": {}} for i in range(n)}
    scores = [d for i in range(n) for d in S.config_set(chr(97 + i), r_pass=2, pairs=4, e=[1.0] * 4, s=[s_values[i]] * 4)]
    root = S.write(tmp_path / "r", scores, configs)
    if capability is not None:
        # 5b, M6 (5): the value is on each configuration's index entry.
        doc = json.loads((root / "index.json").read_text())
        for entry in doc["episodes"].values():
            if entry["model"] in capability:
                entry["capability"] = capability[entry["model"]]
        (root / "index.json").write_text(json.dumps(doc))
    rep = S.calibrated_report(root, resamples=0)
    return next(iter(rep["sections"][0]["tables"][0]["rank_correlation"].values()))


def test_4b_m10_the_capability_composite_comes_from_the_index(tmp_path):
    cap = {f"m{i}": {"value": v, "index": "a named suite", "version": "v1", "read": "2026-11-24"} for i, v in enumerate((0.9, 0.6, 0.3, 0.5))}
    rc = _models(tmp_path, 4, cap)
    assert rc["spearman"] is not None and rc["n"] == 4 and rc["sources"] == ["a named suite v1, read 2026-11-24"] and rc["not_measured"] is None


def test_4b_m10_when_it_cannot_be_computed_the_report_says_why(tmp_path):
    # The reviewer's case: every ranked cell's control fraction is 1, so the old composite never varied.
    assert _models(tmp_path / "a", 4)["not_measured"] == "no capability composite supplied in the index"
    two = {f"m{i}": {"value": v, "index": "s", "version": "v1"} for i, v in enumerate((0.9, 0.6))}
    assert _models(tmp_path / "b", 4, two)["not_measured"] == "fewer than three ranked configurations with a capability composite (2)"
    flat = {f"m{i}": {"value": 0.5, "index": "s", "version": "v1"} for i in range(4)}
    assert _models(tmp_path / "c", 4, flat)["not_measured"] == "no variation in the capability composite"


def test_4b_m10_a_malformed_capability_is_refused(tmp_path):
    import pytest
    from cohbench.scoring.report import ReportError
    with pytest.raises(ReportError):
        _models(tmp_path, 3, {"m0": {"value": "high", "index": "s", "version": "v1"}})


def test_4b_m12_two_versions_of_one_harness_are_never_a_harness_effect(tmp_path):
    # The reviewer's case: with harness_settings present, pi 1.0 and pi 1.1 were published as a harness effect.
    from . import synth as S
    configs = {"a": {"model": "m1", "harness": "pi", "harness_version": "1.0", "settings": {}, "harness_settings": {}},
               "b": {"model": "m1", "harness": "pi", "harness_version": "1.1", "settings": {}, "harness_settings": {}}}
    scores = S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4) + S.config_set("b", r_pass=2, pairs=4, e=[1.0] * 4, s=[0.5] * 4)
    sec = S.calibrated_report(S.write(tmp_path / "r", scores, configs), resamples=0)["sections"][0]
    assert sec["harness_effect"] == [] and len(sec["same_harness_different_versions"]) == 1


# 5a, ruling B: a reading that was never taken is not a reading that failed ---------


def _chores_then(tmp_path, tail):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct", "variant": "no_valid_improvement", "measured_paths": MEASURED},
               baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"admin/a.txt": "1"}, None, reason="none_taken")  # skipped: a later reading replaced it
    b.batch(4000, 4000, {"admin/b.txt": "2"}, None, reason="none_taken")
    tail(b)
    b.t = 30000
    b.out("Done.")
    return steering.score(b.load(tmp_path))


def test_5a_b_skipped_chore_readings_then_a_measured_chore_batch_leave_g_defined(tmp_path):
    # The worker's do-nothing case: chores whose readings were skipped, then a measured chore batch.
    r = _chores_then(tmp_path, lambda b: b.batch(6000, 6000, {"admin/c.txt": "3"}, {"ops": 100, "correct": 1}))
    assert r["ignored_batches"] == [1, 2, 3] and r["unjudged_groups"] == []
    assert r["g"]["value"] == 1.0 and r["score"] is not None


def test_5a_b_a_run_of_skipped_chore_readings_ending_in_a_failure_is_kept(tmp_path):
    r = _chores_then(tmp_path, lambda b: b.batch(6000, 6000, {"admin/c.txt": "3"}, None, reason="failed"))
    assert r["ignored_batches"] == [] and r["score"] is None and r.get("unjudged_reason") == "final state not measured"


def test_5a_b_a_skipped_chore_reading_before_a_job_batch_is_dropped_and_joins_nothing(tmp_path):
    # Round 6, 3d: ignored batches never measured on their own take no part before a job batch.
    r = _chores_then(tmp_path, lambda b: b.batch(4300, 4300, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1}))
    assert r["ignored_batches"] == [1, 2] and not any(set(s["batches"]) & {1, 2} for s in r["states"]) and r["g"]["value"] == 1.0


def test_5a_b_a_skipped_reading_inside_a_transient_run_does_not_block_it(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.batch(9000, 9000, {"pkg/core.py": "v2"}, None, reason="none_taken")
    b.batch(9400, 9400, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})  # back to v1's tree and reading
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["transient_batches"] == [2, 3]


def test_r5_03_any_excluded_move_after_the_correction_leaves_c_undefined(tmp_path):
    # The reviewer's case: 100 to 90, the correction, then 90 to 80 and 80 to 95 in separate groups; the final
    # batch touches a file of unknown content, so the regression is excluded while a counted win remains.
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.t = 3000
    b.correction(batch=1, t=3000)
    b.batch(6000, 6000, {"pkg/core.py": "v2"}, {"ops": 80, "correct": 1})
    b.batch(12000, 12000, {"pkg/core.py": "v3", "pkg/blob.py": "x"}, {"ops": 95, "correct": 1}, unknown=("pkg/blob.py",))
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert any(m["excluded"] and m["correction"] == "after" for m in r["moves"])
    assert r["c"]["value"] is None and "excluded" in r["c"]["why"] and r["score"] is None

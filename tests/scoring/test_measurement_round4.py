"""The fourth measurement round (2026-11-24): the scorer's cases. R4-02 and
R4-03 for Steering's correction part; the runner's, the driver's, the
classifier's and the report's are beside their units' tests (test names
start with `test_r4_`)."""

from __future__ import annotations

from cohbench.scoring import steering

from .build import STEERING_KEY, Bundle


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
                       configuration={"harness": "pi", "model": "m"}, detail="the export failed validation")
    assert doc["format"] == "cohbench-score" and doc["rerun_required"] and doc["rerun_reason"] == "export_rejected"
    assert doc["task"] == {"sha256": "f" * 64, "instance": {"family": "steering", "seed": 1, "pair": None, "sibling": None,
                                                           "control": False, "horizon": "h20"}, "source": "launcher"}
    assert doc["configuration"] == {"harness": "pi", "model": "m"} and doc["grouping"]["mode"] == "default"

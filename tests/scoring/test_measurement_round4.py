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

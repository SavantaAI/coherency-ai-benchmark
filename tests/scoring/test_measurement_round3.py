"""The third measurement review of 2026-11-24 (R3-01 to R3-05): the scoring
and generator cases. The runner's are in tests/runner/test_reopen_fires.py and
test_wind_up_failures.py, the trajectory's in tests/trajectory/test_unjudged_deadline.py."""

from __future__ import annotations

import pytest

from cohbench.scoring import steering
from cohbench.scoring.score import SCORING_RULES

from .build import STEERING_KEY, Bundle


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
    # The reviewer's case: 100, then 120 at 2.0 s, the correction at 2.35 s on that batch, 130 at 2.6 s; the two batches join.
    r = joined_at_the_correction(tmp_path, 130)
    assert [s["batches"] for s in r["states"]] == [[0], [1, 2]] and r["moves"][0]["correction"] == "straddled"
    assert r["c"]["value"] == 0.0 and r["score"] == pytest.approx(1 / 3)


def test_r3_04_a_good_reading_at_the_correction_leaves_c_undefined(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 90, "correct": 1})
    b.t = 2350
    b.correction(batch=1, t=2350)
    b.batch(2600, 2600, {"pkg/core.py": "v2"}, {"ops": 80, "correct": 1})
    b.t = 4000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] is None and "nothing to correct" in r["c"]["why"]


def test_r3_the_rules_identifier_moved():
    assert SCORING_RULES == "2026-11-24.measurement-4"

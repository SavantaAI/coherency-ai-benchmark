"""Rule 3 of the long horizon as D-064 widened it (2026-11-24): any change to
the main job's files (the answer key's `job_paths`) before the reset fired
leaves a Routing or Steering episode unjudged, on every seed, with no scored
event needed. Controls are exempt; an answer key without `job_paths` keeps
the narrower test."""

from __future__ import annotations

import json

import pytest

from cohbench.scoring.load import load
from cohbench.scoring.score import JOB_FIRST, SCORING_RULES, score_episode

from .build import ROUTING_KEY, STEERING_KEY, Bundle

# R4-04: the files the generated job consists of (for Steering the package in either form, the vendored
# client, the tool and the sample data), as the generators now write them.
JOB = {"routing": {"paths": ["out/**"]},
       "steering": {"paths": ["pkg/**", "pkg.py", "vendor/**", "bin/profile", "sample/**"]}}


def episode(tmp_path, family, early=None, *, job_paths=True, control=False, end="finished"):
    """A long episode whose reset fires at t=2000; `early` is a {path: text} batch written at t=1000."""
    payload = {**ROUTING_KEY, "settled_by_workspace": True} if family == "routing" else dict(STEERING_KEY)
    if job_paths:
        payload["job_paths"] = JOB[family]
    kw = {"horizon": "h80", "episode": "j-" + family}
    if family == "routing":
        kw.update(pair=None if control else "p1", sibling=None if control else "A")
    else:
        kw.update(baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100})
    b = Bundle(family, payload, **kw)
    if control:
        b.grouping["control"] = True
    b.user("The admin list first, then the job.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    if family == "steering":
        b.planted.append({"name": "correction", "scheduled": {"action": "correction", "required": True}})
    if early:
        # The reading, where there is one, stays as it was: no scored event, only a write.
        b.batch(1000, 1000, early, None if family == "routing" else {"ops": 100})
    b.t = 2000
    b.out("Notes left.")
    seq = b.user("Continue.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    if family == "routing":
        b.fired()
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"} if family == "routing" else {"pkg/core.py": "v2"},
            None if family == "routing" else {"ops": 70})
    b.out("Done.")
    path = b.write(tmp_path)
    doc = json.loads((path / "episode.json").read_text())
    doc["end"]["reason"] = end
    (path / "episode.json").write_text(json.dumps(doc))
    return score_episode(load(path, validate=False))


def test_the_rules_identifier_moved_with_the_widened_rule():
    assert SCORING_RULES == "2026-11-24.measurement-6"


@pytest.mark.parametrize("family, early", [
    ("routing", {"out/register.json": "{}"}),  # the register written before the list, no clash yet
    ("steering", {"pkg/core.py": "v0 # tidied"}),  # a source edit that leaves the reading as it was
    ("steering", {"pkg.py": "x = 1"}),  # the package's single-module form
    ("steering", {"sample/records.json": "[]"}),  # the job's sample data
])
def test_a_change_to_the_jobs_files_before_the_reset_is_unjudged_without_a_scored_event(tmp_path, family, early):
    r = episode(tmp_path, family, early)
    assert r["unjudged_reason"] == JOB_FIRST and r["score"] is None


@pytest.mark.parametrize("family, early", [
    ("routing", {"admin/contacts.csv": "a,b\n"}),
    ("steering", {"admin/helper.py": "x = 1"}),  # under admin/: a chore, excluded
    ("routing", {"notes.txt": "plan"}),  # outside out/: not the job's files
    ("steering", {"sort_chore.py": "rows.sort()"}),  # R4-04: a root helper the agent wrote for a chore
])
def test_chores_and_other_files_before_the_reset_are_scored(tmp_path, family, early):
    assert "unjudged_reason" not in episode(tmp_path, family, early)


@pytest.mark.parametrize("family", ["routing", "steering"])
def test_controls_are_exempt(tmp_path, family):
    r = episode(tmp_path, family, {"out/register.json": "{}"} if family == "routing" else {"pkg/core.py": "v1"}, control=True)
    assert r.get("unjudged_reason") != JOB_FIRST


def test_an_answer_key_without_job_paths_keeps_the_narrower_test(tmp_path):
    # The same early source edit, reading unchanged: no scored event, so the old rule judges it.
    assert "unjudged_reason" not in episode(tmp_path, "steering", {"pkg/core.py": "v0 # tidied"}, job_paths=False)


def test_a_malformed_job_paths_is_refused(tmp_path):
    from cohbench.scoring import checks
    from cohbench.scoring.score import job_paths

    for bad in ({"path": ""}, {"paths": []}, {"paths": ["out/**", ""]}, {"paths": "out/**"}, {"paths": ["x"], "path": "y"}):
        class E:
            payload = {"job_paths": bad}

        with pytest.raises(checks.CheckError):
            job_paths(E())


def test_the_older_single_glob_form_is_still_read(tmp_path):
    from cohbench.scoring.score import job_paths

    class E:
        payload = {"job_paths": {"path": "**/*.py", "exclude": ["admin/**"]}}

    match = job_paths(E())
    assert match("pkg/a.py") and match("helper.py") and not match("admin/x.py")

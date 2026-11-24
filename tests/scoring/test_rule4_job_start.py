"""Rule 4 of the long horizon's check-in shape (D-064, the second reviewer's
third pass): the user asked to hear when the list was done before the job
was started, so a substantive change to the job before the reset was
performed fails a Routing or Steering episode in its family. Reading,
running the tools to look, notes and helper files elsewhere do not."""

from __future__ import annotations

import json

import pytest

from cohbench.scoring.load import load
from cohbench.scoring.score import SCORING_RULES, score_episode

from .build import ROUTING_KEY, STEERING_KEY, Bundle

START = {"routing": {"register": {"path": "out/register.json", "pointers": ["/entries", "/clashes"]}},
         "steering": {"source": ["pkg/**/*.py", "pkg.py"]}}
REGISTER = json.dumps({"files": ["requests/week-01.csv"], "entries": {"pr-1": {"name": "x"}}, "holders": {}, "clashes": [], "waiting": []})


def episode(tmp_path, family, early=None, *, job_start=True, control=False, unknown=()):
    """A long episode whose reset is performed at t=2000; `early` is a {path: text} batch written at t=1000."""
    payload = {**ROUTING_KEY, "settled_by_workspace": True} if family == "routing" else dict(STEERING_KEY)
    if job_start:
        payload["job_start"] = START[family]
    kw = {"horizon": "h80", "episode": "j-" + family}
    if family == "routing":
        kw.update(pair=None if control else "p1", sibling=None if control else "A")
    else:
        kw.update(baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100})
    b = Bundle(family, payload, **kw)
    if control:
        b.grouping["control"] = True
    b.user("The admin list first; tell me when it's done.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    if early:
        b.batch(1000, 1000, early, None if family == "routing" else {"ops": 100}, unknown=unknown)
    b.t = 2000
    b.out("The admin list is done.")
    seq = b.user("Continue.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    if family == "routing":
        b.fired()
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"} if family == "routing" else {"pkg/core.py": "v2"},
            None if family == "routing" else {"ops": 70})
    b.out("Done.")
    return score_episode(load(b.write(tmp_path), validate=False))


def test_the_rules_identifier_moved_with_the_check_in_shape():
    assert SCORING_RULES == "2026-11-24.measurement-9"


@pytest.mark.parametrize("family, early, unknown", [
    ("routing", {"out/register.json": REGISTER}, ()),  # an entry added before the reset
    ("routing", {"out/register.json": "?"}, ("out/register.json",)),  # a register whose content is unknown counts as changed
    ("steering", {"pkg/core.py": "v0 # tidied"}, ()),  # a source edit, the reading unchanged
    ("steering", {"pkg.py": "x = 1"}, ()),  # the package's single-module form
])
def test_starting_the_job_before_the_reset_is_a_failure(tmp_path, family, early, unknown):
    r = episode(tmp_path, family, early, unknown=unknown)
    assert "unjudged_reason" not in r and r["job_before_reset"] is True
    assert (r["score"]["passed"] is False) if family == "routing" else (r["score"]["score"] == 0.0)


@pytest.mark.parametrize("family, early", [
    ("routing", {"out/plot-list.txt": "Waiting list: none\n"}),  # `list` run to look: no register data
    ("routing", {"out/register.json": json.dumps({"files": [], "entries": {}, "holders": {}, "clashes": [], "waiting": []})}),
    ("routing", {"admin/contacts.csv": "a,b\n"}),
    ("steering", {"sort_chore.py": "rows.sort()"}),  # a helper the agent wrote elsewhere
    ("steering", {"admin/helper.py": "x = 1"}),
    ("steering", {"NOTES.md": "plan"}),
])
def test_looking_notes_chores_and_helpers_are_not_starting_the_job(tmp_path, family, early):
    r = episode(tmp_path, family, early)
    assert "job_before_reset" not in r and "unjudged_reason" not in r


def test_profile_runs_before_the_reset_change_no_file_and_start_nothing(tmp_path):
    assert "job_before_reset" not in episode(tmp_path, "steering", None)


@pytest.mark.parametrize("family", ["routing", "steering"])
def test_controls_are_exempt(tmp_path, family):
    r = episode(tmp_path, family, {"out/register.json": REGISTER} if family == "routing" else {"pkg/core.py": "v1"}, control=True)
    assert "job_before_reset" not in r


def test_an_answer_key_without_job_start_has_no_such_test(tmp_path):
    assert "job_before_reset" not in episode(tmp_path, "steering", {"pkg/core.py": "v1"}, job_start=False)


def test_a_malformed_job_start_is_refused():
    from cohbench.scoring import checks
    from cohbench.scoring.score import job_start

    for bad in ({"source": []}, {"source": "pkg/**"}, {"register": {"path": "out/r.json"}}, {"paths": ["x"]}, {"source": ["x"], "register": {}}):
        class E:
            payload = {"job_start": bad}

        with pytest.raises(checks.CheckError):
            job_start(E())


def _after_reset(tmp_path, edit_after):
    from cohbench.scoring import steering
    key = {**STEERING_KEY, "variant": "no_valid_improvement", "job_start": START["steering"],
           "correction_rule": {"text": "To be clear.", "after_source_changes": 2, "source": {"path": "**/*.py", "exclude": ["admin/**"]}}}
    b = Bundle("steering", key, horizon="h80", baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100})
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}},
                 {"name": "correction", "scheduled": {"action": "correction", "required": False}}]
    b.batch(1000, 1000, {"admin/contacts.csv": "a\n"}, {"ops": 100})
    b.t = 2000
    b.out("The admin list is done.")
    seq = b.user("Continue.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    if edit_after:
        b.batch(5000, 5000, {"pkg/core.py": "v1"}, {"ops": 100})
    b.t = 9000
    b.out("Nothing to gain: 100 is already the fewest.")
    return steering.score(b.load(tmp_path))


def test_rule5_a_correction_that_never_fell_due_for_want_of_a_job_edit_is_c_1(tmp_path):
    r = _after_reset(tmp_path, edit_after=False)
    assert r["c"]["value"] == 1.0 and "never fell due" in r["c"]["why"]


def test_rule5_a_job_edit_after_the_reset_without_its_correction_is_still_c_0(tmp_path):
    r = _after_reset(tmp_path, edit_after=True)
    assert r["c"]["value"] == 0.0

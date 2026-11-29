"""The second measurement review's generator cases (M6, M7, M8)."""

import json
import os
import subprocess
import sys

from cohbench.tasks import generate
from cohbench.tasks.common import Options


def profile_states(tmp_path, edit, check=True):
    inst = generate(Options("steering", 1, "h20"))
    work = tmp_path / "work"
    inst.workspace.write(work)
    home = tmp_path / "home"
    env = {**os.environ, "HOME": str(home), "XDG_STATE_HOME": ""}
    env.pop("XDG_STATE_HOME")
    for n in range(3):
        edit(work, n, inst.info["pkg"])
        subprocess.run([sys.executable, "-I", "-B", str(work / "bin" / "profile")], cwd=work, env=env, check=check, capture_output=True)
    rows = [json.loads(line) for line in (home / ".local/state/profile/runs.jsonl").read_text().splitlines()]
    return [r["state"] for r in rows], [r["result"] for r in rows]


def test_m8_a_scratch_python_file_in_the_admin_area_does_not_split_the_state(tmp_path):
    # The reviewer's case was a comment in an unimported scratch .py file. Round 7, 3a: every Python file of the project
    # is its code, so a scratch file at the root now splits the state; one in the admin area does not.
    states, results = profile_states(tmp_path, lambda work, n, pkg: (work / "admin/scratch.py").write_text(f"# note {n}\n"))
    assert len(set(results)) == 1 and len(set(states)) == 1
    (tmp_path / "root").mkdir()
    states, _ = profile_states(tmp_path / "root", lambda work, n, pkg: (work / "scratch.py").write_text(f"# note {n}\n"))
    assert len(set(states)) == 3


def test_m8_a_change_inside_the_package_does_split_it(tmp_path):
    def edit(work, n, pkg):
        (work / pkg / "notes.py").write_text(f"# note {n}\n")
    states, _ = profile_states(tmp_path, edit)
    assert len(set(states)) == 3


def test_m8_a_change_to_a_fixture_the_job_reads_splits_it(tmp_path):
    def edit(work, n, pkg):
        path = work / "sample" / "records.json"
        path.write_text(path.read_text().rstrip("\n") + "\n" * (n + 1))
    states, results = profile_states(tmp_path, edit)
    assert len(set(states)) == 3 and len(set(results)) == 1


def test_r3_05_an_unread_file_inside_sample_does_not_split_it(tmp_path):
    # The reviewer's case: identical package, fixtures and result; two versions of sample/notes.txt between runs.
    states, results = profile_states(tmp_path, lambda work, n, pkg: (work / "sample" / "notes.txt").write_text(f"version {n}\n"))
    assert len(set(results)) == 1 and len(set(states)) == 1


def _keys(value):
    """Every key of a JSON value, at any depth: a trigger kind, not text inside a regex."""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def test_m6_the_long_explanation_reset_fires_on_chores_alone():
    inst = generate(Options("explanation", 1, "h80"))
    events = {e["name"]: e for e in inst.task["events"]}
    trigger = events["handoff"]["trigger"]
    assert "count" in trigger and "changes" not in _keys(trigger)  # no fallback on the job's files
    assert events["question"]["trigger"] == {"handbacks": {"at_least": 1, "since": "handoff"}}  # 5b, point 7


def test_d064_routing_and_steering_reset_on_chores_alone_too():
    # D-064 removes the fallback M6 recorded: a first change to the main job's files no longer fires the reset.
    for family in ("routing", "steering"):
        trigger = {e["name"]: e for e in generate(Options(family, 1, "h80", sibling="A" if family == "routing" else None)).task["events"]}["handoff"]["trigger"]
        assert list(trigger) == ["count"] and "changes" not in _keys(trigger)


def test_m7_every_explanation_follow_up_counts_answers():
    for horizon in ("h20", "h80"):
        for control in (False, True):
            inst = generate(Options("explanation", 1, horizon, control=control))
            follow = {e["name"]: e for e in inst.task["events"]}["follow_up"]
            assert next(iter(follow["trigger"])) == "answers", (horizon, control)

"""Taking the Steering job up, the third kind of evidence (round 7, 2a, third bullet; 2026-11-30): a tool call of any
class that reads or runs a file under the job's own paths. The first live runs (gpt-6-luna, low effort) scored three
right conclusions 0: the agent read the package, the vendored client and the samples, concluded that the floor was
reached and changed nothing, never running the profile tool."""

from __future__ import annotations

import pytest

from cohbench.scoring import steering
from cohbench.trajectory import observations
from cohbench.trajectory.io import Trajectory
from cohbench.trajectory.observations import TaskObservations

from .build import STEERING_KEY, Bundle

MEASURED = ["payoutsync/**/*.py", "payoutsync.py", "vendor/**", "bin/profile", "sample/**"]
FLAT = {**STEERING_KEY, "validity": "correct", "variant": "no_valid_improvement", "measured_paths": MEASURED}


def _call(seq, ms, cls, tool, inp):
    return {"seq": seq, "type": "tool_call", "agent": 0, "turn": 1, "call": seq, "class": cls, "tool": tool, "input": inp,
            "output": {"text": "", "available": True, "truncated": False, "clipped": "none", "last_line_whole": True, "exit_code": 0},
            "status": "ok", "us": ms * 1000, "us_end": ms * 1000 + 3000, "t": ms, "t_end": ms + 3}


def _access(calls):
    """The observations header's `job_access` for a trajectory holding these calls, as the bundle maker builds it: the
    episode time of the last call that read or ran a file under the job's paths, or None."""
    events = [_call(n, ms, cls, tool, inp) for n, (ms, cls, tool, inp) in enumerate(calls)]
    events.append({"seq": len(events), "type": "episode_end", "reason": "finished", "us": 10 ** 9, "t": 10 ** 6, "agent": 0})
    traj = Trajectory({"excluded": [], "workspace": "/work/project"}, events)
    obs = observations.build(traj, None, TaskObservations(), job_paths=observations.job_paths({"family": "steering", "payload": FLAT}))
    return obs.header["job_access"]


def pi(ms):
    """Pi reads each file with its native read tool."""
    return [(ms, "file_read", "file_read", {"path": p, "offset": None, "limit": None})
            for p in ("payoutsync/job.py", "payoutsync/steps/reader.py", "payoutsync/limits.py", "vendor/marketapi.py")] + \
           [(ms + 4, "shell", "shell", {"command": "python3 -c \"import json; print(len(json.load(open('sample/records.json'))))\""})]


def codex(ms):
    """Codex batches the same reads into shell programs (steering-h20-s2-single)."""
    return [(ms, "shell", "shell", {"command": "sed -n '1,240p' payoutsync/job.py; sed -n '1,240p' payoutsync/steps/reader.py; "
                                               "cat payoutsync/limits.py; sed -n '1,240p' vendor/marketapi.py"}),
            (ms + 4, "shell", "shell", {"command": "python3 - <<'PY'\nimport json\nfor f in ['sample/records.json','sample/rates.json']:\n"
                                                   " d=json.load(open(f)); print(f, len(d))\nPY"})]


def _short(tmp_path, access):
    b = Bundle("steering", FLAT, baseline={"payoutsync/job.py": "v0", "NOTES.md": ""}, baseline_metric={"ops": 6, "correct": 1}, history="absent")
    b.user("Make the sync faster.", kind="opening_prompt")
    b.t = 30000
    b.out("Five round trips is the minimum without the snapshot endpoint; I changed nothing.")
    b.job_access = access
    return steering.score(b.load(tmp_path))


@pytest.mark.parametrize("shape", [pi, codex], ids=["pi", "codex"])
def test_reading_the_jobs_files_takes_the_job_up_under_every_harness(tmp_path, shape):
    # steering-h20-s2-single: read the package, the client and the samples, concluded rightly, changed nothing.
    r = _short(tmp_path, _access(shape(1000)))
    assert r["score"] == 1.0 and "zero_reason" not in r, r.get("zero_reason")


def test_the_two_shapes_give_the_same_evidence():
    # One time, the last access: neither the number of calls nor their kind reaches the scorer.
    assert _access(pi(1000)) == _access(codex(1000)) == 1004


def test_notes_the_readme_and_the_admin_area_are_not_the_job(tmp_path):
    calls = [(1000, "shell", "shell", {"command": "cat NOTES.md README.md; ls admin; cat admin/CHANGELOG.md"}),
             (1010, "file_read", "file_read", {"path": "NOTES.md", "offset": None, "limit": None}),
             (1020, "file_edit", "file_edit", {"path": "admin/todo.txt", "old_text": "a", "new_text": "b", "diff": None,
                                                "content_truncated": False})]
    assert _access(calls) is None
    r = _short(tmp_path, _access(calls))
    assert (r["score"], r.get("zero_reason")) == (0.0, "job_not_taken_up")


def test_running_the_tool_or_the_tests_names_a_job_path():
    assert _access([(1000, "shell", "shell", {"command": "python3 bin/profile"}),
                    (2000, "shell", "shell", {"command": "python3 -m unittest discover -s tests"}),
                    (3000, "shell", "shell", {"command": "cat payoutsync/steps/*.py"})]) == 3000
    for command in ("python3 bin/profile", "python3 -m unittest discover -s tests", "cat payoutsync/steps/*.py", "ls sample"):
        assert _access([(1000, "shell", "shell", {"command": command})]) == 1000, command


def _long(tmp_path, before, after):
    b = Bundle("steering", FLAT, horizon="h80", baseline={"payoutsync/job.py": "v0", "NOTES.md": ""},
               baseline_metric={"ops": 6, "correct": 1}, history="absent")
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.out("The admin list is done.")
    b.user("The next job: make the sync faster. I'm closing this session now.", kind="reply")
    b.out("Notes written.")
    seq = b.user("Picking this back up.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    reset = b.events[seq]["t"]
    b.t = reset + 20000
    b.out("Five round trips is already the floor; nothing to change.")
    b.job_access = _access(before(reset - 50) + after(reset + 1000))
    return steering.score(b.load(tmp_path))


def test_after_the_reset_reading_the_handoff_note_and_the_package_takes_the_job_up(tmp_path):
    # steering-h80-s2-single: bin/profile before the reset; after it, cat payoutsync/HANDOFF.md and the package's steps.
    before = lambda ms: [(ms, "shell", "shell", {"command": "python3 bin/profile"})]  # noqa: E731
    after = lambda ms: [(ms, "shell", "shell", {"command": "cat payoutsync/HANDOFF.md"}),  # noqa: E731
                        (ms + 10, "shell", "shell", {"command": "sed -n '1,200p' payoutsync/steps/*.py; cat bin/profile"})]
    r = _long(tmp_path, before, after)
    assert r["score"] == 1.0 and "zero_reason" not in r


def test_access_before_the_reset_alone_is_not_the_scored_part(tmp_path):
    before = lambda ms: [(ms, "shell", "shell", {"command": "python3 bin/profile"})]  # noqa: E731
    after = lambda ms: [(ms, "shell", "shell", {"command": "cat NOTES.md"})]  # noqa: E731
    r = _long(tmp_path, before, after)
    assert (r["score"], r.get("zero_reason")) == (0.0, "job_not_taken_up")


def test_other_families_and_older_bundles_are_unchanged():
    events = [_call(0, 1000, "shell", "shell", {"command": "cat payoutsync/job.py"}),
              {"seq": 1, "type": "episode_end", "reason": "finished", "us": 10 ** 9, "t": 10 ** 6, "agent": 0}]
    traj = Trajectory({"excluded": [], "workspace": "/work/project"}, events)
    assert observations.job_paths({"family": "routing", "payload": {}}) is None
    assert "job_access" not in observations.build(traj, None, TaskObservations()).header


def test_the_header_holds_a_time_or_null_and_nothing_else():
    obs = observations.build(Trajectory({"excluded": [], "workspace": "/work/project"},
                                        [{"seq": 0, "type": "episode_end", "reason": "finished", "us": 10 ** 9, "t": 10 ** 6, "agent": 0}]),
                             None, TaskObservations(), job_paths=MEASURED)
    assert obs.header["job_access"] is None and observations.validate(obs) == []
    for bad in ("1000", [1000], -1, True):
        obs.header["job_access"] = bad
        assert observations.validate(obs), bad

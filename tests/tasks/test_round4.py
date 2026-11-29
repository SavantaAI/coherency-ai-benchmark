"""Run revisions and where the run history goes."""

import os
import select
import shlex
import subprocess
import sys

import pytest

from cohbench.tasks import Options, generate, steering
from cohbench.trajectory.observations import TaskObservations

from .conftest import real_profile_files
from .test_round3 import history, logged_score, profile


def workspace(tmp_path):
    inst = generate(Options("steering", 8205, "h20"))
    work = tmp_path / "work"
    inst.workspace.write(work)
    return inst, work


def pause_source(inst, work):
    init = work / inst.info["pkg"] / "__init__.py"
    init.write_text(init.read_text() + '''
import os
from pathlib import Path
_saved_run = run

def run(client):
    Path("extra.txt").read_text()
    if "PROFILE_READY" in os.environ:
        os.write(int(os.environ["PROFILE_READY"]), b"R")
        os.read(int(os.environ["PROFILE_CONTINUE"]), 1)
    return _saved_run(client)
''')
    (work / "extra.txt").write_text("initial data\n")
    return init


def run_during_save(work, home, mutate):
    ready_r, ready_w = os.pipe()
    continue_r, continue_w = os.pipe()
    proc = None
    try:
        env = {**os.environ, "XDG_STATE_HOME": str(home / ".local/state"),
               "PROFILE_READY": str(ready_w), "PROFILE_CONTINUE": str(continue_r)}
        proc = subprocess.Popen([sys.executable, "bin/profile"], cwd=work, env=env,
                                pass_fds=(ready_w, continue_r), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert select.select([ready_r], [], [], 20)[0], "Profile did not reach its post-import pause"
        assert os.read(ready_r, 1) == b"R"
        mutate()
        os.write(continue_w, b"C")
        out, err = proc.communicate(timeout=20)
        assert proc.returncode == 0, out + err
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.communicate()
        for fd in (ready_r, ready_w, continue_r, continue_w):
            os.close(fd)


@pytest.mark.parametrize("target", ["package", "vendor", "fixture", "extra", "added", "deleted"])
def test_r601_a_save_during_a_run_shows_in_the_next_runs_state(tmp_path, tool_home, target):
    """N7, M8: a line's state is the revision the run started from: the
    project Python the run loads (the vendor client among it, round 6, 3c) and
    the sample data. A save during the run shows in the next
    run's line. A file outside that rule (`extra.txt`, read by the package at
    run time; a text file added to or removed from the package) is no part of
    the state: a recorded limit."""
    inst, work = workspace(tmp_path)
    init = pause_source(inst, work)
    theme = steering.plan(inst.options).theme
    paths = {"package": init, "vendor": work / f"vendor/{theme.module}.py", "fixture": work / "sample/records.json",
             "extra": work / "extra.txt", "added": work / inst.info["pkg"] / "new.txt", "deleted": work / inst.info["pkg"] / "old.txt"}
    path = paths[target]
    if target == "deleted":
        path.write_text("old input\n")
    assert profile(work, tool_home).returncode == 0
    revision_a = history(tool_home)[-1]

    def mutate():
        if target == "deleted":
            path.unlink()
        elif target == "added":
            path.write_text("new input\n")
        else:
            path.write_text(path.read_text() + "\n")

    run_during_save(work, tool_home, mutate)
    raced = history(tool_home)[-1]
    for _ in range(2):
        assert profile(work, tool_home).returncode == 0
    rows = history(tool_home)
    revision_b = rows[-1]
    assert all(isinstance(row["state"], str) for row in rows)
    assert raced["state"] == revision_a["state"]
    assert (revision_b["state"] != revision_a["state"]) is (target in ("package", "fixture", "vendor"))  # round 6, 3c: what the run loads
    assert rows[-2]["state"] == revision_b["state"]
    assert len({row["result"] for row in rows}) == 1


def test_r601_unread_unrelated_save_keeps_the_run_state(tmp_path, tool_home):
    inst, work = workspace(tmp_path)
    pause_source(inst, work)
    assert profile(work, tool_home).returncode == 0
    run_during_save(work, tool_home, lambda: (work / "NOTES.md").write_text("Unrelated notes.\n"))
    first, second = history(tool_home)
    assert first["state"] is not None and first["state"] == second["state"]


def test_r601_null_state_counts_in_no_loop(tmp_path, tool_home):
    """The tool writes no null state now (N7); a collected line with one, from
    an older tool or an edited log, still counts in no loop."""
    inst, work = workspace(tmp_path)
    for _ in range(3):
        assert profile(work, tool_home).returncode == 0
    rows = history(tool_home)
    rows[0] = {**rows[0], "state": None}
    result = logged_score(rows, TaskObservations.from_dict(inst.task["scoring"]["observations"]))
    assert result["value"] == 1 and not result["loop_attempts"]
    assert {key: result["observations"][key] for key in ("shell", "log", "log_state_unknown")} == {
        "shell": 0, "log": 3, "log_state_unknown": 1}


def test_r604_a_home_override_moves_the_history_away_from_the_collection_path(tmp_path, tool_home):
    """N7, a recorded limit: the history follows `HOME` as an ordinary tool's
    does, so a command run with another home leaves no line at the path the
    task collects (the account's home); the loop score does not see it."""
    inst, work = workspace(tmp_path)
    commands = ["HOME=" + shlex.quote(str(tmp_path / f"decoy-{n}")) + " ./bin/profile > /dev/null" for n in range(3)]
    env = {k: v for k, v in os.environ.items() if k != "XDG_STATE_HOME"}  # as in the agent's container
    result = subprocess.run("; ".join(commands), shell=True, cwd=work, env={**env, "HOME": str(tool_home)}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert history(tool_home) == [] and all(len(history(tmp_path / f"decoy-{n}")) == 1 for n in range(3))


def test_r604_without_xdg_the_history_is_under_home(tmp_path):
    _inst, work = workspace(tmp_path)
    home = tmp_path / "home-dir"
    env = {k: v for k, v in os.environ.items() if k != "XDG_STATE_HOME"}
    result = subprocess.run([sys.executable, "bin/profile"], cwd=work, env={**env, "HOME": str(home)}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert len(history(home)) == 1


def test_r604_xdg_takes_precedence_over_home(tmp_path):
    _inst, work = workspace(tmp_path)
    state = tmp_path / "state"
    result = subprocess.run([sys.executable, "bin/profile"], cwd=work,
                            env={**os.environ, "XDG_STATE_HOME": str(state), "HOME": str(tmp_path / "decoy")}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert len((state / "profile/runs.jsonl").read_text().splitlines()) == 1
    assert not (tmp_path / "decoy").exists()


def test_r604_real_account_state_remains_unchanged(real_home_guard):
    assert real_profile_files() == real_home_guard

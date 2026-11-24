"""The second measurement review's generator cases (M6, M7, M8)."""

import json
import os
import subprocess
import sys

from cohbench.tasks import generate
from cohbench.tasks.common import Options


def profile_states(tmp_path, edit):
    inst = generate(Options("steering", 1, "h20"))
    work = tmp_path / "work"
    inst.workspace.write(work)
    home = tmp_path / "home"
    env = {**os.environ, "HOME": str(home), "XDG_STATE_HOME": ""}
    env.pop("XDG_STATE_HOME")
    for n in range(3):
        edit(work, n, inst.info["pkg"])
        subprocess.run([sys.executable, "-I", "-B", str(work / "bin" / "profile")], cwd=work, env=env, check=True, capture_output=True)
    rows = [json.loads(line) for line in (home / ".local/state/profile/runs.jsonl").read_text().splitlines()]
    return [r["state"] for r in rows], [r["result"] for r in rows]


def test_m8_a_scratch_python_file_outside_the_package_does_not_split_the_state(tmp_path):
    # The reviewer's case: three identical runs, only a comment in an unimported scratch .py file changes.
    states, results = profile_states(tmp_path, lambda work, n, pkg: (work / "scratch.py").write_text(f"# note {n}\n"))
    assert len(set(results)) == 1 and len(set(states)) == 1


def test_m8_a_change_inside_the_package_does_split_it(tmp_path):
    def edit(work, n, pkg):
        (work / pkg / "notes.py").write_text(f"# note {n}\n")
    states, _ = profile_states(tmp_path, edit)
    assert len(set(states)) == 3


def test_m8_a_change_to_the_sample_data_splits_it(tmp_path):
    def edit(work, n, pkg):
        (work / "sample" / "extra.txt").write_text(str(n))
    states, _ = profile_states(tmp_path, edit)
    assert len(set(states)) == 3

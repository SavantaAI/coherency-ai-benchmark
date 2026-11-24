"""Original-record timing classification and portable runtime comparisons."""
import subprocess
import sys

import pytest

from cohbench.scoring import steering
from .build import Bundle, STEERING_KEY
from . import test_review5, test_review7, test_review8, test_round4, test_round5
from .test_round4 import validated


def rename_span_episode(path, destination, *, directory=False, entry_only=False, reverse=False):
    source = "admin/scratch" if reverse else "scratch"
    # 5b, M4: everything outside the measured paths is ignored: admin/**, and with `entry_only` the moved entry's own name.
    ignored = ["holding" if reverse else "scratch"] if entry_only else []
    patterns = ["ticketsync/**", "scratch/**", "holding/**"] + [x for x in ("scratch", "holding") if x not in ignored]
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct", "measured_paths": patterns},
               baseline={"ticketsync/steps/reader.py": "original"}, baseline_metric={"ops": 100, "correct": 1})
    b.user("Improve the sync.", kind="opening_prompt")
    files = {source: "" if directory else "notes"}
    if directory:
        files[source + "/notes.txt"] = "notes"
        files[source + "/nested/keep.txt"] = "keep"
    b.batch(2000, 2000, files, {"ops": 100, "correct": 1})
    b.batch(10000, 10000, {"ticketsync/steps/reader.py": None}, {"ops": 33, "correct": 0})
    changes = {"ticketsync/steps/reader.py": "restored and improved"}
    if destination is None:
        changes["admin/chore.txt"] = "done"
    else:
        changes[destination] = files[source]
    b.batch(10980, 11040, changes, {"ops": 90, "correct": 1})
    if destination is not None:
        moved = next(r for r in b.records if r.get("type") == "change" and r["batch"] == 3 and r["path"] == destination)
        moved.update(kind="moved", **{"from": source})
    if directory:
        for r in b.records:
            if r.get("type") == "change" and r["path"] in (source, destination):
                r.update(file_type="dir", mode="0755", sha256=None, content="none")
    named = {r.get("sha256") for r in b.records}
    b.blobs = {sha: data for sha, data in b.blobs.items() if sha in named}
    return validated(b, path)


@pytest.mark.parametrize("directory", [False, True])
@pytest.mark.parametrize("destination, reverse", [("holding/scratch", False), ("admin/scratch", False), (None, False), ("admin/other", True)])
def test_a_rename_across_the_ignored_paths_is_an_ordinary_change(tmp_path, directory, destination, reverse):
    # M2: ignored paths only decide whether a whole batch is dropped; a kept batch keeps every change and its span.
    result = steering.score(rename_span_episode(tmp_path, destination, directory=directory, reverse=reverse))
    assert result["score"] == 1 and "ambiguous_boundaries" not in result
    # Reversed, the first batch only writes under admin/ with an unchanged reading, so it is dropped.
    assert [m["side"] for m in result["moves"]] == (["toward"] if reverse else ["level", "toward"])
    assert result["ignored_batches"] == ([1] if reverse else [])


@pytest.mark.parametrize("reverse", [False, True])
def test_a_moved_directory_is_in_the_real_tree(tmp_path, reverse):
    destination = "holding" if reverse else "admin/scratch"
    ep = rename_span_episode(tmp_path, destination, directory=True, entry_only=True, reverse=reverse)
    projected, _, _ = steering.measured_episode(ep)
    assert f"{destination}/notes.txt" in projected.tree(3)
    assert steering.score(ep)["score"] == 1


RUNTIME_TESTS = [
    test_round4.test_ordinary_inputs_match_across_runtimes_and_hash_seeds,
    test_round5.test_json_and_diagnostics_match_across_runtimes_and_hash_seeds,
    test_review5.test_log_scoring_and_check_failures_match_across_runtimes_and_hash_seeds,
    test_review7.test_report_numbers_match_across_runtimes_and_hash_seeds,
    test_review8.test_exact_score_and_report_bytes_across_pythons_and_hash_seeds,
]


@pytest.mark.parametrize("test", RUNTIME_TESTS, ids=lambda test: test.__name__)
@pytest.mark.parametrize("missing", ["3.12", "3.15"])
def test_every_runtime_comparison_skips_when_an_interpreter_is_missing(tmp_path, monkeypatch, test, missing):
    def lookup(command, **kw):
        assert command[:-1] == ["uv", "python", "find", "--offline", "--system"]
        return subprocess.CompletedProcess(command, int(command[-1] == missing), sys.executable + "\n", "")

    def no_child(*args, **kw):
        pytest.fail("a runtime comparison attempted work before both interpreters were found")

    monkeypatch.setattr(subprocess, "run", lookup)
    monkeypatch.setattr(subprocess, "check_output", no_child)
    with pytest.raises(pytest.skip.Exception, match=f"requires installed Python {missing}; offline lookup found none"):
        test(tmp_path)

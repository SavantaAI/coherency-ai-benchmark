"""R4-09 for the self check's launcher: an episode that ends as a rerun leaves
a rerun marker beside the score files, carrying the instance, the
configuration and the reason, and the report counts it. Fast: the run itself
is replaced by a failed outcome."""

import json

from cohbench.tasks import Options, generate_to
from cohbench.tasks.common import dumps, task_digest

from . import run as R


def test_r4_09_a_failed_episode_leaves_a_marker_the_report_counts(tmp_path, monkeypatch):
    suite = tmp_path / "suite"
    o = Options("routing", 2, "h20")  # no clash, no siblings: one instance
    generate_to(o, suite / o.name())
    t = json.loads((suite / o.name() / "task.json").read_text())
    (suite / "suite.json").write_text(dumps({"format": "cohbench-task-suite", "version": 1, "instances": [
        {"dir": o.name(), **t["grouping"], "digest": task_digest(suite / o.name())}]}))

    def failed(instance, who, output, variant=None):
        output.mkdir(parents=True)
        return {"task_sha256": task_digest(instance), "mode": "default", "grouping": t["grouping"], "instance": instance.name,
                "agent": who, "episode": "e" + ("1" if who == "ideal" else "2") * 16, "script_variant": variant, "profile_runs": 0,
                "status": "failed", "end_reason": None, "failure": "export_rejected", "wall_seconds": 0.0,
                "detail": "the export failed validation", "errors": [], "path": str(output)}

    monkeypatch.setattr(R, "run_one", failed)
    rows, reports = R.run_suite(suite, tmp_path / "out", workers=1)
    assert [r["scored"] for r in rows] == [False, False]
    for r in rows:
        marker = json.loads((tmp_path / "out" / r["marker"]).read_text())
        assert marker["rerun_required"] and marker["rerun_reason"] == "export_rejected"
        assert marker["task"]["instance"]["seed"] == 2 and marker["configuration"]["harness"] == "simulated-pi"
    report = json.loads((tmp_path / "out" / "results-report" / "report.json").read_text())
    assert report["inputs"]["rerun_markers"] == 2 and len(report["inputs"]["rerun_required"]) == 2

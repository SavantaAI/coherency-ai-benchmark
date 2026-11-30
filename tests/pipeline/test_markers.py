"""R4-09 for the self check's launcher: an episode that ends as a rerun leaves
a rerun marker beside the score files, carrying the instance, the
configuration and the reason, and the report counts it. Fast: the run itself
is replaced by a failed outcome."""

import json
from pathlib import Path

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


import pytest  # noqa: E402

from cohbench.scoring.score import RERUN_REASONS, configuration_identity  # noqa: E402


def _one_instance(tmp_path):
    suite = tmp_path / "suite"
    o = Options("routing", 2, "h20")
    generate_to(o, suite / o.name())
    t = json.loads((suite / o.name() / "task.json").read_text())
    (suite / "suite.json").write_text(dumps({"format": "cohbench-task-suite", "version": 1, "instances": [
        {"dir": o.name(), **t["grouping"], "digest": task_digest(suite / o.name())}]}))
    return suite, o, t


@pytest.mark.parametrize("reason", RERUN_REASONS)
def test_r5_04_the_self_check_launcher_marks_every_rerun_reason_with_the_full_identity(tmp_path, monkeypatch, reason):
    suite, _o, t = _one_instance(tmp_path)

    def failed(instance, who, output, variant=None):
        output.mkdir(parents=True)
        return {"task_sha256": task_digest(instance), "mode": "default", "grouping": t["grouping"], "instance": instance.name,
                "agent": who, "episode": "e" + ("1" if who == "ideal" else "2") * 16, "script_variant": variant, "profile_runs": 0,
                "status": "failed", "end_reason": None, "failure": reason, "wall_seconds": 0.0, "detail": "injected", "errors": [],
                "path": str(output)}

    monkeypatch.setattr(R, "run_one", failed)
    rows, _reports = R.run_suite(suite, tmp_path / "out", workers=1)
    for r in rows:
        marker = json.loads((tmp_path / "out" / r["marker"]).read_text())
        assert marker["rerun_reason"] == reason and marker["poll_s"] == R.POLL_S
        assert marker["configuration"] == configuration_identity({"harness": "simulated-pi", "model": marker["configuration"]["model"]}, R.POLL_S)
    report = json.loads((tmp_path / "out" / "results-report" / "report.json").read_text())
    assert report["inputs"]["rerun_markers"] == 2
    assert [sec["poll_s"] for sec in report["sections"]] == [str(R.POLL_S)]  # counted in its own section, not "not recorded"


@pytest.mark.parametrize("reason", RERUN_REASONS)
def test_r5_04_run_live_writes_a_marker_for_every_rerun_reason(tmp_path, monkeypatch, reason):
    # The reviewer's case: an injected export_rejected in run_live() gave a result row and no rerun marker.
    from cohbench.runner.run import Outcome

    from . import real

    suite, o, _t = _one_instance(tmp_path)
    reference = tmp_path / "reference"
    reference.mkdir()
    (reference / "ideal.score.json").write_text(json.dumps({"task": {"sha256": task_digest(suite / o.name())}, "score": None}))
    monkeypatch.setattr(real, "INSTANCES", ((o.name(), "ideal"),))
    monkeypatch.setattr(real, "check_reference", lambda ref: {(o.name(), "ideal"): {"score_file": "ideal.score.json"}})
    monkeypatch.setattr(real, "observed", lambda score: None)
    monkeypatch.setattr(real, "run_episode", lambda task, config, factory, policy, out: Outcome(Path(out), "failed", None, reason, "injected"))
    rows = real.run_live(suite, reference, tmp_path / "live", provider="explabs")
    marker = json.loads(Path(rows[0]["marker"]).read_text())
    assert marker["rerun_reason"] == reason and marker["poll_s"] == 5.0
    # Ruling b: Pi's forced thinking is the model's `reasoning: off`, part of the identity.
    assert marker["configuration"] == configuration_identity({"harness": "pi", "model": "kimi-k3.1-pro", "execution": "docker",
                                                              "settings": {"reasoning": "off"}, "harness_settings": {"provider": "explabs"}}, 5.0)


@pytest.mark.parametrize("reason", RERUN_REASONS)
def test_run_live_under_codex_marks_every_rerun_reason_with_codex_s_settings(tmp_path, monkeypatch, reason):
    """The Codex unit on the measurement model: the live launcher's marker
    names the harness it ran, with Codex's own configuration (web search
    disabled among it) as its `harness_settings`, for every rerun reason, the
    two of this unit (`subscription_limit`, `unmodelled_run`) included. With a
    run manifest, the marker names what the run recorded: its harness version
    and its settings (round 7, 4a; ruling c)."""
    from cohbench.driver.harness import harness
    from cohbench.runner.run import Outcome

    from . import real

    suite, o, _t = _one_instance(tmp_path)
    reference = tmp_path / "reference"
    reference.mkdir()
    (reference / "ideal.score.json").write_text(json.dumps({"task": {"sha256": task_digest(suite / o.name())}, "score": None}))
    monkeypatch.setattr(real, "INSTANCES", ((o.name(), "ideal"),))
    monkeypatch.setattr(real, "check_reference", lambda ref: {(o.name(), "ideal"): {"score_file": "ideal.score.json"}})
    monkeypatch.setattr(real, "observed", lambda score: None)
    monkeypatch.setattr(real, "run_episode", lambda task, config, factory, policy, out: Outcome(Path(out), "failed", reason, reason, "injected"))
    rows = real.run_live(suite, reference, tmp_path / "live", harness="codex")
    marker = json.loads(Path(rows[0]["marker"]).read_text())
    hs = harness("codex").harness_settings
    assert hs["web_search"] == "disabled"
    assert marker["rerun_reason"] == reason and marker["configuration"] == configuration_identity(
        {"harness": "codex", "model": "gpt-6-luna", "execution": "docker", "harness_settings": hs}, 5.0)
    assert {"subscription_limit", "unmodelled_run"} <= set(RERUN_REASONS)

    def ran(task, config, factory, policy, out):
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / "run.json").write_text(json.dumps({"harness": "codex", "harness_version": "0.171.0", "t3_version": "t3 1",
                                                        "driver_version": "d1", "model": "gpt-6-luna", "settings": {}, "harness_settings": hs}))
        return Outcome(Path(out), "failed", reason, reason, "injected")

    monkeypatch.setattr(real, "run_episode", ran)
    rows = real.run_live(suite, reference, tmp_path / "live2", harness="codex")
    marker = json.loads(Path(rows[0]["marker"]).read_text())
    assert marker["configuration"] == configuration_identity(
        {"harness": "codex", "harness_version": "0.171.0", "t3_version": "t3 1", "driver_version": "d1", "model": "gpt-6-luna",
         "execution": "docker", "harness_settings": hs}, 5.0)


def test_a_reasoning_setting_is_another_row_of_one_column_never_another_column():
    """Ruling b: a model option is the row (the model's `settings`), the
    harness's own configuration the column."""
    from cohbench.driver.harness import launch_configuration
    from cohbench.scoring.report import column_key, configuration_key, row_key, row_label

    plain = launch_configuration("codex", "gpt-6-sol")
    low = launch_configuration("codex", "gpt-6-sol", {"reasoningEffort": "low"})
    assert low["settings"] == {"reasoning": "low"} and not any(k.startswith("model_option") for k in low["harness_settings"])
    assert configuration_key(plain) != configuration_key(low)
    assert column_key(plain) == column_key(low) and row_key(plain) != row_key(low)
    assert row_label(low) != row_label(plain)
    # Pi's forced thinking is a model setting. Its provider is a harness setting.
    from cohbench.scoring.score import configuration_identity

    pi = launch_configuration("pi", "claude-haiku-5-5", execution="docker")
    assert pi["correction_delivery"] == "native_steer"
    assert configuration_identity(pi, 5.0) == configuration_identity(
        {"harness": "pi", "model": "claude-haiku-5-5", "execution": "docker", "settings": {"reasoning": "off"},
         "harness_settings": {"provider": "anthropic"}}, 5.0)
    assert column_key(pi) != column_key(launch_configuration("pi", "claude-haiku-5-5", provider="explabs"))
    assert row_key(pi) != row_key({"model": "claude-haiku-5-5"})

"""The command line."""

from __future__ import annotations

import json
from pathlib import Path

from cohbench.runner.__main__ import main

from .conftest import DEMO, write_task
from .fake import Act, FakeClock, FakeEpisode


def test_check_task(capsys, tmp_path: Path) -> None:
    assert main(["check-task", str(DEMO)]) == 0
    assert json.loads(capsys.readouterr().out)["events"] == ["conflict", "format_change", "handoff", "check_in"]
    bad = write_task(tmp_path, lambda d: d["prompt"].__setitem__("opening", "Run the eval."))
    assert main(["check-task", str(bad)]) == 1
    assert "error: prompt.opening: reaches the agent and holds telling words ['eval']" in capsys.readouterr().out


def test_run_with_a_factory(capsys, tmp_path: Path) -> None:
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()
    made = {}

    def factory(spec):
        made["ep"] = FakeEpisode([Act(writes=[(2, "out/job-c.log", "CONFLICT: x\n")], final="Done.")], tmp_path / "drv", clock)
        made["spec"] = spec
        return made["ep"]

    args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "claude-haiku-5-5", "--upstream", "real:/nonexistent/key",
            "--mode", "coached", "--out", str(tmp_path / "out"), "--policy", f"scripted:{rules}", "--episode", "cli-1"]
    assert main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "usable" and out["end"] == "finished" and Path(out["path"]).name == "cli-1"
    assert made["spec"].upstream == ("real", Path("/nonexistent/key")) and made["spec"].mode == "coached"


def test_run_usage_errors(capsys, tmp_path: Path) -> None:
    base = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "m", "--upstream", "scripted:s.json", "--mode", "default",
            "--out", str(tmp_path)]
    assert main(base + ["--policy", "classifier:x"]) == 2
    assert main(base + ["--policy", "scripted:no-such-file.json"]) == 2
    assert "no-such-file.json" in capsys.readouterr().err
    fake = lambda spec: None  # noqa: E731 - never reached
    for bad in (["--poll-s", "0"], ["--poll-s", "nan"], ["--poll-s", "-1"], ["--episode", "has space"], ["--episode", "x" * 65], ["--episode", ""]):
        assert main(base + ["--policy", "scripted:x.json"] + bad, factory=fake) == 2, bad


def test_run_not_reached_exits_0(capsys, tmp_path: Path) -> None:
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()
    args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "m", "--upstream", f"scripted:{DEMO / 'scripted-run.json'}", "--mode", "default",
            "--out", str(tmp_path / "out"), "--policy", f"scripted:{rules}", "--episode", "nr"]
    assert main(args, factory=lambda spec: FakeEpisode([Act()] * 4, tmp_path / "drv", clock), sleep=clock.sleep, utcnow=clock.utcnow) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "usable"  # M5: it goes to the scorer


def test_the_integration_marker_expression() -> None:
    """m8: `-m 'not integration'` must not start Docker."""
    from .conftest import integration_selected

    assert integration_selected("integration") and integration_selected("integration and not slow")
    assert not integration_selected("not integration") and not integration_selected("") and not integration_selected("slow and not  integration")


def test_the_classifier_kind_registers_when_present() -> None:
    """The CLI imports `cohbench.user.kind` when the classifier unit is there; it works without it."""
    import importlib.util

    from cohbench.runner.policy import POLICY_KINDS

    assert "scripted" in POLICY_KINDS
    if importlib.util.find_spec("cohbench.user") is not None and importlib.util.find_spec("cohbench.user.kind") is not None:
        assert "classifier" in POLICY_KINDS


def test_r4_09_a_failed_episode_leaves_a_rerun_marker_and_a_twice_failed_instance_is_not_run_again(capsys, tmp_path: Path) -> None:
    # The reviewer's case: a failure with no bundle to score (here, a close that failed) left no marker,
    # and nothing stopped a launcher rerunning the instance.
    from cohbench.scoring.score import FORMAT

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()
    out_dir = tmp_path / "out"

    def run(episode, **kw):
        args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "m", "--upstream", "real:/nonexistent/key", "--mode", "default",
                "--out", str(out_dir), "--policy", f"scripted:{rules}", "--episode", episode]
        factory = lambda spec: FakeEpisode([Act(final="Done.")], tmp_path / f"drv-{episode}", clock, recorded={"model": "m"}, **kw)  # noqa: E731
        code = main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow)
        return code, json.loads(capsys.readouterr().out)

    code, first = run("cli-a", close_error=True)
    assert code == 1 and first["status"] == "failed"
    failed = Path(first["path"])
    marker = json.loads((failed / "rerun.score.json").read_text())
    launch = json.loads((failed / "launch.json").read_text())
    assert marker["format"] == FORMAT and marker["rerun_required"] and marker["rerun_reason"] == first["failure"]
    # Round 7, 4a: the marker names what ran, the versions the run recorded among it, and (ruling b) Pi's
    # forced thinking as the model's `reasoning: off`.
    assert marker["configuration"] == {"harness": "pi", "model": "m", "harness_version": "1.6.0", "driver_version": "driver-1",
                                       "t3_version": "0.1.12-nightly.20261121.5051", "settings": {"reasoning": "off"},
                                       "harness_settings": {"provider": "anthropic"},
                                       "poll_s": launch["configuration"]["poll_s"]}
    assert marker["grouping"]["mode"] == "default" and marker["poll_s"] == launch["configuration"]["poll_s"] is not None
    assert marker["task"]["sha256"] == launch["task_sha256"] and launch["status"] == "failed"
    assert json.loads((failed / "run.json").read_text())["scorer_episode"] == marker["episode"]
    assert run("cli-b", close_error=True)[0] == 1
    code, third = run("cli-c")
    assert code == 3 and third["status"] == "not_run" and third["unjudged"] == f"rerun twice for {first['failure']}: unjudged"
    assert not (out_dir / "cli-c").exists()
    # Another mode is another configuration: it runs.
    args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "m", "--upstream", "real:/nonexistent/key", "--mode", "coached",
            "--out", str(out_dir), "--policy", f"scripted:{rules}", "--episode", "cli-d"]
    assert main(args, factory=lambda spec: FakeEpisode([Act(final="Done.")], tmp_path / "drv-d", clock), sleep=clock.sleep, utcnow=clock.utcnow) == 0


def test_r5_04_another_polling_interval_is_another_configuration(capsys, tmp_path: Path) -> None:
    # The reviewer's case: two close_failed outcomes at --poll-s 5, then the same task, harness and model at
    # --poll-s 0.5. The launch identity omitted the polling interval, so the CLI returned not_run.
    from cohbench.scoring.score import configuration_identity

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()
    out_dir = tmp_path / "out"

    def run(episode, poll, **kw):
        args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "m", "--upstream", "real:/nonexistent/key", "--mode", "default",
                "--out", str(out_dir), "--policy", f"scripted:{rules}", "--episode", episode, "--poll-s", poll]
        factory = lambda spec: FakeEpisode([Act(final="Done.")], tmp_path / f"drv-{episode}", clock, recorded={"model": "m"}, **kw)  # noqa: E731
        code = main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow)
        return code, json.loads(capsys.readouterr().out)

    for episode in ("p5-a", "p5-b"):
        code, out = run(episode, "5", close_error=True)
        assert code == 1
        marker = json.loads((Path(out["path"]) / "rerun.score.json").read_text())
        ran = {"harness": "pi", "model": "m", "harness_version": "1.6.0", "driver_version": "driver-1", "t3_version": "0.1.12-nightly.20261121.5051",
               "settings": {"reasoning": "off"}, "harness_settings": {"provider": "anthropic"}}
        assert marker["configuration"] == configuration_identity(ran, 5.0) and marker["poll_s"] == 5.0  # round 7, 4a: what ran
    assert run("p5-c", "5")[0] == 3
    code, out = run("p05", "0.5")
    assert code == 0 and out["status"] == "usable"


def test_6_4a_another_harness_version_is_another_configuration(capsys, tmp_path: Path) -> None:
    # The reviewer's case: two failed launches at Pi 1.0, then a launch at Pi 1.1 returned not_run before opening the port.
    from cohbench.scoring.score import configuration_identity

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()
    out_dir = tmp_path / "out"

    def run(episode, version, **kw):
        args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "m", "--upstream", "real:/nonexistent/key", "--mode", "default",
                "--out", str(out_dir), "--policy", f"scripted:{rules}", "--episode", episode, "--harness-version", version,
                "--driver-version", "d1", "--t3-version", "t1", "--settings", '{"reasoning": "high"}']
        factory = lambda spec: FakeEpisode([Act(final="Done.")], tmp_path / f"drv-{episode}", clock,  # noqa: E731
                                           recorded={"model": "m", "harness_version": version, "driver_version": "d1", "t3_version": "t1",
                                                     "settings": {"reasoning": "high"}}, **kw)  # ruling b: the run records its settings
        code = main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow)
        return code, json.loads(capsys.readouterr().out)

    for episode in ("p10-a", "p10-b"):
        code, out = run(episode, "1.0", close_error=True)
        marker = json.loads((Path(out["path"]) / "rerun.score.json").read_text())
        assert marker["configuration"] == configuration_identity({"harness": "pi", "harness_version": "1.0", "model": "m", "driver_version": "d1",
                                                                  "t3_version": "t1", "settings": {"reasoning": "high"},
                                                                  "harness_settings": {"provider": "anthropic"}}, 5.0)
    assert run("p10-c", "1.0")[0] == 3
    code, out = run("p11", "1.1")
    assert code == 0 and out["status"] == "usable"


def test_launcher_refuses_the_classifier_model_before_opening(tmp_path, capsys, monkeypatch):
    from cohbench.user import api

    cfg = Path("cohbench/user/configs/explabs-kimi-k3.1-pro.json").resolve()

    def unexpected(*args, **kwargs):
        raise AssertionError("admission must precede key access and episode creation")

    monkeypatch.setattr(api, "read_key", unexpected)
    args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "explabs/kimi-k3.1-pro",
            "--upstream", "real:/nonexistent/key", "--out", str(tmp_path), "--mode", "default",
            "--policy", f"classifier:{cfg}"]
    assert main(args, factory=unexpected) == 2
    err = capsys.readouterr().err
    assert "tested model 'explabs/kimi-k3.1-pro' matches classifier model 'kimi-k3.1-pro'" in err
    assert not list(tmp_path.iterdir())


def test_pi_provider_separates_rerun_allowances(tmp_path, capsys):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()

    def run(eid, provider, fail, *flags):
        args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "m", "--upstream", "real:/nonexistent/key",
                "--mode", "default", "--out", str(tmp_path / "out"), "--policy", f"scripted:{rules}", "--episode", eid,
                "--provider", provider, *flags]

        def factory(spec):
            return FakeEpisode([Act(final="Done.")], tmp_path / f"driver-{eid}", clock,
                               recorded={"model": "m", "harness_settings": {"provider": spec.provider}}, close_error=fail)

        code = main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow)
        return code, json.loads(capsys.readouterr().out)

    for eid in ("one", "two"):
        code, result = run(eid, "explabs", True)
        assert code == 1
        launch = json.loads((Path(result["path"]) / "launch.json").read_text())
        marker = json.loads((Path(result["path"]) / "rerun.score.json").read_text())
        assert launch["configuration"]["harness_settings"] == {"provider": "explabs"}
        assert marker["configuration"] == launch["configuration"]
    assert run("three", "explabs", True)[0] == 3
    code, result = run("four", "anthropic", False, "--harness-settings", '{"provider":"explabs"}')
    assert code == 0
    launch = json.loads((Path(result["path"]) / "launch.json").read_text())
    assert launch["flags_disagree"]["harness_settings"] == {"flag": {"provider": "explabs"}, "recorded": {"provider": "anthropic"}}


def test_launcher_warns_when_glm_is_launched_with_reasoning_off(tmp_path, capsys):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()
    model = "glm-5.3-flash-uncensored"
    args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", model, "--provider", "explabs",
            "--upstream", "real:/nonexistent/key", "--out", str(tmp_path / "out"), "--mode", "default",
            "--policy", f"scripted:{rules}"]

    def factory(spec):
        return FakeEpisode([Act(final="Done.")], tmp_path / "driver", clock,
                           recorded={"model": spec.model, "harness_settings": {"provider": spec.provider}})

    assert main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow) == 0
    warning = capsys.readouterr().err
    assert model in warning and "reasoning" in warning and "off" in warning

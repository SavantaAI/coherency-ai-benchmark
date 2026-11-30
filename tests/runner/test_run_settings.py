"""A-S3, ruling b: what a run was configured with is in its configuration
record, in two objects: the model's `settings` (a model option, under its
shared key) and the harness's own `harness_settings`."""

from __future__ import annotations

import json

from types import SimpleNamespace

from cohbench.driver.harness import harness, launch_configuration, model_settings
from cohbench.runner.adapter import DriverEpisode


def test_codex_s_harness_settings_are_its_own_configuration_and_no_model_option_is_among_them():
    """Round neon, m2; ruling b: Codex's web search is off (M4), a harness
    setting; Pi records which provider was selected."""
    assert harness("codex").harness_settings == {"analytics": "off", "features.apps": "off", "features.plugins": "off", "web_search": "disabled",
                                                 "transport.websocket": "refused (426); HTTP fallback", "wham.settings_usage_rate_limits": "refused (403)",
                                                 "token_refresh": "refused"}
    assert harness("pi").configured_harness_settings() == {"provider": "anthropic"}
    for name in ("codex", "pi"):
        assert not any(k.startswith("model_option") or k in ("thinking", "reasoningEffort", "reasoning") for k in harness(name).harness_settings)


def test_a_model_option_is_the_model_s_reasoning_setting_for_both_harnesses():
    """Ruling b: Codex's reasoning effort and Pi's thinking take one key,
    `reasoning`, in the model's settings; Pi's forced `thinking: off` is
    recorded the same way; Codex at its default sends no option."""
    assert model_settings("pi") == {"reasoning": "off"}
    assert model_settings("codex") == {}
    assert model_settings("codex", {"reasoningEffort": "low"}) == {"reasoning": "low"}
    assert model_settings("pi", {"thinking": "high"}) == {"reasoning": "high"}
    pi, codex = launch_configuration("pi", "m"), launch_configuration("codex", "m", {"reasoningEffort": "low"})
    assert pi["settings"] == {"reasoning": "off"} and pi["harness_settings"] == {"provider": "anthropic"}
    assert codex["settings"] == {"reasoning": "low"} and codex["harness_settings"]["web_search"] == "disabled"
    assert "settings" not in launch_configuration("codex", "m")


def test_the_description_and_the_run_record_carry_both_objects():
    from cohbench.runner.record import run_manifest

    hs = dict(harness("codex").harness_settings)
    ep = SimpleNamespace(describe=lambda: {"harness": "codex", "harness_version": "0.171.0", "t3_version": "t3 v0", "driver_version": "d",
                                           "model": "gpt-6-luna", "settings": {"reasoning": "low"}, "harness_settings": hs})
    adapter = DriverEpisode.__new__(DriverEpisode)
    adapter.ep = ep
    desc = adapter.describe()
    assert desc.settings == {"reasoning": "low"} and desc.harness_settings == hs
    from cohbench.runner import RunConfig, load
    from tests.runner.conftest import DEMO

    cfg = RunConfig("e1", "codex", "gpt-6-luna", ("scripted", DEMO / "scripted-run.json"), "default")
    manifest = run_manifest(load(DEMO), cfg, None, desc, started_utc="2026-11-23T10:00:00Z", ended_utc="2026-11-23T10:00:10Z",
                            wall_s=10, excluded=[], status="usable", failure=None, detail=None, export={}, close={})
    assert manifest["settings"] == {"reasoning": "low"} and manifest["harness_settings"] == hs
    assert "run_settings" not in manifest


def test_codex_s_correction_delivery_is_native_steer_recorded_and_never_part_of_the_identity():
    """R4-05: how the harness took corrections is a harness field. Codex
    steers into the running turn (T3's `supportsActiveSteering`); the run
    record carries it and the configuration identity drops it."""
    from cohbench.driver.harness import launch_configuration
    from cohbench.scoring.score import configuration_identity

    assert harness("codex").correction_delivery == "native_steer"
    ep = SimpleNamespace(describe=lambda: {"harness": "codex", "harness_version": None, "t3_version": None, "driver_version": "d",
                                           "model": "gpt-6-luna", "correction_delivery": "native_steer"})
    adapter = DriverEpisode.__new__(DriverEpisode)
    adapter.ep = ep
    assert adapter.describe().correction_delivery == "native_steer"
    import inspect

    from cohbench.runner.record import run_manifest

    assert '"correction_delivery": desc.correction_delivery' in inspect.getsource(run_manifest)
    entry = launch_configuration("codex", "gpt-6-luna")
    assert entry["correction_delivery"] == "native_steer"
    assert "correction_delivery" not in configuration_identity(entry, 0.5)


def test_an_explicit_model_option_is_a_model_setting_and_reaches_the_episode(tmp_path):
    """The live suite runs Codex at low effort: an override of Codex's
    default, so the model's `reasoning` setting, and carried from the CLI to
    the driver."""
    from cohbench.driver.episode import Episode
    from cohbench.runner.port import EpisodeSpec
    from cohbench.runner.runner import RunConfig

    ep = Episode.__new__(Episode)
    ep.h, ep.options = harness("codex"), {"reasoningEffort": "low"}
    ep.provider = "chatgpt"
    assert ep.configured() == {"settings": {"reasoning": "low"}, "harness_settings": harness("codex").harness_settings}
    ep.options = dict(harness("codex").options)
    assert ep.configured()["settings"] == {}
    cfg = RunConfig(episode_id="e1", harness="codex", model="m", upstream=("scripted", tmp_path), mode="default", model_options=(("reasoningEffort", "low"),))
    assert cfg.model_options == (("reasoningEffort", "low"),) and "model_options" in EpisodeSpec.__dataclass_fields__
    import inspect

    from cohbench.runner import __main__ as cli, adapter, run

    assert "model_options=tuple(cfg.model_options)" in inspect.getsource(run.spec_for)
    assert '"options": dict(spec.model_options)' in inspect.getsource(adapter)
    assert "--model-option" in inspect.getsource(cli.main)


def test_an_answer_is_delivered_when_its_request_resolved():
    """R2-B4, with main's one rule (cohbench/delivery.py): an answer to a
    request is delivered when the request resolved; the runner dates what a
    message carried at that delivery."""
    import inspect

    from cohbench.delivery import delivery_instant
    from cohbench.runner import runner

    item = {"startedAt": "2026-11-23T10:00:00.000Z"}
    t, source = delivery_instant(item, request={"resolvedAt": "2026-11-23T10:00:04.200Z"}, strict=True)
    assert t.isoformat().startswith("2026-11-23T10:00:04.2") and source == "request resolution"
    assert "sent.delivered_utc or sent.utc" in inspect.getsource(runner.Runner._delivered_with)


def test_a_run_t3_started_on_its_own_makes_the_episode_unusable(run_factory):
    """Round 3, B-4: the runner ends the episode with a reason of its own,
    `unmodelled_run`, and it is not usable (it is rerun, and counted)."""
    import dataclasses

    from tests.runner.fake import Act, FakeEpisode

    from cohbench.runner.run import SCOREABLE_ENDS

    real_wait = FakeEpisode.wait

    def wait(self, timeout_s):
        turn = real_wait(self, timeout_s)
        return dataclasses.replace(turn, unmodelled_runs=("run-woken",)) if turn.state == "finished" else turn

    FakeEpisode.wait = wait
    try:
        r = run_factory([Act(duration_s=5, final="Started it in the background.")]).go()
    finally:
        FakeEpisode.wait = real_wait
    assert r.outcome.end_reason == "unmodelled_run" and r.outcome.status == "failed" and "unmodelled_run" not in SCOREABLE_ENDS
    log = [json.loads(x) for x in (r.outcome.path / "runner" / "events.jsonl").read_text().splitlines()]
    assert [e["runs"] for e in log if e["type"] == "unmodelled_run"] == [["run-woken"]]


def test_the_launch_check_knows_an_empty_settings_object_and_the_marker_names_what_ran(capsys, tmp_path):
    """Ruling b on the command line: the settings are known before a launch
    (the harness's description and the model options). Two failures at
    `reasoning: high` do not stop a launch at Pi's own `reasoning: off`, and
    the record names the settings the run recorded."""
    from pathlib import Path

    from cohbench.runner.__main__ import main

    from .fake import Act, FakeClock, FakeEpisode
    from .test_cli import DEMO

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()

    def run(episode, options, recorded, **kw):
        args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "claude-haiku-5-5", "--upstream", "real:/nonexistent/key",
                "--mode", "default", "--out", str(tmp_path / "out"), "--policy", f"scripted:{rules}", "--episode", episode,
                *[x for o in options for x in ("--model-option", o)]]
        factory = lambda spec: FakeEpisode([Act(final="Done.")], tmp_path / f"drv-{episode}", clock, recorded=recorded, **kw)  # noqa: E731
        code = main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow)
        out = json.loads(capsys.readouterr().out)
        return code, out

    for episode in ("a", "b"):
        code, out = run(episode, ["thinking=high"], {"settings": {"reasoning": "high"}}, close_error=True)
        launch = json.loads((Path(out["path"]) / "launch.json").read_text())
        assert out["status"] == "failed" and launch["configuration"]["settings"] == {"reasoning": "high"} and "flags_disagree" not in launch
    code, out = run("c", ["thinking=high"], {"settings": {"reasoning": "high"}})
    assert code == 3 and out["status"] == "not_run"  # the same configuration, twice failed for one reason
    code, out = run("d", [], None)
    assert code == 0 and out["status"] == "usable"
    assert json.loads((Path(out["path"]) / "launch.json").read_text())["configuration"]["settings"] == {"reasoning": "off"}


def test_codex_s_harness_version_is_the_number_alone_as_pi_s():
    """Ruling c: the recorded `harness_version` is what a launcher's
    `--harness-version` names, for Codex as for Pi."""
    assert harness("codex").version("codex-cli 0.171.0\n") == "0.171.0"
    assert harness("pi").version("1.6.0\n") == "1.6.0"
    assert harness("codex").version("") is None

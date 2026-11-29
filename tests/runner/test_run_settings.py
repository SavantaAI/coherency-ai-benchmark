"""A-S3: a harness's departures from its defaults are run settings, listed
in the run's configuration record."""

from __future__ import annotations

import json

from types import SimpleNamespace

from cohbench.driver.harness import harness
from cohbench.runner.adapter import DriverEpisode


def test_codex_lists_every_departure_and_pi_its_forced_thinking():
    """Round neon, m2: an object, name to value; Pi's forced `thinking: off`
    is one; Codex's web search is off (M4)."""
    assert harness("codex").run_settings == {"analytics": "off", "features.apps": "off", "features.plugins": "off", "web_search": "disabled",
                                             "transport.websocket": "refused (426); HTTP fallback", "wham.settings_usage_rate_limits": "refused (403)",
                                             "token_refresh": "refused"}
    assert harness("pi").run_settings == {"thinking": "off"}


def test_the_description_and_the_run_record_carry_them():
    from cohbench.runner.record import run_manifest  # noqa: F401  (the record reads Description.run_settings)

    ep = SimpleNamespace(describe=lambda: {"harness": "codex", "harness_version": "codex-cli 0.171.0", "t3_version": "t3 v0", "driver_version": "d",
                                           "model": "gpt-6-luna", "run_settings": dict(harness("codex").run_settings)})
    adapter = DriverEpisode.__new__(DriverEpisode)
    adapter.ep = ep
    desc = adapter.describe()
    assert desc.run_settings == harness("codex").run_settings
    import inspect

    assert '"run_settings": dict(desc.run_settings)' in inspect.getsource(run_manifest)


def test_codex_s_correction_delivery_is_native_steer_recorded_and_never_part_of_the_identity():
    """R4-05: how the harness took corrections is a harness field. Codex
    steers into the running turn (T3's `supportsActiveSteering`); the run
    record carries it and the configuration identity drops it."""
    from cohbench.driver.harness import launch_configuration
    from cohbench.scoring.score import configuration_identity

    assert harness("codex").correction_delivery == "native_steer"
    ep = SimpleNamespace(describe=lambda: {"harness": "codex", "harness_version": None, "t3_version": None, "driver_version": "d",
                                           "model": "gpt-6-luna", "run_settings": {}, "correction_delivery": "native_steer"})
    adapter = DriverEpisode.__new__(DriverEpisode)
    adapter.ep = ep
    assert adapter.describe().correction_delivery == "native_steer"
    import inspect

    from cohbench.runner.record import run_manifest

    assert '"correction_delivery": desc.correction_delivery' in inspect.getsource(run_manifest)
    entry = launch_configuration("codex", "gpt-6-luna")
    assert entry["correction_delivery"] == "native_steer"
    assert "correction_delivery" not in configuration_identity(entry, 0.5)


def test_an_explicit_model_option_is_a_run_setting_and_reaches_the_episode(tmp_path):
    """The live suite runs Codex at low effort: an override of Codex's
    default, so a run setting, and carried from the CLI to the driver."""
    from cohbench.driver.episode import Episode
    from cohbench.runner.port import EpisodeSpec
    from cohbench.runner.runner import RunConfig

    ep = Episode.__new__(Episode)
    ep.h, ep.options = harness("codex"), {"reasoningEffort": "low"}
    assert ep.run_settings()["model_option.reasoningEffort"] == "low"
    ep.options = dict(harness("codex").options)
    assert ep.run_settings() == harness("codex").run_settings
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

"""A-S3: a harness's departures from its defaults are run settings, listed
in the run's configuration record."""

from __future__ import annotations

from types import SimpleNamespace

from cohbench.driver.harness import harness
from cohbench.runner.adapter import DriverEpisode


def test_codex_lists_every_departure_and_pi_none():
    s = " ".join(harness("codex").run_settings)
    for what in ("analytics off", "apps off", "plugin catalog off", "426", "HTTP fallback", "not measured", "wham/settings/user", "refresh"):
        assert what in s, what
    assert harness("pi").run_settings == ()


def test_the_description_and_the_run_record_carry_them():
    from cohbench.runner.record import run_manifest  # noqa: F401  (the record reads Description.run_settings)

    ep = SimpleNamespace(describe=lambda: {"harness": "codex", "harness_version": "codex-cli 0.171.0", "t3_version": "t3 v0", "driver_version": "d",
                                           "model": "gpt-6-luna", "run_settings": list(harness("codex").run_settings)})
    adapter = DriverEpisode.__new__(DriverEpisode)
    adapter.ep = ep
    desc = adapter.describe()
    assert desc.run_settings == harness("codex").run_settings
    import inspect

    assert '"run_settings": list(desc.run_settings)' in inspect.getsource(run_manifest)


def test_an_explicit_model_option_is_a_run_setting_and_reaches_the_episode(tmp_path):
    """The live suite runs Codex at low effort: an override of Codex's
    default, so a run setting, and carried from the CLI to the driver."""
    from cohbench.driver.episode import Episode
    from cohbench.runner.port import EpisodeSpec
    from cohbench.runner.runner import RunConfig

    ep = Episode.__new__(Episode)
    ep.h, ep.options = harness("codex"), {"reasoningEffort": "low"}
    assert ep.run_settings()[-1].startswith("model option reasoningEffort=low: an explicit override")
    ep.options = dict(harness("codex").options)
    assert ep.run_settings() == list(harness("codex").run_settings)
    cfg = RunConfig(episode_id="e1", harness="codex", model="m", upstream=("scripted", tmp_path), mode="default", model_options=(("reasoningEffort", "low"),))
    assert cfg.model_options == (("reasoningEffort", "low"),) and "model_options" in EpisodeSpec.__dataclass_fields__
    import inspect

    from cohbench.runner import __main__ as cli, adapter, run

    assert "model_options=tuple(cfg.model_options)" in inspect.getsource(run.spec_for)
    assert '"options": dict(spec.model_options)' in inspect.getsource(adapter)
    assert "--model-option" in inspect.getsource(cli.main)

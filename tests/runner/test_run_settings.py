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

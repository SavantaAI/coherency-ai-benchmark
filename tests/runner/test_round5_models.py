"""Round 5, 1.3: the children run the tested model, and the run manifest
says which models and reasoning settings the gateway saw."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.mark.parametrize(("effort", "tokens", "mismatch"), [("off", 16, False), ("off", 0, None), ("high", 16, None)])
def test_run_manifest_flags_reasoning_tokens_when_reasoning_was_off(effort, tokens, mismatch):
    from cohbench.runner.port import Description
    from cohbench.runner.record import run_manifest
    from cohbench.runner.runner import RunConfig
    from cohbench.runner import load
    from tests.runner.conftest import DEMO

    model = "glm-5.3-flash-uncensored"
    cfg = RunConfig("episode", "pi", model, ("scripted", Path("script.json")), "default")
    desc = Description("pi", None, None, None, model, settings={"reasoning": effort})
    got = run_manifest(load(DEMO), cfg, None, desc, started_utc="2026-11-23T10:00:00Z", ended_utc="2026-11-23T10:00:10Z",
                       wall_s=10, excluded=[], status="usable", failure=None, detail=None, export={}, close={},
                       observed={"reasoning_tokens_observed": tokens})
    if mismatch is None:
        assert "reasoning_setting_honoured" not in got
    else:
        assert got["reasoning_setting_honoured"] is mismatch


def test_codex_s_user_configuration_names_the_tested_model_and_effort():
    from cohbench.driver.harness import harness

    assert harness("codex").child_model_files("gpt-6.2-sol", {"reasoningEffort": "medium"}) == {
        "/home/node/.codex/config.toml": 'model = "gpt-6.2-sol"\nmodel_reasoning_effort = "medium"\n'}
    assert harness("codex").child_model_files("gpt-6-luna") == {"/home/node/.codex/config.toml": 'model = "gpt-6-luna"\n'}
    assert harness("pi").child_model_files("claude-haiku-5-5") == {}
    import inspect

    from cohbench.driver.episode import Episode

    assert "files.update(self.h.child_model_files(self.model, self.options))" in inspect.getsource(Episode._prepare)
    assert "text_files += tuple(self.h.child_model_files(self.model, self.options))" in inspect.getsource(Episode.open)


def test_the_gateway_records_the_reasoning_a_call_asked_for():
    from gateway.usage import declared_reasoning

    assert declared_reasoning({"model": "m", "reasoning": {"effort": "medium", "summary": "auto"}, "input": []}) == "medium"
    assert declared_reasoning({"model": "m", "messages": [], "reasoning_effort": "high"}) == "high"
    assert declared_reasoning({"model": "m", "messages": [], "reasoning_effort": "none"}) == "off"
    assert declared_reasoning({"model": "m", "messages": []}) == "off"
    assert declared_reasoning({"model": "m", "messages": [], "thinking": {"type": "enabled", "budget_tokens": 1024}}) == "enabled"
    assert declared_reasoning({"model": "m", "input": []}) is None


def test_the_run_manifest_counts_the_models_and_reasoning_observed_and_names_another_model(tmp_path):
    from cohbench.runner.record import observed_models

    (tmp_path / "gateway").mkdir()
    call = {"method": "POST", "route_path": "/backend-api/codex/responses", "usage_format": "openai"}
    rows = [{**call, "model": "gpt-6.2-sol", "response_model": "gpt-6.2-sol", "reasoning": "medium"},
            {**call, "model": "gpt-6.2-sol", "response_model": "gpt-6.2-sol", "reasoning": "medium"},
            {**call, "model": "gpt-5.6-sol", "reasoning": "low"},
            {"method": "GET", "route_path": "/backend-api/wham/accounts/check", "usage_format": "openai", "model": None}]
    (tmp_path / "gateway" / "requests.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    got = observed_models(tmp_path, "gpt-6.2-sol")
    assert got == {"models_observed": {"gpt-5.6-sol": 1, "gpt-6.2-sol": 2}, "response_models_observed": {"gpt-6.2-sol": 2},
                   "reasoning_observed": {"low": 1, "medium": 2}, "other_models": ["gpt-5.6-sol"],
                   "backends_observed": [], "cache_split_unknown_calls": 0, "reasoning_tokens_observed": 0}
    assert observed_models(tmp_path / "none", "m")["models_observed"] == {}
    import inspect

    from cohbench.runner import run

    assert 'observed=record.observed_models(d.path("export"), cfg.model)' in inspect.getsource(run)


def test_round5_2_6_a_given_model_option_is_merged_over_the_harness_s_defaults():
    """Neon: any `--model-option` replaced Pi's options wholesale, silently dropping its forced
    `thinking=off`."""
    from cohbench.driver.episode import Episode
    from cohbench.driver.harness import harness, model_settings

    assert model_settings("pi", {"other": "x"}) == {"reasoning": "off", "other": "x"}
    assert model_settings("pi", {"thinking": "high"}) == {"reasoning": "high"}
    sel = harness("pi").model_selection("claude-haiku-5-5", {"other": "x"})
    assert {"id": "thinking", "value": "off"} in sel["options"]
    import inspect

    assert "self.options = {**self.h.options, **(options or {})}" in inspect.getsource(Episode.__init__)


def test_round5_2_7_the_driver_version_covers_the_gateway_the_images_and_delivery(tmp_path, monkeypatch):
    """Neon: the hash covered only cohbench/driver and cohbench/env, so a change to the gateway, its
    configuration or a Dockerfile left the version as it was."""
    import shutil
    from pathlib import Path

    import cohbench.driver as drv

    repo = Path(drv.__file__).resolve().parents[2]
    copy = tmp_path / "repo"
    for rel in ("cohbench/driver", "cohbench/env", "gateway", "docker"):
        shutil.copytree(repo / rel, copy / rel, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(repo / "cohbench" / "delivery.py", copy / "cohbench" / "delivery.py")
    monkeypatch.setattr(drv, "__file__", str(copy / "cohbench" / "driver" / "__init__.py"))
    base = drv.driver_version()
    for rel in ("gateway/proxy.py", "gateway/config.json", "docker/codex/config.toml", "cohbench/delivery.py"):
        f = copy / rel
        old = f.read_bytes()
        f.write_bytes(old + b"\n")
        assert drv.driver_version() != base, rel
        f.write_bytes(old)
    assert drv.driver_version() == base
    import inspect

    from cohbench.driver import export

    assert '"driver_version": driver_version(), **ep.configured()' in inspect.getsource(export)


def test_run_observes_backends_reasoning_tokens_and_different_response_models(tmp_path):
    from cohbench.runner.record import observed_models

    gateway = tmp_path / "gateway"
    gateway.mkdir()
    row = {"method": "POST", "route_path": "/v1/chat/completions", "usage_format": "openai", "model": "tested",
           "response_model": "served", "response_provider": "experiential_cloud", "system_fingerprint": "fp_a",
           "reasoning": "off", "reasoning_tokens": 16, "cache_split_unknown": True}
    (gateway / "requests.jsonl").write_text(json.dumps(row) + "\n")
    got = observed_models(tmp_path, "tested")
    assert got["other_models"] == ["served"]
    assert got["backends_observed"] == [{"provider": "experiential_cloud", "system_fingerprint": "fp_a", "calls": 1}]
    assert got["reasoning_tokens_observed"] == 16 and got["cache_split_unknown_calls"] == 1

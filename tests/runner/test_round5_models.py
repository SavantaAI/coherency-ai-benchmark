"""Round 5, 1.3: the children run the tested model, and the run manifest
says which models and reasoning settings the gateway saw."""

from __future__ import annotations

import json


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
                   "reasoning_observed": {"low": 1, "medium": 2}, "other_models": ["gpt-5.6-sol"]}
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

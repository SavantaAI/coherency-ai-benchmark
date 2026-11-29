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

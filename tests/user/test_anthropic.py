"""The Messages protocol (Anthropic) in the shared closed-choice client, with
the shipped Haiku classifier config pointed at a local recording server. No
test calls the real endpoint."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

import pytest

from cohbench.errors import DeadlineExceeded, EndpointError, Unjudgeable
from cohbench.ledger import Ledger
from cohbench.runner.policy import policy_factory
from cohbench.user import config as C
from cohbench.user.api import Client, ServedMismatch
from cohbench.user.kind import register

from .anthropic_fake import error, message, replies
from .wire import Recorder

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "cohbench" / "user" / "configs" / "anthropic-claude-haiku-5.5.json"
KEY = "sk-ant-test-0123456789abcdef"
MESSAGES = [
    {"role": "system", "content": "You answer closed questions."},
    {"role": "user", "content": "First question?"},
    {"role": "assistant", "content": "{\"choice\": \"A\"}"},
    {"role": "user", "content": "Second question?"},
]
KEYS = ["A", "B", "C"]


def doc(base_url="https://api.anthropic.com/v1"):
    d = json.loads(SHIPPED.read_text())
    d["endpoint"]["base_url"] = base_url
    return d


class Sleeps(list):
    def __call__(self, s):
        self.append(s)


def client(server, *, ledger=None, limits=None):
    d = doc(server.base_url)
    d["limits"].update(limits or {})
    sleeps = Sleeps()
    return Client(C.parse(d), KEY, sleep=sleeps, ledger=ledger), sleeps


def head_and_body(raw: bytes):
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return lines[0], headers, json.loads(body)


def test_shipped_config_loads_and_pins_the_model_effort_and_version():
    cfg = C.load(SHIPPED)
    e = cfg.endpoint
    assert e["protocol"] == "anthropic" and e["model"] == e["expect"]["model"] == "claude-haiku-5-5"
    assert e["effort"] == "high" and e["api_version"] == "2023-06-01"
    assert cfg.sampling["temperature"] is None and cfg.sampling["seed"] is None


def test_request_shape():
    with Recorder(replies(message("B"))) as server:
        c, _ = client(server)
        got = c.choose(MESSAGES, KEYS, c.clock() + 10)
        assert got["choice"] == "B"
        line, headers, body = head_and_body(server.requests[0])
    assert line == "POST /v1/messages HTTP/1.1"
    assert headers["x-api-key"] == KEY
    assert headers["anthropic-version"] == "2023-06-01"
    assert headers["content-type"] == "application/json"
    assert "authorization" not in headers
    assert body == {
        "model": "claude-haiku-5-5",
        "max_tokens": 8192,
        "system": "You answer closed questions.",
        "messages": MESSAGES[1:],
        "thinking": {"type": "adaptive"},
        "output_config": {
            "effort": "high",
            "format": {"type": "json_schema", "schema": {
                "type": "object", "properties": {"choice": {"type": "string", "enum": KEYS}},
                "required": ["choice"], "additionalProperties": False}},
        },
        "stream": False,
    }
    for absent in ("temperature", "top_p", "top_k", "seed", "response_format", "provider"):
        assert absent not in body


def test_a_system_message_after_the_first_is_refused_before_sending():
    with Recorder(replies(message("B"))) as server:
        c, _ = client(server)
        with pytest.raises(EndpointError, match="system"):
            c.choose(MESSAGES + [{"role": "system", "content": "late"}], KEYS, c.clock() + 10)
        assert server.requests == []


def test_text_block_is_read_past_thinking_blocks_and_usage_counts_thinking():
    answer = message("C")
    answer["content"] = [{"type": "thinking", "thinking": "", "signature": "x"},
                         {"type": "redacted_thinking", "data": "y"},
                         {"type": "thinking", "thinking": "summary", "signature": "z"}] + answer["content"][1:]
    with Recorder(replies(answer)) as server:
        c, _ = client(server)
        got = c.choose(MESSAGES, KEYS, c.clock() + 10)
    assert got["choice"] == "C" and got["attempts"] == 1
    assert got["usage"] == {"input_tokens": 120, "output_tokens": 57, "cache_creation_input_tokens": 0,
                            "cache_read_input_tokens": 30, "thinking_tokens": 46}
    assert got["served"]["model"] == "claude-haiku-5-5" and got["served"]["provider"] == "anthropic"


@pytest.mark.parametrize("answer,match", [
    (message(None, stop_reason="refusal", stop_details={"type": "refusal", "category": "cyber", "explanation": "no"}),
     "refus"),
    (message(None, stop_reason="max_tokens"), "max_tokens"),
    (message("B", stop_reason="max_tokens"), "max_tokens"),
    (message("B", stop_reason="pause_turn"), "pause_turn"),
    (message(None), "no answer text"),
    (message("B", content=[{"type": "text", "text": "{\"choice\": \"A\"}"}, {"type": "text", "text": "{\"choice\": \"B\"}"}]),
     "one text block"),
    (message("B", content=[{"type": "tool_use", "id": "t", "name": "x", "input": {}}]), "no answer text"),
    (message("maybe"), "outside the options"),
])
def test_unusable_answers_are_unjudgeable_and_not_retried(answer, match, tmp_path):
    ledger = Ledger(tmp_path / "calls.jsonl", 10)
    with Recorder(replies(answer)) as server:
        c, _ = client(server, ledger=ledger)
        with pytest.raises(Unjudgeable, match=match):
            c.choose(MESSAGES, KEYS, c.clock() + 10)
        c.flush()
        assert len(server.requests) == 1
    rows = [json.loads(x) for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    finish = [r for r in rows if r.get("event") == "finish"]
    assert [r["outcome"] for r in finish] == ["invalid_response"]


def test_refusal_names_its_category():
    answer = message(None, stop_reason="refusal", stop_details={"type": "refusal", "category": "frontier_llm", "explanation": "x"})
    with Recorder(replies(answer)) as server:
        c, _ = client(server)
        with pytest.raises(Unjudgeable, match="frontier_llm"):
            c.choose(MESSAGES, KEYS, c.clock() + 10)


def test_an_error_object_in_a_200_is_refused():
    with Recorder(replies(error("api_error"))) as server:
        c, _ = client(server)
        with pytest.raises(EndpointError, match="not one message"):
            c.choose(MESSAGES, KEYS, c.clock() + 10)


def test_429_waits_for_retry_after_then_retries_the_same_bytes():
    with Recorder(replies((429, {"retry-after": "3"}, error("rate_limit_error")), message("A"))) as server:
        c, sleeps = client(server)
        got = c.choose(MESSAGES, KEYS, c.clock() + 20)
        assert got["choice"] == "A" and got["attempts"] == 2
        assert sleeps == [3.0]
        assert server.requests[0] == server.requests[1]


def test_429_whose_retry_after_passes_the_deadline_is_not_retried():
    with Recorder(replies((429, {"retry-after": "60"}, error("rate_limit_error")), message("A"))) as server:
        c, sleeps = client(server)
        with pytest.raises(EndpointError, match=r"HTTP 429 \(rate limited, retry-after 60 s\) after 1 attempt"):
            c.choose(MESSAGES, KEYS, c.clock() + 20)
        assert sleeps == [] and len(server.requests) == 1


def test_429_without_retry_after_uses_the_configured_backoff():
    with Recorder(replies((429, {}, error("rate_limit_error")), message("A"))) as server:
        c, sleeps = client(server)
        assert c.choose(MESSAGES, KEYS, c.clock() + 20)["attempts"] == 2
        assert sleeps == [0.5]


def test_529_is_retried_once_then_reported_as_overloaded():
    with Recorder(replies((529, {}, error("overloaded_error")))) as server:
        c, sleeps = client(server)
        with pytest.raises(EndpointError, match=r"HTTP 529 \(overloaded\) after 2 attempts"):
            c.choose(MESSAGES, KEYS, c.clock() + 20)
        assert len(server.requests) == 2 and sleeps == [0.5]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413])
def test_400_class_errors_are_final(status):
    with Recorder(replies((status, {}, error("invalid_request_error")), message("A"))) as server:
        c, sleeps = client(server)
        with pytest.raises(EndpointError, match=f"HTTP {status}"):
            c.choose(MESSAGES, KEYS, c.clock() + 20)
        assert len(server.requests) == 1 and sleeps == []


def test_x_should_retry_false_makes_a_server_error_final():
    with Recorder(replies((500, {"x-should-retry": "false"}, error("api_error")), message("A"))) as server:
        c, _ = client(server)
        with pytest.raises(EndpointError, match="HTTP 500"):
            c.choose(MESSAGES, KEYS, c.clock() + 20)
        assert len(server.requests) == 1


def test_a_wrong_answering_model_is_refused():
    with Recorder(replies(message("A", model="claude-sonnet-5-5"))) as server:
        c, _ = client(server)
        with pytest.raises(ServedMismatch, match="claude-sonnet-5-5"):
            c.choose(MESSAGES, KEYS, c.clock() + 20)


def test_the_key_is_absent_from_every_record_error_and_log(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    echo = error("authentication_error", f"bad key {KEY}")
    ledger = Ledger(tmp_path / "calls.jsonl", 20)
    seen = []
    cases = [
        (500, {}, echo), (401, {}, echo), (200, {}, f"<html>{KEY}</html>".encode()),
        (200, {}, message(KEY)), (200, {}, message("A", model=KEY)),
        (200, {}, message(None, stop_reason=KEY)),
        (200, {}, message(None, stop_reason="refusal", stop_details={"type": "refusal", "category": KEY, "explanation": KEY})),
        (429, {"retry-after": KEY}, echo),
    ]
    for case in cases:
        with Recorder(replies(case)) as server:
            c, _ = client(server, ledger=ledger, limits={"retries": 0})
            with pytest.raises(EndpointError) as info:
                c.choose(MESSAGES, KEYS, c.clock() + 20)
            c.flush()
            seen.append(str(info.value))
    with Recorder(replies(message("A", usage={**message()["usage"], "service_tier": KEY}))) as server:
        c, _ = client(server, ledger=ledger)
        good = c.choose(MESSAGES, KEYS, c.clock() + 20)
        c.flush()
    seen.append(json.dumps(good))
    seen.append((tmp_path / "calls.jsonl").read_text())
    seen.append(caplog.text)
    seen.append(repr(c))
    for text in seen:
        assert KEY not in text


def test_config_refuses_sampling_the_provider_does_not_take():
    for change in ({"temperature": 0}, {"seed": 20261122}, {"temperature": 1}):
        d = doc()
        d["sampling"].update(change)
        with pytest.raises(C.ConfigError, match="sampling"):
            C.parse(d)


@pytest.mark.parametrize("field,value", [
    ("effort", None), ("effort", "extreme"), ("api_version", None), ("provider", {"order": ["x"], "allow_fallbacks": False}),
    ("extra_body", {"temperature": 0}),
])
def test_config_refuses_a_bad_messages_endpoint(field, value):
    d = doc()
    if value is None:
        del d["endpoint"][field]
    else:
        d["endpoint"][field] = value
    with pytest.raises(C.ConfigError):
        C.parse(d)


def test_config_refuses_another_provider_name():
    d = doc()
    d["endpoint"]["expect"]["provider"] = "openrouter"
    with pytest.raises(C.ConfigError, match="anthropic"):
        C.parse(d)


def test_openai_configs_refuse_the_messages_only_fields():
    d = json.loads((ROOT / "cohbench/user/configs/explabs-kimi-k3.1-pro.json").read_text())
    d["endpoint"]["effort"] = "high"
    with pytest.raises(C.ConfigError):
        C.parse(d)
    d = json.loads((ROOT / "cohbench/user/configs/explabs-kimi-k3.1-pro.json").read_text())
    d["sampling"]["temperature"] = None
    with pytest.raises(C.ConfigError):
        C.parse(d)


@pytest.mark.parametrize("tested", ["claude-haiku-5-5", "anthropic/claude-haiku-5-5"])
def test_launcher_refuses_a_run_whose_model_is_the_haiku_classifier(tested):
    register()
    with pytest.raises(ValueError, match="matches classifier model 'claude-haiku-5-5'"):
        policy_factory("classifier", SHIPPED, tested_model=tested)
    policy_factory("classifier", SHIPPED, tested_model="claude-sonnet-5-5")

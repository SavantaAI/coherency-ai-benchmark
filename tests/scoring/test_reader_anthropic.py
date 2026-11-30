"""The Explanation reader on Anthropic's Messages protocol (Claude Haiku 5.5),
through a local recording server or an injected transport. No test calls the
real endpoint."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from cohbench.scoring import calibration as CAL
from cohbench.scoring import reader as R
from cohbench.scoring.report import ReportError, check_inputs
from tests.user.anthropic_fake import error, message, replies
from tests.user.wire import Recorder

from .build import OPTIONS

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "cohbench" / "scoring" / "configs" / "anthropic-claude-haiku-5.5.json"
KEY = "sk-ant-reader-0123456789abcdef"


def raw(base_url=None):
    d = json.loads(SHIPPED.read_text())
    if base_url:
        d["endpoint"]["base_url"] = base_url
    return d


def test_shipped_config_loads():
    cfg = R.load_config(SHIPPED)
    assert cfg.orders == (6, 0)
    assert R.make(cfg).describe() == {"kind": "hosted", "model": "claude-haiku-5-5", "provider": "anthropic",
                                      "config_sha256": cfg.digest, "prompt_version": R.PROMPT_VERSION}


def test_request_shape_and_answer_through_a_local_server():
    with Recorder(replies(message("D"))) as server:
        rd = R.make(R.parse_config(raw(server.base_url)), key=KEY)
        assert rd.choose("Why?", "The cache was cold.", OPTIONS) == 3
        head, _, body = server.requests[0].partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    headers = {k.strip().lower(): v.strip() for k, _, v in (x.partition(":") for x in lines[1:])}
    assert lines[0] == "POST /v1/messages HTTP/1.1"
    assert headers["x-api-key"] == KEY and headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in headers
    b = json.loads(body)
    assert b["model"] == "claude-haiku-5-5" and b["max_tokens"] == 8192
    assert b["system"] == R.SYSTEM
    assert b["messages"] == [{"role": "user", "content": R.user_message("Why?", "The cache was cold.", OPTIONS)}]
    assert b["thinking"] == {"type": "adaptive"}
    assert b["output_config"]["effort"] == "high"
    assert b["output_config"]["format"]["schema"]["properties"]["choice"]["enum"] == list("ABCDEF")
    for absent in ("temperature", "seed", "top_p", "top_k", "response_format", "provider", "reasoning_effort"):
        assert absent not in b
    assert rd.last["usage"]["thinking_tokens"] == 46 and rd.last["served"]["model"] == "claude-haiku-5-5"


def test_injected_transport_gets_the_messages_headers():
    seen = []

    def transport(host, port, https, path, body, headers, timeout):
        seen.append((path, headers))
        return 200, json.dumps(message("A")).encode()

    rd = R.make(R.load_config(SHIPPED), key=KEY, transport=transport)
    assert rd.choose("Why?", "text", OPTIONS) == 0
    path, headers = seen[0]
    assert path == "/v1/messages"
    assert headers["x-api-key"] == KEY and headers["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in headers


@pytest.mark.parametrize("answer", [
    message(None, stop_reason="refusal", stop_details={"type": "refusal", "category": "general_harms", "explanation": "x"}),
    message(None, stop_reason="max_tokens"),
    message("A", model="claude-opus-5-5"),
])
def test_unusable_answers_are_reader_errors_without_the_key(answer):
    with Recorder(replies(answer)) as server:
        rd = R.make(R.parse_config(raw(server.base_url)), key=KEY)
        with pytest.raises(R.ReaderError) as info:
            rd.choose("Why?", "text", OPTIONS)
        assert len(server.requests) == 1
    assert KEY not in str(info.value)


def test_529_then_answer_is_retried_once():
    with Recorder(replies((529, {}, error("overloaded_error")), message("B"))) as server:
        rd = R.make(R.parse_config(raw(server.base_url)), key=KEY)
        rd.client.sleep = lambda s: None
        assert rd.choose("Why?", "text", OPTIONS) == 1
        assert rd.last["attempts"] == 2 and server.requests[0] == server.requests[1]


@pytest.mark.parametrize("change", [
    {"sampling": {"temperature": 0, "seed": None, "max_tokens": 8192}},
    {"sampling": {"temperature": None, "seed": 1, "max_tokens": 8192}},
    {"sampling": {"temperature": None, "seed": None, "max_tokens": 0}},
    {"expect": {"model": "claude-haiku-5-5", "provider": "openrouter"}},
])
def test_config_refuses_what_the_messages_protocol_cannot_honour(change):
    d = raw()
    d.update(copy.deepcopy(change))
    with pytest.raises(R.ReaderError):
        R.parse_config(d)


@pytest.mark.parametrize("field,value", [("effort", "extreme"), ("effort", None), ("api_version", None),
                                         ("extra_body", {"reasoning_effort": "none"}),
                                         ("provider", {"order": ["x"], "allow_fallbacks": False})])
def test_config_refuses_a_bad_messages_endpoint(field, value):
    d = raw()
    if value is None:
        del d["endpoint"][field]
    else:
        d["endpoint"][field] = value
    with pytest.raises(R.ReaderError):
        R.parse_config(d)


def test_kimi_config_refuses_the_messages_only_fields():
    d = json.loads((ROOT / "cohbench/scoring/configs/explabs-kimi-k3.1-pro.json").read_text())
    d["endpoint"]["effort"] = "high"
    with pytest.raises(R.ReaderError):
        R.parse_config(d)


@pytest.mark.parametrize("tested", ["claude-haiku-5-5", "anthropic/claude-haiku-5-5"])
def test_report_refuses_a_run_whose_model_is_the_haiku_reader(tested):
    reader = R.make(R.load_config(SHIPPED)).describe()
    score = {"episode": "e1", "family": "explanation", "grouping": {"control": False}, "rerun_required": True,
             "task": {"sha256": "t", "instance": {}}, "reader": reader}
    with pytest.raises(ReportError, match="matches reader model 'claude-haiku-5-5'"):
        check_inputs([score], {"e1": {"model": tested}}, False)
    assert check_inputs([score], {"e1": {"model": "claude-sonnet-5-5"}}, False) == reader


def test_calibration_names_its_records_after_the_haiku_model():
    cfg = R.load_config(SHIPPED)
    assert CAL.output_name(cfg, "calibration") == f"claude-haiku-5-5.{cfg.digest}.calibration.json"


@pytest.mark.parametrize("effort", ["low", "medium"])
def test_effort_configs_differ_from_the_shipped_one_only_in_effort(effort):
    other = json.loads((SHIPPED.parent / f"anthropic-claude-haiku-5.5-{effort}.json").read_text())
    base = raw()
    assert other["endpoint"].pop("effort") == effort and base["endpoint"].pop("effort") == "high"
    assert other == base
    assert R.load_config(SHIPPED.parent / f"anthropic-claude-haiku-5.5-{effort}.json").raw["endpoint"]["effort"] == effort

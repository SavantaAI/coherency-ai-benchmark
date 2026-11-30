"""A live fault (2026-11-30): a model at its limit on the subscription
answered every call with this 429, the gateway recorded no
`account_problem` (the body says a rate limit, not the account's usage),
and the driver's failed-turn rule did not see it. The gateway now records
what kind of error the provider answered with, so the driver can tell an
account's usage limit from a provider's rate limit."""

from __future__ import annotations

import json
from pathlib import Path

from .test_claim_projection import _client, gw  # noqa: F401  (the chatgpt gateway fixture)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "chatgpt-429-turn-rate-limit.json").read_text())


def _replay(handler, seen):
    handler.send_response_only(FIXTURE["status"])
    for name, value in FIXTURE["headers"]:
        handler.send_header(name, value)
    body = FIXTURE["body"].encode()
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def test_the_provider_s_429_is_relayed_and_its_error_kind_recorded_without_an_account_problem(gw, upstream):  # noqa: F811
    upstream.behavior = _replay
    resp, data = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers=_client())
    assert resp.status == 429 and json.loads(data)["error"]["code"] == "turn_rate_limit_exceeded"
    line = gw.log_lines(1)[-1]
    assert "account_problem" not in line or line["account_problem"] is None  # a rate limit, not the account's usage
    assert line["upstream_error_type"] == "rate_limit_error" and line["upstream_error_code"] == "turn_rate_limit_exceeded"
    assert line["retry_after_s"] == 414


def test_an_error_kind_is_recorded_only_as_a_closed_word():
    from gateway.credentials import error_kind

    assert error_kind(429, FIXTURE["body"].encode()) == ("rate_limit_error", "turn_rate_limit_exceeded")
    assert error_kind(429, b'{"error":{"type":"has spaces and an id 4f1c","code":"x"}}') == (None, "x")
    assert error_kind(200, FIXTURE["body"].encode()) == (None, None) and error_kind(503, b"not json") == (None, None)

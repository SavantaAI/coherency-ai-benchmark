"""Round 5, 1.1: the live fault. ChatGPT's response stream names the owner's
user id (`chatgpt_user_id`); the screen withheld every response. The gateway
now gives the client the placeholder login's value for that claim, taken
from the client's own bearer token, and screens what is left."""

from __future__ import annotations

import json
import time

import pytest

from gateway.config import load_config
from gateway.proxy import GatewayServer

from .conftest import ANY, Gateway
from .test_subscription import _all_written, _start, fake_jwt

OWNER_USER = "user-OwnerZ81LmX0pAq7"
OWNER_ACCOUNT = "4f1c2a9e-made-up0-acct-0123456789ab"
PLACEHOLDER_USER = "user-Plc5kd02HsQ1mR9x"
PLACEHOLDER_ACCOUNT = "9d0e8f7a-6b5c-4d3e-8f1a-2b3c4d5e6f70"


# One expiry for the whole module: a token built in a fixture and the same token rebuilt in a test a second
# later must be the same token.
EXP = int(time.time()) + 86400


def _auth(user, account):
    return {"exp": EXP, "https://api.openai.com/auth": {"chatgpt_account_id": account, "chatgpt_user_id": user,
                                                                            "chatgpt_plan_type": "plus"}}


@pytest.fixture
def gw(tmp_path, upstream):
    started = []
    tokens = {"access_token": fake_jwt(_auth(OWNER_USER, OWNER_ACCOUNT)), "account_id": OWNER_ACCOUNT, "refresh_token": "rt_" + "q" * 40,
              "id_token": fake_jwt({"email": "owner@example.invalid", "exp": EXP})}
    (tmp_path / "chatgpt_auth").write_text(json.dumps({"auth_mode": "chatgpt", "tokens": tokens}))
    cfg = {"listen": {"host": "127.0.0.1", "port": 0, "prefix_routes": True}, "log_dir": str(tmp_path / "logs"), "store_bodies": True,
           "insecure_allow_http_upstream": True,
           "routes": [{"name": "chatgpt", "prefix": "/chatgpt", "upstream": upstream.url,
                       "credential": {"kind": "chatgpt_auth", "auth_file": str(tmp_path / "chatgpt_auth")}, "usage": "openai", "allow": ANY}]}
    (tmp_path / "gateway.json").write_text(json.dumps(cfg))
    server = GatewayServer(load_config(tmp_path / "gateway.json", env={}))
    _start(server, started)
    yield Gateway(server, tmp_path / "logs")
    for s in started:
        s.shutdown()
        s.server_close()


def _stream(events):
    def behave(handler, seen):
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        for ev in events:
            handler.chunk(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
        handler.end_chunked()
    return behave


EVENTS = [{"type": "response.created", "response": {"id": "resp_1", "model": "m1", "user": OWNER_USER}},
          {"type": "response.output_text.delta", "delta": "hi"},
          {"type": "response.completed", "response": {"id": "resp_1", "model": "m1", "usage": {"input_tokens": 12, "input_tokens_details": {"cached_tokens": 4},
                                                                                            "output_tokens": 3}}}]


def _cut(gw, headers):
    import http.client

    try:
        gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers=headers)
    except http.client.IncompleteRead:
        pass  # the gateway cut the stream: what the client sees


def _client(user=PLACEHOLDER_USER):
    return {"Authorization": "Bearer " + fake_jwt(_auth(user, PLACEHOLDER_ACCOUNT)), "ChatGPT-Account-Id": PLACEHOLDER_ACCOUNT,
            "Content-Type": "application/json", "Accept": "text/event-stream"}


def test_the_owner_s_user_id_in_a_stream_reaches_the_client_as_the_placeholder_s(gw, upstream):
    upstream.behavior = _stream(EVENTS)
    resp, data = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers=_client())
    assert resp.status == 200 and data.count(b"data: ") == 3
    assert OWNER_USER.encode() not in data and PLACEHOLDER_USER.encode() in data
    line = gw.log_lines(1)[-1]
    assert line.get("gateway_error") is None and line["claims_projected"] == ["chatgpt_user_id"] and line["usage_status"] == "complete"
    assert OWNER_USER.encode() not in _all_written(gw.log_dir)  # nor in any stored file


def test_a_claim_the_placeholder_lacks_and_a_token_segment_are_still_cut(gw, upstream):
    no_user = {"Authorization": "Bearer " + fake_jwt({"exp": EXP}), "Content-Type": "application/json", "Accept": "text/event-stream"}
    upstream.behavior = _stream(EVENTS)
    _cut(gw, no_user)
    line = gw.log_lines(1)[-1]
    assert line["gateway_error"] == "credential_in_response" and line["screen_match"] == ["chatgpt:claim:chatgpt_user_id"]
    owner_payload = fake_jwt(_auth(OWNER_USER, OWNER_ACCOUNT)).split(".")[1]
    upstream.behavior = _stream([{"type": "response.created", "response": {"id": "resp_2", "note": owner_payload}}])
    _cut(gw, _client())
    line = gw.log_lines(2, timeout=30)[1]
    assert line["gateway_error"] == "credential_in_response" and line["screen_match"] == ["chatgpt:segment:access_token.payload"]


def test_round5_1_2_an_account_limit_in_a_response_failed_event_or_an_event_stream_429_is_recorded():
    from gateway.credentials import account_problem_event

    failed = json.dumps({"type": "response.failed", "response": {"id": "r", "error": {"code": "usage_limit_reached", "message": "x"}}}).encode()
    assert account_problem_event(200, failed) == "usage_limit_reached"
    err = json.dumps({"type": "error", "error": {"type": "usage_not_included"}}).encode()
    assert account_problem_event(429, err) == "usage_not_included"
    assert account_problem_event(200, json.dumps({"type": "response.output_text.delta", "delta": "usage_limit_reached"}).encode()) is None


def test_round5_1_2_a_stream_ending_in_the_limit_is_recorded_on_its_call(gw, upstream):
    upstream.behavior = _stream([EVENTS[0], {"type": "response.failed", "response": {"id": "resp_1", "error": {"code": "usage_limit_reached"}}}])
    gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers=_client())
    line = gw.log_lines(1)[-1]
    assert line["account_problem"] == "usage_limit_reached"


def test_round5_2_2_a_model_call_the_gateway_cannot_decode_is_refused_not_forwarded(gw, upstream):
    seen = []

    def behave(handler, got):
        seen.append(1)
        handler.send_response_only(200)
        handler.end_headers()

    upstream.behavior = behave
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b"\x28\xb5\x2f\xfd not decodable",
                         headers={**_client(), "Content-Encoding": "br, zstd"})
    line = gw.log_lines(1)[-1]
    assert resp.status == 400 and line["gateway_error"] == "request_not_inspectable" and line["server_tools_unchecked"] is True and not seen
    from cohbench.driver.gateway_log import GATEWAY_REFUSALS

    assert "request_not_inspectable" in GATEWAY_REFUSALS


def test_round5_2_2_server_tool_use_is_read_on_every_row_whatever_its_status():
    from gateway.summary import episode

    call = {"method": "POST", "upstream_path": "/v1/messages", "route_path": "/v1/messages", "usage_format": "anthropic", "time": "t"}
    assert episode([{**call, "status": 200, "usage_status": "complete"}])["server_tool_use"] is False
    assert episode([{**call, "status": 500, "server_tool_use": True}])["server_tool_use"] is True


def test_round5_2_8_an_error_the_client_stopped_reading_is_an_error_not_a_cancelled_call():
    from gateway.summary import outcome

    base = {"credential_kind": "chatgpt_auth", "closed_by": "client", "upstream_sent": True, "method": "POST"}
    assert outcome({**base, "status": 200}) == "cancelled"
    assert outcome({**base, "status": 503}) == "5xx" and outcome({**base, "status": 429}) == "4xx"
    assert outcome({**base, "status": 502, "upstream_status": 500}) == "5xx"


def test_round5_2_8_the_leaf_lifetime_has_one_value():
    import inspect

    from gateway import tls
    from gateway.config import DEFAULT_CONFIG_PATH, Config

    shipped = json.loads(DEFAULT_CONFIG_PATH.read_text())["transparent"]["cert_days"]
    assert shipped == Config.__dataclass_fields__["cert_days"].default == inspect.signature(tls.generate).parameters["days"].default == 397

"""A-B1, A-B2: what the gateway really writes when a subscription login is
spent, and how the driver reads it. The driver's reading (cohbench/driver/
turns.py) is run on the gateway's own log."""

from __future__ import annotations

import datetime as dt
import json
import time

from cohbench.driver import turns

from .conftest import ANTHROPIC_KEY
from .test_subscription import CLIENT, REAL_ACCOUNT, chatgpt_factory  # noqa: F401  (fixture)


def _run():
    now = dt.datetime.now(dt.timezone.utc)
    iso = lambda t: t.isoformat(timespec="milliseconds").replace("+00:00", "Z")  # noqa: E731
    return {"id": "run:1", "status": "failed", "startedAt": iso(now - dt.timedelta(seconds=60)), "completedAt": iso(now + dt.timedelta(seconds=60))}


def test_an_expired_login_is_fatal_without_a_stored_body(chatgpt_factory, upstream):  # noqa: F811
    gw, _ = chatgpt_factory(exp=time.time() - 5)
    gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","input":[]}', headers=CLIENT)
    (line,) = gw.log_lines(1)
    assert line["credential_problem"] == "expired" and line["credential_kind"] == "chatgpt_auth"
    assert not (gw.log_dir / "bodies" / f"{line['id']}.request").exists()  # refused before the body store
    got = turns.refusal(gw.log_dir, _run(), [], ["some message"])
    assert got["refused"] and got["credential"]


def test_a_rejected_account_lookup_alone_is_fatal(chatgpt_factory, upstream):  # noqa: F811
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(401, json.dumps({"detail": "token expired"}).encode())
    gw.request("GET", "/chatgpt/backend-api/wham/accounts/check", headers=CLIENT)
    (line,) = gw.log_lines(1)
    assert line["credential_problem"] == "rejected"
    got = turns.refusal(gw.log_dir, _run(), [], ["anything"])
    assert got["refused"] and got["credential"]


def test_a_rejection_screening_replaced_with_502_stays_recorded(chatgpt_factory, upstream):  # noqa: F811
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(401, json.dumps({"error": {"message": f"bad token for {REAL_ACCOUNT}"}}).encode())
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1"}', headers=CLIENT)
    assert resp.status == 502
    (line,) = gw.log_lines(1)
    assert line["gateway_error"] == "credential_in_response" and line["credential_problem"] == "rejected"
    assert turns.refusal(gw.log_dir, _run(), [], ["x"])["credential"]


def test_a_rejected_api_key_is_a_refusal_as_on_main(gateway_factory, upstream):
    gw = gateway_factory(store_bodies=True)
    upstream.behavior = lambda h, s: h.reply(401, json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}).encode())
    body = json.dumps({"model": "claude-x", "messages": [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]}).encode()
    gw.request("POST", "/anthropic/v1/messages", body=body, headers={"x-api-key": "sk-placeholder", "content-type": "application/json"})
    (line,) = gw.log_lines(1)
    assert "credential_problem" not in line and "credential_kind" not in line and "credential_rejected" not in line
    # The driver's log reader matches on the upstream path, as the
    # transparent listener records it.
    path = gw.log_dir / "requests.jsonl"
    path.write_text(json.dumps({**line, "upstream_path": "/v1/messages"}) + "\n")
    got = turns.refusal(gw.log_dir, _run(), [], ["hello"])
    assert got["refused"] and not got["credential"]
    assert ANTHROPIC_KEY not in path.read_text()

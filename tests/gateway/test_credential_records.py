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


def _synthetic_login(tmp_path):
    """A login with every identifying claim (the placeholder generator's
    output, given a long organisation title as well as the usual one)."""
    import base64

    from cohbench.env.placeholder import make_login

    doc = json.loads(make_login(plan_type="plus", now=1.79e9, seed=b"neon-m7"))
    head, payload, sig = doc["tokens"]["id_token"].split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["https://api.openai.com/auth"]["organizations"] = [{"id": "org-" + "Q" * 24, "is_default": True, "role": "owner", "title": "Personal"},
                                                              {"id": "org-" + "R" * 24, "is_default": False, "role": "member", "title": "Northwind Research Group"}]
    enc = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    doc["tokens"]["id_token"] = f"{head}.{enc}.{sig}"
    (tmp_path / "auth.json").write_text(json.dumps(doc))
    return doc, claims


def test_every_identifying_claim_of_the_login_is_a_needle_for_screening_redaction_and_scans(tmp_path):
    """Round neon, M7: the mail address, user and account ids, organisation
    ids and titles, session ids, subject and each token's segments are
    needles, from the login's own structure, with a floor on length; the
    gateway's screen and redactor and the host's key scan use one list."""
    from cohbench.env.docker import load_chatgpt_auth
    from gateway.credentials import parse_chatgpt_auth
    from gateway.records import Redactor
    from gateway.screen import Screen

    doc, claims = _synthetic_login(tmp_path)
    auth, why = parse_chatgpt_auth(json.dumps(doc))
    assert auth is not None, why
    access_claims = json.loads(__import__("base64").urlsafe_b64decode(doc["tokens"]["access_token"].split(".")[1] + "=="))
    a = access_claims["https://api.openai.com/auth"]
    want = [claims["email"], a["user_id"], a["chatgpt_account_user_id"], a["poid"], access_claims["session_id"], claims["sid"], claims["sub"],
            access_claims["jti"], "org-" + "Q" * 24, "org-" + "R" * 24, "Northwind Research Group", *doc["tokens"]["access_token"].split(".")[1:]]
    secrets = [auth.access_token, auth.account_id, *auth.other_secrets]
    missing = [i for i, w in enumerate(want) if w not in secrets]
    assert missing == [] and "Personal" not in secrets and all(len(s) >= 8 for s in secrets)
    # One list: the gateway's screen and redactor, and the host-side scan.
    body = json.dumps({"error": {"message": f"account of {claims['email']} in Northwind Research Group"}}).encode()
    assert Screen(secrets).body(body) and claims["email"] not in Redactor(secrets).text(body.decode())
    key = load_chatgpt_auth(tmp_path / "auth.json", repo_root=tmp_path / "repo", now=1.79e9)
    assert set(want) <= set(key.needles)

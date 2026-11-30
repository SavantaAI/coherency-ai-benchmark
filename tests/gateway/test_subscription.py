"""Subscription credentials: a Codex CLI login (ChatGPT) and a Claude bearer
OAuth token, with made-up values only.

The real login never enters a test. Every value here is random text shaped
like the real one.
"""

from __future__ import annotations

import base64
import http.client
import json
import socket
import ssl
import threading
import time
from pathlib import Path

import pytest

from gateway import tls
from gateway.config import ConfigError, check_startup, load_config
from gateway.credentials import RENEW_HINT, ProjectionError, parse_chatgpt_auth, project_accounts_check
from gateway.proxy import GatewayServer
from gateway.usage import ZSTD_AVAILABLE, Decoder

from .conftest import ANY, FakeUpstream, Gateway
from .test_transparent import TLSUpstream

REAL_ACCOUNT = "4f1c2a9e-made-up0-acct-0123456789ab"
ACCESS = None  # set per test by _auth()
PLACEHOLDER_ACCOUNT = "9d0e8f7a-6b5c-4d3e-8f1a-2b3c4d5e6f70"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def fake_jwt(claims: dict) -> str:
    return ".".join([_b64(b'{"alg":"RS256","typ":"JWT"}'), _b64(json.dumps(claims).encode()), _b64(b"made-up-signature" * 8)])


def auth_json(*, exp: float | None = None, account: str = REAL_ACCOUNT, plan: str = "plus") -> tuple[str, dict]:
    exp = time.time() + 86400 if exp is None else exp
    access = fake_jwt({"exp": int(exp), "https://api.openai.com/auth": {"chatgpt_account_id": account, "chatgpt_plan_type": plan}})
    tokens = {
        "id_token": fake_jwt({"email": "someone@example.invalid", "exp": int(exp)}),
        "access_token": access,
        "refresh_token": "rt_made-up-refresh-token-0123456789abcdefghijklmnop",
        "account_id": account,
    }
    return json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens, "last_refresh": "2026-11-22T10:00:00Z"}), tokens


def _start(server: GatewayServer, started: list) -> None:
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    started.append(server)


@pytest.fixture
def chatgpt_factory(tmp_path, upstream):
    started: list[GatewayServer] = []

    def start(*, exp: float | None = None, store_bodies: bool = True, allow=None) -> tuple[Gateway, dict]:
        text, tokens = auth_json(exp=exp)
        (tmp_path / "chatgpt_auth").write_text(text)
        cfg = {
            "listen": {"host": "127.0.0.1", "port": 0, "prefix_routes": True},
            "log_dir": str(tmp_path / "logs"),
            "store_bodies": store_bodies,
            "insecure_allow_http_upstream": True,
            "routes": [
                {
                    "name": "chatgpt",
                    "prefix": "/chatgpt",
                    "upstream": upstream.url,
                    "credential": {"kind": "chatgpt_auth", "auth_file": str(tmp_path / "chatgpt_auth")},
                    "usage": "openai",
                    "projections": {"GET /backend-api/wham/accounts/check": "chatgpt_accounts_check"},
                    "allow": allow or ANY,
                }
            ],
        }
        path = tmp_path / "gateway.json"
        path.write_text(json.dumps(cfg))
        server = GatewayServer(load_config(path, env={}))
        _start(server, started)
        return Gateway(server, tmp_path / "logs"), tokens

    yield start
    for s in started:
        s.shutdown()
        s.server_close()


CLIENT = {"Authorization": "Bearer placeholder-access-token", "ChatGPT-Account-Id": PLACEHOLDER_ACCOUNT, "Content-Type": "application/json"}


def _all_written(log_dir: Path) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(log_dir.rglob("*")) if p.is_file())


# -- reading the login -------------------------------------------------------


def test_parse_reads_tokens_expiry_and_plan_and_never_shows_them():
    text, tokens = auth_json(exp=2_000_000_000, plan="prolite")
    auth, reason = parse_chatgpt_auth(text)
    assert reason is None
    assert (auth.access_token, auth.account_id) == (tokens["access_token"], tokens["account_id"])
    # The tokens, and (round neon, M7) what identifies the owner in them.
    assert set(auth.other_secrets) >= {tokens["refresh_token"], tokens["id_token"]}
    assert (auth.expires_at, auth.plan_type) == (2_000_000_000.0, "prolite")
    shown = repr(auth)
    assert all(v not in shown for v in tokens.values())


@pytest.mark.parametrize(
    "mutate, reason",
    [
        (lambda d: d.update(auth_mode="apikey"), "ChatGPT mode"),
        (lambda d: d.pop("tokens"), "no tokens"),
        (lambda d: d["tokens"].pop("access_token"), "access_token"),
        (lambda d: d["tokens"].update(account_id=""), "account_id"),
        (lambda d: d["tokens"].update(access_token="has a space in it.x.y"), "access_token"),
    ],
)
def test_parse_refuses_an_unusable_login_without_naming_a_value(mutate, reason):
    text, tokens = auth_json()
    data = json.loads(text)
    mutate(data)
    auth, why = parse_chatgpt_auth(json.dumps(data))
    assert auth is None and reason in why
    assert all(v not in why for v in tokens.values() if v)


def test_config_loads_a_chatgpt_route(tmp_path):
    text, tokens = auth_json()
    (tmp_path / "auth").write_text(text)
    cfg = {
        "transparent": {"enabled": True, "port": 0},
        "routes": [{"name": "chatgpt", "prefix": "/chatgpt", "upstream": "https://chatgpt.com", "hosts": ["chatgpt.com"],
                    "blocked_hosts": {"auth.openai.com": "token_refresh_blocked"},
                    "credential": {"kind": "chatgpt_auth", "auth_file": str(tmp_path / "auth")}, "usage": "openai", "allow": ANY}],
    }
    (tmp_path / "g.json").write_text(json.dumps(cfg))
    c = load_config(tmp_path / "g.json", env={})
    check_startup(c)
    r = c.routes[0]
    assert r.enabled and r.credential_headers() == [("authorization", f"Bearer {tokens['access_token']}"), ("chatgpt-account-id", REAL_ACCOUNT)]
    assert r.replaced_headers() == {"authorization", "chatgpt-account-id"}
    assert set(c.secrets()) >= set(tokens.values())
    assert c.transparent_hosts() == ["chatgpt.com", "auth.openai.com"]
    assert c.route_for_host("auth.openai.com") is r


def test_config_refuses_a_host_both_served_and_blocked(tmp_path):
    cfg = {"transparent": {"enabled": True, "port": 0},
           "routes": [{"prefix": "/x", "upstream": "https://chatgpt.com", "hosts": ["chatgpt.com"], "blocked_hosts": {"chatgpt.com": "no"},
                       "credential": {"kind": "chatgpt_auth", "auth_file": "/nonexistent"}, "allow": ANY}]}
    (tmp_path / "g.json").write_text(json.dumps(cfg))
    with pytest.raises(ConfigError, match="both served and blocked"):
        load_config(tmp_path / "g.json", env={})


def test_two_routes_may_share_a_host_while_one_is_active(tmp_path):
    (tmp_path / "token").write_text("sk-ant-oat01-made-up-oauth-token-0123456789")
    routes = [
        {"name": "anthropic", "prefix": "/a", "upstream": "https://api.anthropic.com", "hosts": ["api.anthropic.com"],
         "credential": {"header": "x-api-key", "key_file": str(tmp_path / "missing")}, "allow": ANY},
        {"name": "anthropic_oauth", "prefix": "/b", "upstream": "https://api.anthropic.com", "hosts": ["api.anthropic.com"],
         "credential": {"header": "authorization", "format": "Bearer {key}", "key_file": str(tmp_path / "token")}, "allow": ANY},
    ]
    (tmp_path / "g.json").write_text(json.dumps({"transparent": {"enabled": True, "port": 0}, "routes": routes}))
    c = load_config(tmp_path / "g.json", env={})
    check_startup(c)
    assert c.route_for_host("api.anthropic.com").name == "anthropic_oauth"
    (tmp_path / "missing").write_text("sk-ant-api03-made-up-key-0123456789")
    c = load_config(tmp_path / "g.json", env={})
    with pytest.raises(ConfigError):
        check_startup(c)  # two active routes: single_provider
    c.single_provider = False
    with pytest.raises(ConfigError, match="more than one active route"):
        check_startup(c)


def test_shipped_config_has_the_subscription_routes():
    from gateway.config import DEFAULT_CONFIG_PATH

    c = load_config(DEFAULT_CONFIG_PATH, env={})
    routes = {r.name: r for r in c.routes}
    g, o = routes["chatgpt"], routes["anthropic_oauth"]
    assert (g.credential_kind, g.hosts, g.blocked_hosts) == ("chatgpt_auth", ["chatgpt.com"], {"auth.openai.com": "token_refresh_blocked"})
    assert g.allows("POST", "/backend-api/codex/responses") and g.allows("GET", "/backend-api/codex/models")
    assert g.allows("GET", "/backend-api/wham/accounts/check")
    for method, path in [("GET", "/backend-api/codex/responses"), ("POST", "/backend-api/ps/mcp"), ("GET", "/backend-api/wham/usage"),
                         ("POST", "/backend-api/codex/analytics-events/events"), ("GET", "/backend-api/ps/plugins/installed")]:
        assert not g.allows(method, path), (method, path)
    assert g.projections == {("GET", "/backend-api/wham/accounts/check"): "chatgpt_accounts_check"}
    assert (o.credential_header, o.credential_format, o.hosts) == ("authorization", "Bearer {key}", ["api.anthropic.com"])
    assert set(o.blocked_hosts) == {"console.anthropic.com", "platform.claude.com"}


# -- forwarding --------------------------------------------------------------


def test_the_real_token_and_account_go_upstream_and_the_placeholders_do_not(chatgpt_factory, upstream):
    gw, tokens = chatgpt_factory()
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers=CLIENT)
    assert resp.status == 200
    seen = upstream.seen[-1]
    assert seen.all("authorization") == [f"Bearer {tokens['access_token']}"]
    assert seen.all("chatgpt-account-id") == [REAL_ACCOUNT]
    assert "placeholder-access-token" not in json.dumps(seen.headers) and PLACEHOLDER_ACCOUNT not in json.dumps(seen.headers)
    line = gw.log_lines(1)[-1]
    assert (line["model"], line["request_stream"]) == ("m1", True)
    written = _all_written(gw.log_dir)
    assert all(v.encode() not in written for v in tokens.values())


def test_an_upstream_echo_of_the_account_id_is_refused(chatgpt_factory, upstream):
    gw, tokens = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(200, json.dumps({"account": REAL_ACCOUNT}).encode())
    resp, data = gw.request("GET", "/chatgpt/backend-api/codex/models", headers=CLIENT)
    assert resp.status == 502 and REAL_ACCOUNT.encode() not in data
    assert gw.log_lines(1)[-1]["gateway_error"] == "credential_in_response"


def test_the_accounts_answer_is_projected_onto_the_placeholder(chatgpt_factory, upstream):
    gw, tokens = chatgpt_factory()
    real = {
        "accounts": [
            {"id": "other-account-0001", "name": "Someone Else", "structure": "workspace"},
            {"id": REAL_ACCOUNT, "account_user_id": "user-made-up__" + REAL_ACCOUNT, "structure": "personal", "plan_type": "prolite",
             "name": "Owner Name", "profile_picture_url": "https://example.invalid/p.png", "workspace_backend_origin": "NO_CONSTRAINT",
             "account_routing_override": "NO_CONSTRAINT", "can_access_with_session": True, "is_deactivated": False},
        ],
        "default_account_id": REAL_ACCOUNT,
        "account_ordering": [REAL_ACCOUNT, "other-account-0001"],
    }
    upstream.behavior = lambda h, s: h.reply(200, json.dumps(real).encode())
    resp, data = gw.request("GET", "/chatgpt/backend-api/wham/accounts/check", headers=CLIENT)
    assert resp.status == 200
    got = json.loads(data)
    assert got["default_account_id"] == PLACEHOLDER_ACCOUNT and got["account_ordering"] == [PLACEHOLDER_ACCOUNT]
    (entry,) = got["accounts"]
    assert (entry["id"], entry["plan_type"], entry["structure"], entry["workspace_backend_origin"], entry["account_routing_override"]) == (
        PLACEHOLDER_ACCOUNT, "prolite", "personal", "NO_CONSTRAINT", "NO_CONSTRAINT")
    assert entry["name"] is None and entry["profile_picture_url"] is None
    for leaked in (REAL_ACCOUNT, "Owner Name", "Someone Else", "other-account", "example.invalid"):
        assert leaked.encode() not in data
    assert gw.log_lines(1)[-1]["projected"] == "chatgpt_accounts_check"
    assert REAL_ACCOUNT.encode() not in _all_written(gw.log_dir)


def test_an_accounts_answer_without_the_signed_in_account_fails_closed(chatgpt_factory, upstream):
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(200, json.dumps({"accounts": [{"id": "someone-else"}]}).encode())
    resp, data = gw.request("GET", "/chatgpt/backend-api/wham/accounts/check", headers=CLIENT)
    assert resp.status == 502 and b"someone-else" not in data
    assert gw.log_lines(1)[-1]["gateway_error"] == "projection_failed"


@pytest.mark.parametrize("origin", ["https://eu.chatgpt.com", "http://chatgpt.com", 7])
def test_projection_refuses_a_backend_the_agent_cannot_reach(origin):
    body = json.dumps({"accounts": [{"id": REAL_ACCOUNT, "workspace_backend_origin": origin}]}).encode()
    with pytest.raises(ProjectionError):
        project_accounts_check(body, REAL_ACCOUNT, PLACEHOLDER_ACCOUNT)


def test_projection_reads_the_map_shape_and_needs_a_placeholder():
    body = json.dumps({"accounts": {REAL_ACCOUNT: {"account": {"account_id": REAL_ACCOUNT, "plan_type": "plus", "name": "Owner"}, "can_access_with_session": True}},
                       "account_ordering": [REAL_ACCOUNT]}).encode()
    got = json.loads(project_accounts_check(body, REAL_ACCOUNT, PLACEHOLDER_ACCOUNT))
    assert got["accounts"][0]["id"] == PLACEHOLDER_ACCOUNT and got["accounts"][0]["plan_type"] == "plus" and got["accounts"][0]["can_access_with_session"] is True
    with pytest.raises(ProjectionError):
        project_accounts_check(body, REAL_ACCOUNT, None)


def test_an_expired_token_is_refused_at_the_gateway_and_never_sent(chatgpt_factory, upstream, capfd):
    gw, _ = chatgpt_factory(exp=time.time() - 5)
    resp, data = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1"}', headers=CLIENT)
    assert resp.status == 401
    assert upstream.seen == []
    line = gw.log_lines(1)[-1]
    assert line["gateway_error"] == "credential_expired" and line["credential_problem"] == "expired"
    assert "run `codex` once on the host" in capfd.readouterr().err and "codex" in RENEW_HINT


def test_an_upstream_401_marks_the_credential_rejected(chatgpt_factory, upstream, capfd):
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(401, json.dumps({"error": {"message": "token expired", "code": "token_expired"}}).encode())
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1"}', headers=CLIENT)
    assert resp.status == 401
    assert gw.log_lines(1)[-1]["credential_problem"] == "rejected"
    assert "rejected the chatgpt credential" in capfd.readouterr().err


def test_a_websocket_upgrade_gets_426_and_is_not_forwarded(chatgpt_factory, upstream):
    gw, _ = chatgpt_factory()
    resp, _ = gw.request("GET", "/chatgpt/backend-api/codex/responses", headers={**CLIENT, "Connection": "Upgrade", "Upgrade": "websocket",
                                                                                 "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="})
    assert resp.status == 426
    assert upstream.seen == []
    assert gw.log_lines(1)[-1]["gateway_error"] == "websocket_not_relayed"


# -- the event stream Codex reads --------------------------------------------

EVENTS = [
    {"type": "response.created", "response": {"id": "resp_1", "model": "m1"}},
    {"type": "response.output_text.delta", "delta": "hi"},
    {"type": "response.completed", "response": {"id": "resp_1", "model": "m1", "usage": {"input_tokens": 12, "input_tokens_details": {"cached_tokens": 4}, "output_tokens": 3}}},
]


def _untyped_stream(handler, seen):
    handler.send_response_only(200)
    handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    for ev in EVENTS:
        handler.chunk(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
    handler.end_chunked()


def test_an_untyped_stream_to_a_client_that_asked_for_events_is_relayed_as_events(chatgpt_factory, upstream):
    gw, _ = chatgpt_factory()
    upstream.behavior = _untyped_stream
    resp, data = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers={**CLIENT, "Accept": "text/event-stream"})
    assert resp.status == 200 and data.count(b"data: ") == 3
    line = gw.log_lines(1)[-1]
    assert (line["stream"], line["inference"], line["usage_status"]) == (True, "openai_responses", "complete")
    assert line["tokens"]["input_tokens"] == 8 and line["tokens"]["cached_input_tokens"] == 4 and line["tokens"]["output_tokens"] == 3


def test_a_client_that_leaves_after_the_terminal_event_had_the_whole_response(chatgpt_factory, upstream):
    gw, _ = chatgpt_factory()
    release = threading.Event()

    def stream_then_hold(handler, seen):
        handler.send_response_only(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        for ev in EVENTS:
            handler.chunk(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
        release.wait(5)  # the end of the HTTP stream never comes while the client reads

    upstream.behavior = stream_then_hold
    conn = gw.conn()
    conn.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers={**CLIENT, "Accept": "text/event-stream"})
    resp = conn.getresponse()
    got = b""
    while b"response.completed" not in got:
        got += resp.read1(65536)
    conn.sock.shutdown(socket.SHUT_RDWR)
    conn.close()
    line = gw.log_lines(1)[-1]
    release.set()
    assert line["client_disconnected"] is True and line["client_closed_after_terminal"] is True
    assert line["usage_status"] == "complete"
    from gateway.summary import outcome

    assert outcome(line) == "ok"


@pytest.mark.skipif(not ZSTD_AVAILABLE, reason="the standard library has zstd from Python 3.14")
def test_a_zstd_request_body_is_decoded_for_the_log_and_forwarded_unchanged(chatgpt_factory, upstream):
    from compression import zstd

    gw, _ = chatgpt_factory()
    plain = json.dumps({"model": "m-zstd", "stream": True, "input": [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}]}).encode()
    packed = zstd.compress(plain)
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=packed, headers={**CLIENT, "Content-Encoding": "zstd"})
    assert resp.status == 200
    assert upstream.seen[-1].body == packed
    line = gw.log_lines(1)[-1]
    assert (line["model"], line["request_stream"], line.get("request_body_withheld")) == ("m-zstd", True, None)
    assert (gw.log_dir / "bodies" / f"{line['id']}.request").read_bytes() == plain


@pytest.mark.skipif(not ZSTD_AVAILABLE, reason="the standard library has zstd from Python 3.14")
def test_zstd_decoder_takes_several_frames_and_reports_a_cut():
    from compression import zstd

    d = Decoder("zstd")
    out = b"".join(d.feed(zstd.compress(b"one ") + zstd.compress(b"two")))
    assert out == b"one two" and d.complete
    d = Decoder("zstd")
    _ = b"".join(d.feed(zstd.compress(b"x" * 1000)[:-4]))
    assert not d.complete


def test_without_zstd_the_body_is_marked_not_decoded(monkeypatch, chatgpt_factory, upstream):
    import gateway.usage as usage

    monkeypatch.setattr(usage, "DECODABLE", tuple(x for x in usage.DECODABLE if x != "zstd"))
    gw, _ = chatgpt_factory()
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b"\x28\xb5\x2f\xfdnot really", headers={**CLIENT, "Content-Encoding": "zstd"})
    line = gw.log_lines(1)[-1]
    # Round 5, 2.2: a model call the gateway cannot decode is refused, never forwarded unchecked.
    assert resp.status == 400 and line["gateway_error"] == "request_not_inspectable" and line["server_tools_unchecked"] is True


# -- transparent mode: the blocked refresh host ---------------------------------

SUB_HOSTS = ["chatgpt.com", "auth.openai.com", "api.anthropic.com", "console.anthropic.com"]


@pytest.fixture(scope="module")
def sub_certs(tmp_path_factory):
    base = tmp_path_factory.mktemp("subcerts")
    return {"gateway": tls.generate(base / "gateway", SUB_HOSTS), "upstream": tls.generate(base / "upstream", ["localhost"])}


@pytest.fixture
def sub_upstream(sub_certs):
    crt, key = sub_certs["upstream"]["leaves"]["localhost"]
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    server = TLSUpstream(ctx)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def _transparent(tmp_path, sub_certs, route: dict, started: list):
    cfg_path = tmp_path / "gateway.json"
    cfg_path.write_text(json.dumps({"listen": {"host": "127.0.0.1", "port": 0}, "log_dir": str(tmp_path / "logs"),
                                    "transparent": {"enabled": True, "host": "127.0.0.1", "port": 0}, "routes": [route]}))
    config = load_config(cfg_path, env={})
    check_startup(config)
    plain = GatewayServer(config, ssl.create_default_context(cafile=str(sub_certs["upstream"]["ca.crt"])))
    server = GatewayServer(config, tls_context=tls.server_context({h: sub_certs["gateway"]["leaves"][h] for h in config.transparent_hosts()}), state=plain.state)
    _start(plain, started)
    _start(server, started)
    port = server.server_address[1]

    def request(host, method, path, body=None, headers=None):
        conn = http.client.HTTPSConnection(host, port, timeout=10, context=ssl.create_default_context(cafile=str(sub_certs["gateway"]["ca.crt"])))
        conn._create_connection = lambda addr, *a, **k: socket.create_connection(("127.0.0.1", port), *a, **k)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    return request, tmp_path / "logs"


def _lines(log_dir: Path, n: int) -> list[dict]:
    path = log_dir / "requests.jsonl"
    for _ in range(250):
        lines = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        if len(lines) >= n:
            return lines
        time.sleep(0.02)
    return lines


def test_the_refresh_host_answers_only_to_refuse(tmp_path, sub_certs, sub_upstream, capfd):
    text, tokens = auth_json()
    (tmp_path / "auth").write_text(text)
    started: list = []
    route = {"name": "chatgpt", "prefix": "/chatgpt", "upstream": sub_upstream.url, "hosts": ["chatgpt.com"],
             "blocked_hosts": {"auth.openai.com": "token_refresh_blocked"},
             "credential": {"kind": "chatgpt_auth", "auth_file": str(tmp_path / "auth")}, "usage": "openai", "allow": ANY}
    try:
        request, logs = _transparent(tmp_path, sub_certs, route, started)
        resp, _ = request("auth.openai.com", "POST", "/oauth/token", body=b'{"grant_type":"refresh_token","refresh_token":"placeholder"}',
                          headers={"Content-Type": "application/json"})
        assert resp.status == 403
        assert sub_upstream.seen == []
        assert _lines(logs, 1)[-1]["gateway_error"] == "token_refresh_blocked"
        assert "refused a request to auth.openai.com" in capfd.readouterr().err
        resp, _ = request("chatgpt.com", "POST", "/backend-api/codex/responses", body=b'{"model":"m1"}', headers=CLIENT)
        assert resp.status == 200 and sub_upstream.seen[-1].all("chatgpt-account-id") == [REAL_ACCOUNT]
    finally:
        for s in started:
            s.shutdown()
            s.server_close()


def test_a_claude_subscription_token_is_a_route_away(tmp_path, sub_certs, sub_upstream):
    """Built with a made-up token; never run against the live API."""
    token = "sk-ant-oat01-made-up-oauth-token-" + "x" * 60
    (tmp_path / "token").write_text(token)
    started: list = []
    route = {"name": "anthropic_oauth", "prefix": "/anthropic-oauth", "upstream": sub_upstream.url, "hosts": ["api.anthropic.com"],
             "blocked_hosts": {"console.anthropic.com": "token_refresh_blocked"},
             "credential": {"header": "authorization", "format": "Bearer {key}", "key_file": str(tmp_path / "token")}, "usage": "anthropic", "allow": ANY}
    try:
        request, logs = _transparent(tmp_path, sub_certs, route, started)
        resp, _ = request("api.anthropic.com", "POST", "/v1/messages", body=b'{"model":"claude-x"}',
                          headers={"Authorization": "Bearer sk-ant-oat01-placeholder", "x-api-key": "sk-ant-api03-placeholder", "anthropic-beta": "oauth-2025-04-20"})
        assert resp.status == 200
        seen = sub_upstream.seen[-1]
        assert seen.all("authorization") == [f"Bearer {token}"] and seen.all("x-api-key") == [] and seen.all("anthropic-beta") == ["oauth-2025-04-20"]
        resp, _ = request("console.anthropic.com", "POST", "/v1/oauth/token", body=b"{}")
        assert resp.status == 403 and len(sub_upstream.seen) == 1
        assert token.encode() not in b"".join(p.read_bytes() for p in logs.rglob("*") if p.is_file())
    finally:
        for s in started:
            s.shutdown()
            s.server_close()


def test_a_client_that_cuts_a_stream_is_recorded_with_when(chatgpt_factory, upstream):
    """A-B3: who closed the connection, and when, per call."""
    gw, _ = chatgpt_factory()
    release = threading.Event()

    def one_event_then_hold(handler, seen):
        handler.send_response_only(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        handler.chunk(f"event: response.created\ndata: {json.dumps(EVENTS[0])}\n\n".encode())
        release.wait(5)

    upstream.behavior = one_event_then_hold
    conn = gw.conn()
    conn.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}', headers={**CLIENT, "Accept": "text/event-stream"})
    resp = conn.getresponse()
    resp.read1(65536)
    before = time.time()
    conn.sock.shutdown(socket.SHUT_RDWR)
    conn.close()
    line = gw.log_lines(1)[-1]
    release.set()
    assert line["closed_by"] == "client" and line["relay_complete"] is False
    from datetime import datetime

    closed = datetime.fromisoformat(line["closed_at"].replace("Z", "+00:00")).timestamp()
    assert before - 1 <= closed <= time.time() + 1


# ----- A-S4, A-B4, A-B5, A-S6 ---------------------------------------------------

ACCOUNTS = {"accounts": [{"id": REAL_ACCOUNT, "plan_type": "plus", "structure": "personal", "workspace_backend_origin": "NO_CONSTRAINT"}],
            "default_account_id": REAL_ACCOUNT, "account_ordering": [REAL_ACCOUNT]}


def test_a_non_2xx_account_answer_becomes_a_generic_body_of_its_status(chatgpt_factory, upstream):
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(429, json.dumps({"detail": "slow down, owner name here"}).encode())
    resp, data = gw.request("GET", "/chatgpt/backend-api/wham/accounts/check", headers=CLIENT)
    assert resp.status == 429 and b"owner name" not in data and json.loads(data)["error"]["message"]
    assert gw.log_lines(1)[-1]["projected"] == "generic_error"


def test_subscription_routes_drop_cookies_and_redirects(chatgpt_factory, upstream):
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(200, b"{}", [("Content-Type", "application/json"), ("Set-Cookie", "__cf_bm=abc; path=/"),
                                                           ("Location", "https://elsewhere.invalid/"), ("X-Kept", "1")])
    resp, _ = gw.request("GET", "/chatgpt/backend-api/codex/models", headers=CLIENT)
    assert resp.getheader("Set-Cookie") is None and resp.getheader("Location") is None and resp.getheader("X-Kept") == "1"


def test_an_api_key_route_still_relays_cookies(gateway_factory, upstream):
    gw = gateway_factory()
    upstream.behavior = lambda h, s: h.reply(200, b"{}", [("Content-Type", "application/json"), ("Set-Cookie", "a=b")])
    resp, _ = gw.request("POST", "/anthropic/v1/messages", body=b"{}", headers={"x-api-key": "x"})
    assert resp.getheader("Set-Cookie") == "a=b"


def test_the_account_answer_is_projected_whatever_its_type_and_coding(chatgpt_factory, upstream):
    gw, _ = chatgpt_factory()

    def as_event_stream(handler, seen):
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("ETag", '"abc"')
        handler.send_header("Content-MD5", "Q2hlY2sgSW50ZWdyaXR5IQ==")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        handler.chunk(json.dumps(ACCOUNTS).encode())
        handler.end_chunked()

    upstream.behavior = as_event_stream
    resp, data = gw.request("GET", "/chatgpt/backend-api/wham/accounts/check", headers=CLIENT)
    assert resp.status == 200 and json.loads(data)["default_account_id"] == CLIENT["ChatGPT-Account-Id"]
    assert resp.getheader("ETag") is None and resp.getheader("Content-MD5") is None and resp.getheader("Content-Type") == "application/json"
    assert REAL_ACCOUNT.encode() not in data


@pytest.mark.skipif(not ZSTD_AVAILABLE, reason="the standard library has zstd from Python 3.14")
def test_zstd_frames_split_exactly_between_feeds():
    from compression import zstd

    d = Decoder("zstd")
    out = b"".join(d.feed(zstd.compress(b"one ")))
    assert d.complete
    out += b"".join(d.feed(zstd.compress(b"two")))
    assert out == b"one two" and d.complete


def test_allowed_gets_forward_only_the_observed_query_and_no_body(tmp_path, upstream):
    from gateway.config import DEFAULT_CONFIG_PATH

    text, _ = auth_json()
    cfg = json.loads(DEFAULT_CONFIG_PATH.read_text())
    route = next(r for r in cfg["routes"] if r["name"] == "chatgpt")
    route.update(upstream=upstream.url, credential={"kind": "chatgpt_auth", "auth_file": str(tmp_path / "a")})
    (tmp_path / "a").write_text(text)
    cfg.update(routes=[route], listen={"host": "127.0.0.1", "port": 0, "prefix_routes": True}, insecure_allow_http_upstream=True,
               log_dir=str(tmp_path / "logs"), transparent={"enabled": False})
    (tmp_path / "g.json").write_text(json.dumps(cfg))
    server = GatewayServer(load_config(tmp_path / "g.json", env={}))
    started: list = []
    _start(server, started)
    try:
        gw = Gateway(server, tmp_path / "logs")
        body = json.dumps({"model": "gpt-hidden", "stream": True}).encode()
        gw.request("GET", "/chatgpt/backend-api/codex/models?client_version=0.171.0&who=me&x=1", body=body,
                   headers={**CLIENT, "Content-Encoding": "identity", "Content-MD5": "x", "Content-Range": "bytes 0-9/10"})
        seen = upstream.seen[-1]
        assert seen.path == "/backend-api/codex/models?client_version=0.171.0" and seen.body == b""
        line = gw.log_lines(1)[-1]
        assert line["query_dropped"] == ["who", "x"] and line["body_dropped"] == len(body)
        # A2-B6: nothing read from the dropped body, and its headers went with it.
        assert line.get("model") is None and line.get("request_stream") is None
        sent = {k.lower() for k, _ in seen.headers}
        assert not sent & {"content-type", "content-encoding", "content-md5", "content-length", "content-range"}  # round 4: Content-Range too
        gw.request("GET", "/chatgpt/backend-api/wham/accounts/check?account=1", headers=CLIENT)
        assert upstream.seen[-1].path == "/backend-api/wham/accounts/check"
    finally:
        for s in started:
            s.shutdown()
            s.server_close()


def test_an_api_key_route_treats_an_upgrade_header_as_on_main(gateway_factory, upstream):
    """A2-B7: the 426 answer is the subscription routes'; an API key route
    drops the hop-by-hop Upgrade header and goes on."""
    gw = gateway_factory()
    resp, _ = gw.request("POST", "/anthropic/v1/messages", body=b"{}", headers={"x-api-key": "x", "Connection": "Upgrade", "Upgrade": "websocket"})
    assert resp.status != 426 and upstream.seen and "upgrade" not in {k.lower() for k, _ in upstream.seen[-1].headers}


def test_stored_metadata_on_a_subscription_route_holds_the_filtered_headers(chatgpt_factory, upstream):
    """A2-S2: the meta file holds what the client got, not the upstream's cookies."""
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(200, b"{}", [("Content-Type", "application/json"), ("Set-Cookie", "__cf_bm=abc"), ("Location", "https://x.invalid/")])
    gw.request("GET", "/chatgpt/backend-api/codex/models", headers=CLIENT)
    gw.log_lines(1)  # the request's line, written once its meta file is
    (meta,) = [json.loads(p.read_text()) for p in sorted(gw.log_dir.rglob("*.meta.json"))]
    names = {n.lower() for n, _ in meta["response_headers"]}
    assert "set-cookie" not in names and "location" not in names and "content-type" in names


@pytest.mark.parametrize("field, value", [("plan_type", "pro-4f1c2a9e"), ("structure", "acct_123"), ("account_routing_override", "4f1c2a9e-0000")])
def test_projected_fields_take_only_their_known_shapes(field, value):
    """A2-S4: a value that could carry an id never passes through."""
    from gateway.credentials import project_accounts_check

    entry = {**ACCOUNTS["accounts"][0], field: value}
    out = json.loads(project_accounts_check(json.dumps({**ACCOUNTS, "accounts": [entry]}).encode(), REAL_ACCOUNT, PLACEHOLDER_ACCOUNT))
    assert out["accounts"][0][field] in (None, "")
    ok = json.loads(project_accounts_check(json.dumps(ACCOUNTS).encode(), REAL_ACCOUNT, PLACEHOLDER_ACCOUNT))
    assert ok["accounts"][0]["plan_type"] == ACCOUNTS["accounts"][0].get("plan_type")


def test_a_dropped_body_takes_its_encoding_from_the_store_and_meta_holds_the_relayed_headers(tmp_path, upstream):
    """Round 3 minors: a GET whose body is dropped passes no Content-Encoding
    or Content-Range on to the body store, and the stored response metadata
    holds the header list the client got, hop-by-hop headers removed."""
    from gateway.config import DEFAULT_CONFIG_PATH

    text, _ = auth_json()
    cfg = json.loads(DEFAULT_CONFIG_PATH.read_text())
    route = next(r for r in cfg["routes"] if r["name"] == "chatgpt")
    route.update(upstream=upstream.url, credential={"kind": "chatgpt_auth", "auth_file": str(tmp_path / "a")})
    (tmp_path / "a").write_text(text)
    cfg.update(routes=[route], listen={"host": "127.0.0.1", "port": 0, "prefix_routes": True}, insecure_allow_http_upstream=True,
               log_dir=str(tmp_path / "logs"), transparent={"enabled": False}, store_bodies=True)
    (tmp_path / "g.json").write_text(json.dumps(cfg))

    def hop(handler, seen):
        data = b'{"models":[]}'
        handler.send_response_only(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Connection", "keep-alive, X-Hop")
        handler.send_header("Keep-Alive", "timeout=5")
        handler.send_header("X-Hop", "1")
        handler.send_header("X-Kept", "1")
        handler.end_headers()
        handler.wfile.write(data)

    upstream.behavior = hop
    server = GatewayServer(load_config(tmp_path / "g.json", env={}))
    started: list = []
    _start(server, started)
    try:
        gw = Gateway(server, tmp_path / "logs")
        gw.request("GET", "/chatgpt/backend-api/codex/models?client_version=0.171.0", body=b"\x28\xb5\x2f\xfd-not-zstd",
                   headers={**CLIENT, "Content-Encoding": "zstd", "Content-Range": "bytes 0-9/10"})
        line = gw.log_lines(1)[-1]
        assert line["body_dropped"] > 0 and "request_body_withheld" not in line
        meta = json.loads((tmp_path / "logs" / "bodies" / f"{line['id']}.meta.json").read_text())
        names = [n.lower() for n, _ in meta["response_headers"]]
        assert "x-kept" in names and not {"connection", "keep-alive", "x-hop"} & set(names)
    finally:
        for s in started:
            s.shutdown()
            s.server_close()


def test_a_gateway_told_to_stop_writes_an_end_row_for_every_call_in_flight(chatgpt_factory, upstream):
    """Round 4, A-5: a handler that recognized a 401 and is still reading its
    body, and one still waiting for its upstream, both get their end rows
    at the stop, the first with the credential flag. The handler's own row,
    if it comes later, is not written twice."""
    from gateway.summary import calls

    gw, _ = chatgpt_factory()
    release, holding = threading.Event(), threading.Semaphore(0)

    def held(handler, seen):
        if seen.path.endswith("/responses"):
            handler.send_response_only(401)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", "100")
            handler.end_headers()
            handler.wfile.write(b'{"error": {"code": "token')  # the rest of the body never comes while the gateway runs
        holding.release()
        release.wait(5)

    upstream.behavior = held
    threads = [threading.Thread(target=lambda p=p: _swallow(lambda: gw.request("POST", p, body=b'{"model":"m1","stream":true}', headers=CLIENT, timeout=3)))
               for p in ("/chatgpt/backend-api/codex/responses", "/chatgpt/backend-api/codex/other")]
    for t in threads:
        t.start()
    assert holding.acquire(timeout=5) and holding.acquire(timeout=5)
    time.sleep(0.3)
    assert gw.server.state.end_open_calls(0.2) == 2
    rows = gw.log_lines(2)
    assert {r["gateway_error"] for r in rows} == {"gateway_stopped"} and all(r["relay_complete"] is False for r in rows)
    assert [r.get("credential_problem") for r in rows if r["path"].endswith("/responses")] == ["rejected"]
    release.set()
    for t in threads:
        t.join(5)
    time.sleep(0.3)
    assert len(gw.log_lines(2)) == 2  # the handlers' own late rows were not written
    assert calls(gw.log_lines(2))["summary"].get("calls_stopped") == 1
    import inspect

    import gateway.__main__ as gmain

    src = inspect.getsource(gmain)
    assert src.index("serve_forever(poll_interval=0.5)") < src.index("end_open_calls(STOP_GRACE_S)") < src.index("server.server_close()")


def _swallow(fn):
    try:
        fn()
    except Exception:  # noqa: BLE001
        pass


def test_round_4_gateway_minors(chatgpt_factory, upstream):
    """The stored metadata of a projected account answer holds the type and
    length the client was sent; a bodyless 304 on the account path passes
    with its own headers (no added JSON type, ETag kept, nothing projected).
    (A narrowed GET dropping Content-Range: test_allowed_gets_forward_only_the_observed_query_and_no_body.)"""
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(200, json.dumps(ACCOUNTS).encode(), headers=[("Content-Type", "text/html"), ("ETag", '"e1"')])
    resp, data = gw.request("GET", "/chatgpt/backend-api/wham/accounts/check", headers=CLIENT)
    assert resp.status == 200
    line = gw.log_lines(1)[-1]
    meta = json.loads((gw.log_dir / "bodies" / f"{line['id']}.meta.json").read_text())
    hdrs = {n.lower(): v for n, v in meta["response_headers"]}
    assert hdrs["content-type"] == "application/json" and hdrs["content-length"] == str(len(data)) and "etag" not in hdrs

    def not_modified(h, s):
        h.send_response_only(304)
        h.send_header("ETag", '"e1"')
        h.end_headers()

    upstream.behavior = not_modified
    resp, data = gw.request("GET", "/chatgpt/backend-api/wham/accounts/check", headers=CLIENT)
    assert resp.status == 304 and data == b"" and resp.getheader("ETag") == '"e1"' and resp.getheader("Content-Type") is None
    assert "projected" not in gw.log_lines(2)[-1]


def test_a_subscription_s_usage_limit_is_recorded_on_the_request(chatgpt_factory, upstream):
    """Round neon, M3: the account's own limit (429 usage_limit_reached or
    usage_not_included) is recorded explicitly, as a credential problem
    is; an API key route records nothing of the kind."""
    gw, _ = chatgpt_factory()
    upstream.behavior = lambda h, s: h.reply(429, json.dumps({"error": {"type": "usage_limit_reached", "message": "You have hit your usage limit."}}).encode())
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1"}', headers=CLIENT)
    assert resp.status == 429 and gw.log_lines(1)[-1]["account_problem"] == "usage_limit_reached"
    upstream.behavior = lambda h, s: h.reply(429, json.dumps({"error": {"type": "rate_limit_exceeded"}}).encode())
    gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1"}', headers=CLIENT)
    assert "account_problem" not in gw.log_lines(2)[-1]


@pytest.mark.parametrize("body, refused", [
    ({"model": "m1", "tools": [{"type": "web_search"}], "input": []}, ["web_search"]),
    ({"model": "m1", "tools": [], "input": [{"type": "additional_tools", "tools": [{"type": "namespace", "name": "f", "tools": [{"type": "web_search_preview"}]}]}]},
     ["web_search_preview"]),
    ({"model": "m1", "tools": [{"type": "function", "name": "exec"}], "input": []}, None),
])
def test_a_request_declaring_a_server_side_tool_is_refused(chatgpt_factory, upstream, body, refused):
    """Round neon, M4: a search the provider runs on the agent's behalf is
    network access by another door. A request on an inference path that
    declares one the route does not allow (none, for every shipped route)
    is refused with an explicit record; ordinary function tools pass."""
    gw, _ = chatgpt_factory()
    resp, _ = gw.request("POST", "/chatgpt/backend-api/codex/responses", body=json.dumps(body).encode(), headers=CLIENT)
    line = gw.log_lines(1)[-1]
    if refused is None:
        assert resp.status == 200 and "server_tools" not in line
    else:
        assert resp.status == 403 and line["gateway_error"] == "server_tool_refused" and line["server_tools"] == refused
        assert not upstream.seen or json.loads(upstream.seen[-1].body or b"{}") != body


def test_anthropic_server_tools_are_refused_on_the_api_key_route_too(gateway, upstream):
    """Round neon, M4, every harness: Anthropic's server tools (web search,
    web fetch, code execution) and `mcp_servers` are the same door."""
    cases = (({"model": "claude-x", "tools": [{"type": "web_search_20250305", "name": "web_search"}], "messages": []}, ["web_search_20250305"]),
             ({"model": "claude-x", "mcp_servers": [{"type": "url", "url": "https://x.invalid"}], "messages": []}, ["mcp_servers"]))
    for n, (body, want) in enumerate(cases, start=1):
        resp, _ = gateway.request("POST", "/anthropic/v1/messages", body=json.dumps(body).encode())
        # Its own line, the n-th: the log is written after the response, so an earlier line may be all there is yet.
        lines = gateway.log_lines(n, timeout=30)
        assert len(lines) >= n
        line = lines[n - 1]
        assert resp.status == 403 and line["server_tools"] == want
    from gateway.usage import declared_server_tools

    assert declared_server_tools({"tools": [{"type": "custom", "name": "tool_search"}, {"name": "bash", "input_schema": {}}]}) == []


def test_a_bearer_token_route_has_every_subscription_protection(tmp_path, upstream):
    """Round neon, M8: the `anthropic_oauth` route carries a subscription's
    bearer token, so it has the subscription protections (every one is keyed
    on a credential kind other than `api_key`): here a 401 recorded as a
    credential problem, `Set-Cookie` and `Location` dropped, and the driver's
    fatal checks."""
    from cohbench.env.site import ANTHROPIC_OAUTH
    from gateway.config import DEFAULT_CONFIG_PATH

    shipped = json.loads(DEFAULT_CONFIG_PATH.read_text())
    route = next(r for r in shipped["routes"] if r["name"] == "anthropic_oauth")
    assert route["credential"]["kind"] == "oauth_token" and ANTHROPIC_OAUTH.credential == "oauth_token"
    (tmp_path / "tok").write_text("sk-ant-oat01-" + "Z" * 95 + "\n")
    route.update(upstream=upstream.url, credential={**route["credential"], "key_file": str(tmp_path / "tok")}, allow=ANY)
    cfg = {"listen": {"host": "127.0.0.1", "port": 0, "prefix_routes": True}, "log_dir": str(tmp_path / "logs"), "insecure_allow_http_upstream": True,
           "routes": [route], "transparent": {"enabled": False}}
    (tmp_path / "g.json").write_text(json.dumps(cfg))
    server = GatewayServer(load_config(tmp_path / "g.json", env={}))
    started: list = []
    _start(server, started)
    try:
        gw = Gateway(server, tmp_path / "logs")
        upstream.behavior = lambda h, s: h.reply(401, b'{"type":"error","error":{"type":"authentication_error","message":"expired"}}',
                                                 headers=[("Content-Type", "application/json"), ("Set-Cookie", "s=1"), ("Location", "https://x.invalid")])
        resp, _ = gw.request("POST", "/anthropic-oauth/v1/messages", body=b'{"model":"claude-x"}', headers={"Content-Type": "application/json"})
        line = gw.log_lines(1)[-1]
        assert resp.status == 401 and line["credential_problem"] == "rejected" and line["credential_kind"] == "oauth_token"
        assert resp.getheader("Set-Cookie") is None and resp.getheader("Location") is None
    finally:
        for s in started:
            s.shutdown()
            s.server_close()
    from types import SimpleNamespace

    from cohbench.driver.episode import Episode

    ep = Episode.__new__(Episode)
    ep.upstream = SimpleNamespace(provider=ANTHROPIC_OAUTH)
    assert ep._subscription()


def test_round5_2_3_a_call_ended_at_the_stop_keeps_what_its_stream_had_yielded(chatgpt_factory, upstream):
    """Sol, Neon: the end row the stop writes kept only the record, dropping the
    tokens and the answering model the stream had already parsed; and a handler
    removed its call from the registry before writing the row."""
    gw, _ = chatgpt_factory()
    release, holding = threading.Event(), threading.Semaphore(0)

    def stream_then_hold(handler, seen):
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        for ev in EVENTS:
            handler.chunk(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
        holding.release()
        release.wait(5)

    upstream.behavior = stream_then_hold
    t = threading.Thread(target=lambda: _swallow(lambda: gw.request("POST", "/chatgpt/backend-api/codex/responses", body=b'{"model":"m1","stream":true}',
                                                                   headers={**CLIENT, "Accept": "text/event-stream"}, timeout=3)))
    t.start()
    assert holding.acquire(timeout=5)
    time.sleep(0.3)
    assert gw.server.state.end_open_calls(0.2) == 1
    row = gw.log_lines(1)[-1]
    assert row["gateway_error"] == "gateway_stopped" and row["response_model"] == "m1" and row["tokens"]["output_tokens"] == 3
    release.set()
    t.join(5)
    import inspect

    from gateway.proxy import GatewayHandler

    src = inspect.getsource(GatewayHandler._log)
    assert src.index("self._write_row(fields)") < src.rindex("state.open_calls.pop(self._request_id, None)")

"""Model API accounts as the environment sees them: the API key provider and
the two subscription providers. Made-up credentials only."""

from __future__ import annotations

import base64
import json
import time

import pytest

from cohbench.env import docker
from cohbench.env.docker import KeySource, StreamScanner, needle_hits
from cohbench.env.site import ANTHROPIC, ANTHROPIC_OAUTH, CHATGPT, PROVIDERS, Upstream, _gateway_config, placeholder_chatgpt_auth
from gateway.credentials import jwt_claims, parse_chatgpt_auth

REAL_ACCOUNT = "4f1c2a9e-made-up0-acct-0123456789ab"


def _jwt(claims: dict) -> str:
    b = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731
    return ".".join([b(b'{"alg":"RS256"}'), b(json.dumps(claims).encode()), b(b"sig" * 30)])


def _login(tmp_path, *, exp: float, plan: str = "pro"):
    tokens = {"id_token": _jwt({"email": "someone@example.invalid"}), "access_token": _jwt({"exp": int(exp), "https://api.openai.com/auth": {"chatgpt_plan_type": plan}}),
              "refresh_token": "rt_made-up-refresh-0123456789abcdef", "account_id": REAL_ACCOUNT}
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens}))
    return path, tokens


def test_the_providers_and_the_hosts_they_send_to_the_gateway():
    assert set(PROVIDERS) == {"anthropic", "chatgpt", "anthropic_oauth"}
    assert ANTHROPIC.hosts() == ("api.anthropic.com",) and ANTHROPIC.key_env == "ANTHROPIC_API_KEY"
    assert CHATGPT.hosts() == ("chatgpt.com", "auth.openai.com") and CHATGPT.key_env is None
    assert CHATGPT.ca_env == ("CODEX_CA_CERTIFICATE",) and CHATGPT.auth_path == "/home/node/.codex/auth.json"
    assert ANTHROPIC_OAUTH.hosts() == ("api.anthropic.com", "console.anthropic.com", "platform.claude.com")
    assert ANTHROPIC_OAUTH.placeholder().startswith("sk-ant-oat01-")


@pytest.mark.parametrize("provider", [ANTHROPIC, CHATGPT, ANTHROPIC_OAUTH])
def test_the_gateway_config_takes_the_one_credential_on_stdin(provider):
    cfg = _gateway_config(provider, "https://upstream.invalid", http_upstream=False)
    (route,) = cfg["routes"]
    assert route["name"] == provider.name and route["upstream"] == "https://upstream.invalid"
    field = "auth_file" if provider.credential == "chatgpt_auth" else "key_file"
    assert route["credential"][field] == "-"


def test_the_placeholder_login_holds_nothing_of_the_owner(tmp_path):
    path, tokens = _login(tmp_path, exp=time.time() + 86400, plan="prolite")
    key = CHATGPT.load(path)
    text = placeholder_chatgpt_auth(plan_type=key.info("plan_type"), shape=key.info("shape")).decode()
    for value in tokens.values():
        assert value not in text
    assert "someone@example.invalid" not in text and not key.found_in(text)
    auth, reason = parse_chatgpt_auth(text)
    # The plan type follows the login; the times are the placeholder's own (A-V1).
    assert reason is None and auth.plan_type == "prolite" and auth.expires_at > time.time() + 5 * 86400
    access = jwt_claims(json.loads(text)["tokens"]["access_token"])
    assert access["https://api.openai.com/auth"]["chatgpt_plan_type"] == "prolite" and json.loads(text)["tokens"]["account_id"] != REAL_ACCOUNT
    # Without a seed, fresh every time; one episode's seed gives one login (A2-V1).
    assert placeholder_chatgpt_auth() != placeholder_chatgpt_auth()
    assert placeholder_chatgpt_auth(seed=b"e", now=1.0e9) == placeholder_chatgpt_auth(seed=b"e", now=1.0e9)


def test_a_login_is_scanned_for_every_token_and_the_account_id(tmp_path):
    path, tokens = _login(tmp_path, exp=time.time() + 86400)
    key = CHATGPT.load(path)
    # Every token, and (round neon, M7) the identifying claims and segments too.
    assert key.kind == "chatgpt_auth" and set(key.needles) >= set(tokens.values())
    assert all(v not in repr(key) for v in tokens.values())
    for value in tokens.values():
        s = StreamScanner(key.needle_map())
        s.feed(b"xx" + value.encode() + b"yy")
        assert needle_hits(s.hits) >= 1
        assert key.found_in("..." + value)
    assert docker.key_hits(json.dumps({"a": REAL_ACCOUNT}).encode(), key) == 1


def test_an_expired_or_nearly_expired_login_is_refused_with_the_renew_hint(tmp_path):
    path, _ = _login(tmp_path, exp=time.time() + 120)
    with pytest.raises(ValueError, match="run `codex` once on the host"):
        CHATGPT.load(path)


def test_a_login_inside_the_repository_is_refused():
    from cohbench.env.site import REPO_ROOT

    with pytest.raises(ValueError, match="inside the repository"):
        docker.load_chatgpt_auth(REPO_ROOT / "pyproject.toml", repo_root=REPO_ROOT)


def test_harness_env_and_files_per_provider(tmp_path):
    from cohbench.env.placeholder import Login

    ep_login = Login.new()
    api = Upstream.scripted()
    assert [e.split("=", 1)[0] for e in api.harness_env()] == ["ANTHROPIC_API_KEY"] and api.harness_files(ep_login) == {}
    sub = Upstream.scripted(provider=CHATGPT)
    assert sub.harness_env() == []
    (path, data), = sub.harness_files(ep_login).items()
    assert path == "/home/node/.codex/auth.json" and parse_chatgpt_auth(data.decode())[0] is not None
    login, _ = _login(tmp_path, exp=time.time() + 86400, plan="team")
    real = Upstream.real(login, provider=CHATGPT)
    assert parse_chatgpt_auth(real.harness_files(ep_login)[CHATGPT.auth_path].decode())[0].plan_type == "team"
    assert repr(real) == "Upstream('real', 'chatgpt')"


def test_an_api_key_source_scans_for_its_key_alone(tmp_path):
    k = KeySource(tmp_path / "k", "sk-made-up-key-0123456789")
    assert k.needles == ("sk-made-up-key-0123456789",) and k.needle_map() == {"key": b"sk-made-up-key-0123456789"}

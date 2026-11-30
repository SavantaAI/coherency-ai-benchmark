"""A-S1: the gateway reads its one credential on stdin and keeps it in memory."""

from __future__ import annotations

import io
import json
import subprocess
import sys

import pytest

from gateway import __main__ as gw_main
from gateway.config import ConfigError, check_startup, load_config

from .test_subscription import auth_json


def _cfg(tmp_path, kind):
    cred = {"kind": "chatgpt_auth", "auth_file": "-"} if kind == "chatgpt_auth" else {"header": "x-api-key", "key_file": "-"}
    doc = {"transparent": {"enabled": True, "port": 0},
           "routes": [{"name": "r", "prefix": "/r", "upstream": "https://chatgpt.com", "hosts": ["chatgpt.com"], "credential": cred,
                       "allow": [{"method": "POST", "path": "/x"}]}]}
    p = tmp_path / "g.json"
    p.write_text(json.dumps(doc))
    return p


@pytest.mark.parametrize("kind", ["chatgpt_auth", "api_key"])
def test_a_route_with_path_dash_takes_the_stdin_bytes(tmp_path, kind):
    text, tokens = auth_json()
    data = text.encode() if kind == "chatgpt_auth" else b"sk-made-up-key-0123456789\n"
    cfg = load_config(_cfg(tmp_path, kind), env={}, stdin_credential=data)
    check_startup(cfg)
    (r,) = cfg.routes
    assert r.enabled and r.from_stdin
    assert r.key == (tokens["access_token"] if kind == "chatgpt_auth" else "sk-made-up-key-0123456789")
    without = load_config(_cfg(tmp_path, kind), env={})
    assert not without.routes[0].enabled and "stdin" in without.routes[0].disabled_reason
    with pytest.raises(ConfigError):
        check_startup(without)


def test_stdin_is_read_once_when_asked_and_closed(monkeypatch):
    class In:
        closed = False
        buffer = io.BytesIO(b"secret-bytes")

        def close(self):
            In.closed = True

    monkeypatch.setattr(sys, "stdin", In())
    monkeypatch.setenv("GATEWAY_CREDENTIAL_STDIN", "1")
    assert gw_main.read_stdin_credential() == b"secret-bytes" and In.closed
    monkeypatch.delenv("GATEWAY_CREDENTIAL_STDIN")
    assert gw_main.read_stdin_credential() is None


def test_the_hosts_subcommand_names_a_stdin_route(tmp_path):
    p = _cfg(tmp_path, "chatgpt_auth")
    out = subprocess.run([sys.executable, "-m", "gateway", "hosts", "--config", str(p)], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout)["hosts"] == ["chatgpt.com"]

"""A-S1, A-S2: one snapshot of the credential per episode, handed to the
gateway process on its stdin and held in memory only. No Docker: the
Docker calls are recorded."""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path

import pytest

from cohbench.env import site as site_mod
from cohbench.env.docker import KeySource, Registry
from cohbench.env.site import ANTHROPIC, CHATGPT, Upstream, start_site


def _jwt(claims):
    b = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731
    return ".".join([b(b'{"alg":"RS256"}'), b(json.dumps(claims).encode()), b(b"s" * 256)])


def _login_text(exp):
    tokens = {"id_token": _jwt({"x": 1}), "access_token": _jwt({"exp": int(exp)}), "refresh_token": "rt_made-up-0123456789abcdef", "account_id": "acct-made-up-0001"}
    return json.dumps({"auth_mode": "chatgpt", "tokens": tokens})


@pytest.fixture
def recorded(monkeypatch, tmp_path):
    calls = {"run": [], "cp_in": [], "stdin": [], "stopped": 0}

    def run(args, **kw):
        calls["run"].append(list(args))

        class P:
            returncode, stdout, stderr = 0, "", ""
        return P()

    monkeypatch.setattr(site_mod, "run", run)
    monkeypatch.setattr(site_mod, "cp_in", lambda name, dest, data: calls["cp_in"].append((name, dest, data)))
    monkeypatch.setattr(site_mod, "start_with_stdin", lambda name, data: calls["stdin"].append((name, data)) or object())
    monkeypatch.setattr(site_mod, "stop_attach", lambda p: calls.__setitem__("stopped", calls["stopped"] + 1))
    monkeypatch.setattr(site_mod.checks, "create_agent_network", lambda name, reg: {"gateway_ip": "172.31.9.10", "mode": "gateway_mode_ipv4=isolated"})

    def copy_out(name, path, dest, key=None, timeout=0):
        dest.mkdir(parents=True, exist_ok=True)
        f = dest / "local-ca.crt"
        f.write_bytes(b"-----BEGIN CERTIFICATE-----\n")
        return {"ok": True, "files": [f], "error": None}

    monkeypatch.setattr(site_mod, "copy_out", copy_out)
    return calls


@pytest.mark.parametrize("provider, secret", [(CHATGPT, None), (ANTHROPIC, "sk-ant-api03-made-up-key-0123456789")])
def test_the_gateway_gets_the_snapshot_on_stdin_and_no_file(recorded, tmp_path, provider, secret):
    secret = secret or _login_text(time.time() + 86400)
    key = KeySource(tmp_path / "gone", secret, kind=provider.credential, extra=())
    start_site("main", Upstream("real", key=key, provider=provider), tmp_path / "out", Registry(), gateway_image="gw", scripted_image="sc")
    (create,) = [a for a in recorded["run"] if a[0] == "create"]
    assert "-i" in create and "GATEWAY_CREDENTIAL_STDIN=1" in create
    assert not any(secret in " ".join(a) for a in recorded["run"])  # never in argv or env
    assert not any(str(key.path) in " ".join(a) for a in recorded["run"])  # the host file is never mounted
    assert recorded["cp_in"] == []  # nothing copied into the container's filesystem
    ((_, data),) = recorded["stdin"]
    assert data == secret.encode()  # exactly the snapshot every scan uses
    assert recorded["stopped"] == 1
    cfg = json.loads((tmp_path / "out" / "gateway" / "config.json").read_text())
    (route,) = cfg["routes"]
    assert route["credential"]["auth_file" if provider is CHATGPT else "key_file"] == "-"


def test_the_episode_refuses_a_login_that_would_expire_inside_its_budget(tmp_path):
    from cohbench.driver.episode import CREDENTIAL_MARGIN_S, EpisodeError, check_credential_lifetime

    now = 1_800_000_000.0
    key = KeySource(tmp_path / "x", "{}", kind="chatgpt_auth", meta=(("expires_at", now + 3 * 3600),))
    up = Upstream("real", key=key, provider=CHATGPT)
    check_credential_lifetime(up, 3 * 3600 - CREDENTIAL_MARGIN_S - 60, now=now)
    with pytest.raises(EpisodeError, match="run `codex` once on the host"):
        check_credential_lifetime(up, 3 * 3600 - CREDENTIAL_MARGIN_S + 60, now=now)
    with pytest.raises(EpisodeError):
        check_credential_lifetime(up, None, now=now)  # no budget: six hours are assumed
    check_credential_lifetime(Upstream("real", key=KeySource(tmp_path / "k", "sk-x-0123456789"), provider=ANTHROPIC), 10**9, now=now)


def test_the_proof_gateway_takes_its_credential_on_stdin(monkeypatch, tmp_path):
    from driver_proof import container as dk

    calls = []
    monkeypatch.setattr(dk, "run", lambda args, **kw: calls.append(list(args)) or type("P", (), {"stdout": "", "returncode": 0})())
    monkeypatch.setattr(dk, "_create_internal_network", lambda name: ("172.31.9.0/24", "172.31.9.10", "172.31.9.1", {}))
    stdin = []
    import cohbench.env.docker as edk

    monkeypatch.setattr(edk, "start_with_stdin", lambda name, data: stdin.append(data) or None)

    def copy_out(name, src, dest, key):
        dest.mkdir(parents=True, exist_ok=True)
        f = dest / "local-ca.crt"
        f.write_bytes(b"ca")
        return {"ok": True, "files": [f], "error": None}

    monkeypatch.setattr(dk, "copy_out_scanned", copy_out)
    text = _login_text(time.time() + 86400)
    key = KeySource(tmp_path / "auth.json", text, kind="chatgpt_auth")
    dk.start_topology("codex", "gw", key, tmp_path / "log", [], provider="chatgpt")
    (create,) = [a for a in calls if a[0] == "create"]
    assert "-i" in create and "GATEWAY_KEY_FILE_CHATGPT=-" in create and "GATEWAY_CREDENTIAL_STDIN=1" in create
    assert not any(str(key.path) in " ".join(a) for a in calls)
    assert stdin == [text.encode()]


def test_no_core_dump_and_a_writable_proof_log(monkeypatch, tmp_path, recorded):
    """A2-S1, A2-B4: both gateway containers start with a core limit of 0,
    the gateway turns core dumps off for itself, and the proof's log
    directory is writable by the gateway's user as the episode's is."""
    import inspect
    import os
    import stat

    import gateway.__main__ as gm
    from driver_proof import container as dk

    calls = []
    monkeypatch.setattr(dk, "run", lambda args, **kw: calls.append(list(args)) or type("P", (), {"stdout": "", "returncode": 0})())
    monkeypatch.setattr(dk, "_create_internal_network", lambda name: ("172.31.9.0/24", "172.31.9.10", "172.31.9.1", {}))
    import cohbench.env.docker as edk

    monkeypatch.setattr(edk, "start_with_stdin", lambda name, data: None)

    def copy_out(name, src, dest, key):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "local-ca.crt").write_bytes(b"ca")
        return {"ok": True, "files": [dest / "local-ca.crt"], "error": None}

    monkeypatch.setattr(dk, "copy_out_scanned", copy_out)
    key = KeySource(tmp_path / "auth.json", _login_text(time.time() + 86400), kind="chatgpt_auth")
    log = tmp_path / "log"
    dk.start_topology("codex", "gw", key, log, [], provider="chatgpt")
    (create,) = [a for a in calls if a[0] == "create"]
    assert "--ulimit" in create and create[create.index("--ulimit") + 1] == "core=0"
    # Writable by the gateway's user with the narrowest mode (round neon, m4).
    assert stat.S_IMODE(os.stat(log).st_mode) == site_mod.HOST_DIR_MODE == 0o1733
    assert '"--ulimit", "core=0"' in inspect.getsource(site_mod.start_site)
    assert "no_core_dumps()" in inspect.getsource(gm.serve)


def test_the_stdin_write_cannot_block_the_launcher(monkeypatch):
    """A2-S1: a container that never reads its stdin is killed at the timeout."""
    import subprocess

    import cohbench.env.docker as edk

    real = subprocess.Popen
    monkeypatch.setattr(edk.subprocess, "Popen", lambda args, **kw: real(["sleep", "30"], **kw))
    t0 = time.monotonic()
    with pytest.raises(edk.DockerError, match="in time"):
        edk.start_with_stdin("never-reads", b"x" * (8 << 20), timeout=1)
    assert time.monotonic() - t0 < 15


def test_an_unreadable_expiry_is_refused_and_the_comparison_is_strict(tmp_path):
    """A2-B3: a login whose expiry cannot be read is refused at load, by the
    episode and by the gateway; a lifetime exactly equal to the budget plus
    margin is too little."""
    from cohbench.driver.episode import CREDENTIAL_MARGIN_S, EpisodeError, check_credential_lifetime
    from cohbench.env.docker import load_chatgpt_auth

    now = 1_800_000_000.0
    key = KeySource(tmp_path / "x", "{}", kind="chatgpt_auth", meta=(("expires_at", now + 3 * 3600),))
    with pytest.raises(EpisodeError):
        check_credential_lifetime(Upstream("real", key=key, provider=CHATGPT), 3 * 3600 - CREDENTIAL_MARGIN_S, now=now)
    none = KeySource(tmp_path / "x", "{}", kind="chatgpt_auth", meta=(("expires_at", None),))
    with pytest.raises(EpisodeError, match="no readable expiry"):
        check_credential_lifetime(Upstream("real", key=none, provider=CHATGPT), 60, now=now)
    tokens = {"id_token": _jwt({"x": 1}), "access_token": _jwt({"sub": "s"}), "refresh_token": "rt_made-up-0123456789abcdef", "account_id": "acct-made-up-0001"}
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"auth_mode": "chatgpt", "tokens": tokens}))
    with pytest.raises(ValueError, match="no readable expiry"):
        load_chatgpt_auth(path)
    from gateway.config import load_config

    doc = {"transparent": {"enabled": True, "port": 0},
           "routes": [{"name": "r", "prefix": "/r", "upstream": "https://chatgpt.com", "hosts": ["chatgpt.com"], "credential": {"kind": "chatgpt_auth", "auth_file": "-"},
                       "allow": [{"method": "POST", "path": "/x"}]}]}
    cfgp = tmp_path / "g.json"
    cfgp.write_text(json.dumps(doc))
    (r,) = load_config(cfgp, env={}, stdin_credential=path.read_bytes()).routes
    assert not r.enabled and "no readable expiry" in r.disabled_reason

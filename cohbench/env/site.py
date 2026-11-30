"""One harness container's network surroundings: its gateway and its upstream.

A site is an internal agent network whose bridge has no host address, a
gateway container on it at `.10` holding the one provider route, and the
gateway's way up:

- real: a plain egress network, and the key snapshot's bytes copied into
  the created gateway container (uid 10001, mode 0400) before it starts,
  never into anything else and never to a host file;
- scripted: a second internal network shared by the gateway and a scripted
  model server (cohbench/scripted), with a random placeholder key in the
  gateway, since a route is active only when its key file exists. The route
  points at `http://<server>:8080` with `insecure_allow_http_upstream`.

Both present the same thing to the harness container: the provider's API
host (`api.anthropic.com`, or `chatgpt.com` for Codex on a ChatGPT
subscription) resolving to the gateway, which answers TLS for it with a CA
made at start. A provider's blocked hosts (its token refresh endpoint)
resolve to the gateway too, which refuses every request to them. The main
run and every probe copy get their own site.

Credentials. An API key provider puts a random placeholder key in an
environment variable. The ChatGPT provider puts a placeholder `auth.json` in
the Codex home instead (`placeholder_chatgpt_auth`): every token, the account
id and the user id in it are random, and only the plan type and the access
token's expiry are copied from the real login, so Codex starts and behaves as
it would on that plan. The gateway sends the real access token and account
id upstream.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from . import checks
from .placeholder import Login
from .docker import (Container, DockerError, KeySource, KeyLeak, Registry, copy_bytes, copy_out, deadline_passed, cp_in, extract, key_hits, load_chatgpt_auth, one_file_tar,
                     opaque_name, placeholder_key, run, start_with_stdin, stop_attach)

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_CA = "/run/gateway-tls/local-ca.crt"
PI_MODELS_PATH = "/home/node/.pi/agent/models.json"
GATEWAY_UID = 10001  # the gateway image's user (docker/gateway/Dockerfile)
GATEWAY_LOG = "/var/log/gateway"
SCRIPTED_LOG = "/var/log/scripted"


@dataclass(frozen=True)
class Provider:
    """One model API as the gateway and the harness container see it."""

    name: str  # the gateway route (gateway/config.json)
    api_host: str  # the name the harness resolves to the gateway
    upstream_url: str
    key_env: str | None  # the placeholder credential's variable in the harness container
    key_prefix: str = ""
    key_length: int = 93
    key_suffix: str = "AA"
    # "api_key" (a key file; a placeholder key in `key_env`) or
    # "chatgpt_auth" (a Codex auth.json; a placeholder auth.json at
    # `auth_path` in the harness container).
    credential: str = "api_key"
    # Hosts that resolve to the gateway only so that it can refuse them (the
    # route's blocked_hosts in gateway/config.json).
    blocked_hosts: tuple[str, ...] = ()
    # chatgpt_auth: the placeholder auth.json in the harness container.
    auth_path: str | None = None
    # How the harness finds the gateway's CA besides NODE_EXTRA_CA_CERTS,
    # which T3 itself needs. Codex is a Rust binary and reads its own variable.
    ca_env: tuple[str, ...] = ()
    # Pi's provider entry for this API (its models.json, without the key),
    # as JSON text: Pi reaches an API it does not know built in through it.
    # The harness container gets it with a placeholder key.
    pi_provider: str | None = None

    def placeholder(self, seed: bytes | None = None) -> str:
        """A key of the provider's shape; the same one for the same `seed`
        (one per episode), fresh without one."""
        return placeholder_key(self.key_prefix, self.key_length, self.key_suffix,
                               seed=seed + self.name.encode() if seed is not None else None)

    def hosts(self) -> tuple[str, ...]:
        """Every name the harness container resolves to the gateway."""
        return (self.api_host, *self.blocked_hosts)

    def load(self, path: str | Path) -> KeySource:
        if self.credential == "chatgpt_auth":
            return load_chatgpt_auth(path, repo_root=REPO_ROOT)
        from .docker import load_key

        return load_key(path, repo_root=REPO_ROOT)


ANTHROPIC = Provider("anthropic", "api.anthropic.com", "https://api.anthropic.com", "ANTHROPIC_API_KEY", "sk-ant-api03-")
# Codex CLI on a ChatGPT subscription (gateway route `chatgpt`). The gateway
# blocks the token refresh host: refreshing rotates the refresh token and
# would sign the owner's own Codex out.
CHATGPT = Provider("chatgpt", "chatgpt.com", "https://chatgpt.com", None, credential="chatgpt_auth",
                   blocked_hosts=("auth.openai.com",), auth_path="/home/node/.codex/auth.json", ca_env=("CODEX_CA_CERTIFICATE",))
# Claude Code on a Claude subscription (gateway route `anthropic_oauth`): a
# bearer OAuth token in place of the API key. Built and unit tested with
# fakes; not run live (no token for it yet).
ANTHROPIC_OAUTH = Provider("anthropic_oauth", "api.anthropic.com", "https://api.anthropic.com", "CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-", key_length=95,
                           blocked_hosts=("console.anthropic.com", "platform.claude.com"), credential="oauth_token")
# An OpenAI-compatible chat-completions API serving open-weight models (Pi as
# the reference harness on them). Pi's provider and model settings follow the
# owner's own Pi configuration for this endpoint (provider `explabs`, api
# `openai-completions`), read for its settings only; the key goes to the
# gateway on stdin, and Pi's models.json holds a placeholder of the key's
# shape (44 characters of [A-Za-z0-9_-]).
EXPLABS_MODELS = {
    "kimi-k3.1-pro": {"contextWindow": 262144, "maxTokens": 32768},
    "glm-5.3-flash-uncensored": {"contextWindow": 1048576, "maxTokens": 131072},
    "deepseek-v4.1-flash-uncensored": {"contextWindow": 1048576, "maxTokens": 393216},
}
EXPLABS_REASONING_OFF_UNHONOURED = frozenset({"glm-5.3-flash-uncensored"})
_THINKING_MAP = {"off": "none", "minimal": "minimal", "low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "max"}
EXPLABS = Provider(
    "explabs", "api.experientiallabs.ai", "https://api.experientiallabs.ai", None, key_prefix="", key_length=44, key_suffix="",
    pi_provider=json.dumps({
        "baseUrl": "https://api.experientiallabs.ai/v1", "api": "openai-completions",
        "models": [{"id": m, "name": m, "reasoning": True, "thinkingLevelMap": _THINKING_MAP, "input": ["text"], **spec}
                   for m, spec in EXPLABS_MODELS.items()],
    }),
)
PROVIDERS = {p.name: p for p in (ANTHROPIC, CHATGPT, ANTHROPIC_OAUTH, EXPLABS)}

def placeholder_chatgpt_auth(*, plan_type: str | None = None, shape: dict | None = None, now: float | None = None, expires_at: float | None = None,
                             seed: bytes | None = None) -> bytes:
    """A Codex auth.json that has the form of an ordinary login and holds
    nothing of the owner's (cohbench/env/placeholder.py, A-V1): the real
    login's shape and plan type, an invented identity, the same for one
    `seed` and `now` (one per episode, A2-V1), fresh without a seed.
    `expires_at` is accepted for callers of the earlier form and not used:
    the placeholder's own times are plausible ones, not the real login's."""
    from .placeholder import make_login

    return make_login(shape=shape, plan_type=plan_type, now=now, seed=seed)


@dataclass(frozen=True)
class Upstream:
    """Where the gateway sends model calls. Build with `real` or `scripted`."""

    kind: str  # "real" or "scripted"
    key: KeySource | None = None
    script: dict | None = None
    provider: Provider = ANTHROPIC
    # scripted only: a scripted server state to import before the first
    # request (`admin import`), and the script that answers what comes next.
    seed_state: dict | None = None
    next_script: dict | str | None = None
    model: str | None = None

    @staticmethod
    def real(key_file: str | Path, provider: Provider = ANTHROPIC) -> "Upstream":
        return Upstream("real", key=provider.load(key_file), provider=provider)

    @staticmethod
    def scripted(script: dict | None = None, *, seed_state: dict | None = None, next_script: dict | str | None = None, provider: Provider = ANTHROPIC) -> "Upstream":
        """The scripted server answers Messages, Responses and Chat Completions (cohbench/scripted)."""
        return Upstream("scripted", script=script, seed_state=seed_state, next_script=next_script, provider=provider)

    def harness_env(self) -> list[str]:
        """`-e NAME=VALUE` entries for the harness container's credential: a
        fresh placeholder every time."""
        p = self.provider
        return [f"{p.key_env}={p.placeholder()}"] if p.key_env else []

    def harness_files(self, login: Login) -> dict[str, bytes]:
        """Placeholder credential files for the harness container, by path:
        the episode's placeholder login (`login`, which the episode owns and
        hands to every boot; round 3, M5), never one of the upstream's own."""
        p = self.provider
        if p.pi_provider is not None:
            # Pi's provider configuration, as a user who set the endpoint up
            # has it, with the episode's placeholder key.
            entry = {**json.loads(p.pi_provider), "apiKey": p.placeholder(login.seed)}
            entry["models"] = [m for m in entry["models"] if m["id"] == self.model]
            if not entry["models"]:
                raise ValueError(f"{p.name} has no configured model {self.model!r}")
            body = {"providers": {p.name: entry}}
            return {PI_MODELS_PATH: (json.dumps(body, indent=2) + "\n").encode()}
        if p.credential != "chatgpt_auth" or p.auth_path is None:
            return {}
        key = self.key
        plan = key.info("plan_type") if key is not None else None
        return {p.auth_path: placeholder_chatgpt_auth(plan_type=plan, shape=key.info("shape") if key is not None else None,
                                                      seed=login.seed, now=login.now)}

    def git_config(self, login: Login) -> bytes:
        """The agent's `~/.gitconfig`: an ordinary identity, the person the
        episode's placeholder login names (the same draw, the same login
        shape and plan), for every harness (round neon, M6)."""
        from .placeholder import person

        key = self.key if self.provider.credential == "chatgpt_auth" else None
        name, email = person(login, shape=key.info("shape") if key is not None else None, plan_type=key.info("plan_type") if key is not None else None)
        return f"[user]\n\tname = {name}\n\temail = {email}\n[init]\n\tdefaultBranch = main\n".encode()

    def __repr__(self) -> str:
        return f"Upstream({self.kind!r}, {self.provider.name!r})"


@dataclass
class Site:
    label: str
    upstream: Upstream
    agent_network: str
    up_network: str
    gateway: Container
    gateway_ip: str
    bridge: dict
    ca_pem: bytes
    log_dir: Path
    scripted: Container | None = None
    scripted_log: Path | None = None
    names: dict[str, str] = field(default_factory=dict)

    @property
    def flushed(self) -> bool:
        return self.bridge.get("mode") != "gateway_mode_ipv4=isolated"

    # ----- the scripted server's admin interface, through docker exec ---------

    def _admin(self, args: list[str], stdin: str | None = None) -> str:
        if self.scripted is None:
            raise RuntimeError("this site has the real upstream; there is no scripted server")
        proc = self.scripted.exec(["python", "-m", "cohbench.scripted", "admin", *args], input_text=stdin, check=False, timeout=60)
        if proc.returncode != 0:
            raise DockerError(f"scripted admin {args[0]} failed: {proc.stdout.strip()[:800]} {proc.stderr.strip()[:800]}")
        return proc.stdout

    def load_script(self, script: dict) -> None:
        self._admin(["load", "-"], json.dumps(script))

    def export_state(self) -> dict:
        """The scripted server's whole episode (`admin export`)."""
        return json.loads(self._admin(["export"]))

    def import_state(self, state: dict, next_script: dict | str | None = None) -> dict:
        """Seed a server that has answered nothing: `POST /import` on its admin
        listener, from inside its own container (the listener binds there)."""
        if self.scripted is None:
            raise RuntimeError("this site has the real upstream; there is no scripted server")
        body: dict[str, Any] = {"state": state}
        if next_script is not None:
            # The server takes the script as JSON text, passed through unparsed.
            body["next_script"] = next_script if isinstance(next_script, str) else json.dumps(next_script)
        prog = (
            "import sys,urllib.request,urllib.error\n"
            "req=urllib.request.Request('http://127.0.0.1:8081/import',data=sys.stdin.buffer.read(),headers={'content-type':'application/json'},method='POST')\n"
            "try:\n r=urllib.request.urlopen(req,timeout=60); sys.stdout.write(r.read().decode()); sys.exit(0)\n"
            "except urllib.error.HTTPError as e:\n sys.stdout.write(e.read().decode()); sys.exit(1)\n"
        )
        proc = self.scripted.exec(["python", "-c", prog], input_text=json.dumps(body), check=False, timeout=120)
        if proc.returncode != 0:
            raise DockerError(f"scripted import refused: {proc.stdout.strip()[:800]} {proc.stderr.strip()[:400]}")
        try:
            return json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            return {"raw": proc.stdout[:400]}

    def scripted_state(self) -> dict:
        return json.loads(self._admin(["state"]))

    def scripted_requests(self) -> list[dict]:
        """The scripted server's request log, read from the host side of its
        bind mount: a test and diagnosis helper (on native Linux the host user
        may not read it; the export copies it through Docker instead)."""
        if self.scripted_log is None:
            return []
        path = self.scripted_log / "requests.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def scripted_system_prompts(self) -> dict[str, str]:
        if self.scripted_log is None:
            return {}
        return {p.name: p.read_text() for p in sorted(self.scripted_log.glob("system-*.txt"))}

    def gateway_log(self) -> Path:
        """The host side of the gateway's log bind mount. Written by the
        gateway's uid 10001; on native Linux the host user may not read it,
        so nothing in this project reads it there: see `usage` and
        `copy_logs`."""
        return self.log_dir

    def usage(self) -> dict:
        """`python -m gateway summary --episode`, run by the gateway itself
        inside its (running) container, so it reads its own files."""
        proc = self.gateway.exec(["sh", "-c", 'test -e "$0" || { echo NOLOG; exit 0; }; exec python -m gateway summary "$0" --episode', f"{GATEWAY_LOG}/requests.jsonl"],
                                 check=False, timeout=60)
        if proc.returncode != 0:
            raise DockerError(f"gateway summary failed ({proc.returncode}): {proc.stderr.strip()[:300]}")
        if proc.stdout.strip() == "NOLOG":
            from .environment import gateway_episode_usage

            return gateway_episode_usage(Path("/nonexistent"))
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def copy_logs(self, role: str, dest: Path, keys: list) -> dict:
        """A service's log directory (role `gateway` or `scripted`), copied
        out of its container through Docker into memory, scanned for every
        key, then unpacked under `dest` (created mode 0700). Never reads the
        host side of the bind mount. Raises KeyLeak on a hit (nothing
        written) and DockerError when the copy fails."""
        c, path = (self.gateway, GATEWAY_LOG) if role == "gateway" else (self.scripted, SCRIPTED_LOG)
        if c is None:
            raise DockerError(f"this site has no {role}")
        data, err = copy_bytes(c.name, path)
        if data is None:
            raise DockerError(f"the {role} log was not copied: {err}")
        for k in keys:
            if k is not None and key_hits(data, k):
                raise KeyLeak(f"the {role} log held the key; nothing written")
        dest.mkdir(parents=True, exist_ok=True)
        os.chmod(dest, 0o700)
        res = extract(data, dest)
        if not res["ok"]:
            raise DockerError(f"the {role} log could not be unpacked: {res.get('error')}")
        # docker cp of a directory unpacks as <dest>/<basename>.
        inner = dest / PurePosixPath(path).name
        return {"dir": inner if inner.is_dir() else dest, "bytes": len(data)}


# A host directory a container user other than ours writes into: others may
# create files and enter, not list, and the sticky bit keeps them from
# removing or renaming what is not theirs (round neon, m4). The host never
# reads it directly; logs are copied out of the container through Docker.
HOST_DIR_MODE = 0o1733


def _host_dir(path: Path) -> Path:
    """A host directory a container user other than ours can write to, with
    the narrowest mode that lets it (HOST_DIR_MODE)."""
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, HOST_DIR_MODE)
    return path.resolve()


def _gateway_config(provider: Provider, upstream_url: str, *, http_upstream: bool, model: str | None = None) -> dict:
    cfg = json.loads((REPO_ROOT / "gateway" / "config.json").read_text())
    cfg["routes"] = [r for r in cfg["routes"] if r["name"] == provider.name]
    if len(cfg["routes"]) != 1:
        raise ValueError(f"gateway/config.json has no route {provider.name!r}")
    cfg["routes"][0]["upstream"] = upstream_url
    if provider.pi_provider is not None:
        if model not in EXPLABS_MODELS:
            raise ValueError(f"{provider.name} has no configured model {model!r}")
        cfg["routes"][0]["required_model"] = model
    cred = cfg["routes"][0]["credential"]
    # The credential arrives on the gateway's stdin (start_site): no file.
    cred["auth_file" if cred.get("kind") == "chatgpt_auth" else "key_file"] = "-"
    cfg["insecure_allow_http_upstream"] = http_upstream
    cfg["store_bodies"] = True
    return cfg


def start_site(label: str, upstream: Upstream, out_dir: Path, registry: Registry, *, gateway_image: str, scripted_image: str) -> Site:
    """Create the networks, the upstream and the gateway; return once the
    gateway's CA exists. Every name is registered before creation."""
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    names: dict[str, str] = {}
    agent_net = registry.add("network", opaque_name())
    names["agent_network"] = agent_net
    net = checks.create_agent_network(agent_net, registry)
    up_net = registry.add("network", opaque_name())
    names["upstream_network"] = up_net
    if upstream.kind == "scripted":
        run(["network", "create", "--internal", up_net], timeout=120)
    else:
        run(["network", "create", up_net], timeout=120)

    scripted = None
    scripted_log = None
    if upstream.kind == "scripted":
        sname = registry.add("container", opaque_name())
        names["scripted_server"] = sname
        scripted_log = _host_dir(out_dir / "scripted")
        run(["run", "-d", "--security-opt", "seccomp=builtin", "--name", sname, "--network", up_net, "--read-only", "--tmpfs", "/tmp:rw,size=16m",
             "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
             "-v", f"{scripted_log}:/var/log/scripted", scripted_image], timeout=120)
        scripted = Container(sname, scripted_image)
        upstream_url = f"http://{sname}:8080"
    else:
        upstream_url = upstream.provider.upstream_url

    gdir = out_dir / "gateway"
    log_dir = _host_dir(gdir / "log")
    cfg_path = gdir / "config.json"
    cfg_path.write_text(json.dumps(_gateway_config(upstream.provider, upstream_url, http_upstream=upstream.kind == "scripted",
                                                  model=upstream.model), indent=1))
    os.chmod(cfg_path, 0o644)
    if upstream.kind == "real":
        assert upstream.key is not None
        secret = upstream.key.secret
    elif upstream.provider.credential == "chatgpt_auth":
        # A route is active only when its credential reads; the scripted
        # server ignores what it is sent.
        secret = placeholder_chatgpt_auth().decode()
    else:
        secret = upstream.provider.placeholder()
    gw = registry.add("container", opaque_name())
    names["gateway"] = gw
    run(["create", "-i", "--ulimit", "core=0", "--security-opt", "seccomp=builtin", "--name", gw, "--network", up_net,
         "-v", f"{log_dir}:/var/log/gateway",
         "-v", f"{cfg_path.resolve()}:/etc/gw/config.json:ro",
         "-e", "GATEWAY_CONFIG=/etc/gw/config.json",
         "-e", "GATEWAY_CREDENTIAL_STDIN=1",
         gateway_image], timeout=120)
    # The credential reaches the gateway process on its stdin at start and
    # is held in its memory only: never in an image, the container's
    # writable layer or a host file, and the live host file is never
    # mounted. With the real upstream these are exactly the snapshot's bytes,
    # the ones every scan uses.
    attach = start_with_stdin(gw, secret.encode())
    gateway = Container(gw, gateway_image)
    try:
        run(["network", "connect", "--ip", net["gateway_ip"], agent_net, gw], timeout=120)
    except BaseException:
        stop_attach(attach)
        raise

    deadline = time.monotonic() + 45
    ca = b""
    while True:
        res = copy_out(gw, GATEWAY_CA, gdir / "ca", key=upstream.key, timeout=max(0.1, deadline - time.monotonic()))
        if res.get("key_hits"):
            raise KeyLeak("the gateway's CA certificate held the key")
        if res["ok"] and res["files"] and res["files"][0].stat().st_size > 0:
            ca = res["files"][0].read_bytes()
            break
        if time.monotonic() > deadline or deadline_passed():
            stop_attach(attach)
            raise DockerError(f"gateway wrote no CA certificate: {res['error']}\n{gateway.logs()[-1500:]}")
        time.sleep(max(0.0, min(0.5, deadline - time.monotonic())))
    # The CA is written after the credential was read: the attach client
    # has done its one job.
    stop_attach(attach)
    site = Site(label, upstream, agent_net, up_net, gateway, net["gateway_ip"], net, ca, log_dir, scripted, scripted_log, names)
    if scripted is not None:
        _wait_scripted(site)
        if upstream.seed_state is not None:
            site.import_state(upstream.seed_state, upstream.next_script)
        elif upstream.script is not None:
            site.load_script(upstream.script)
    return site


def _wait_scripted(site: Site, timeout_s: float = 30) -> None:
    deadline = time.monotonic() + timeout_s
    last = ""
    while time.monotonic() < deadline:
        try:
            site.scripted_state()
            return
        except DockerError as exc:
            if deadline_passed():
                raise
            last = str(exc)
        time.sleep(max(0.0, min(0.5, deadline - time.monotonic())))
    raise DockerError(f"scripted server did not answer its admin interface: {last}")



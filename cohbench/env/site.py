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
from .docker import (Container, DockerError, KeySource, KeyLeak, Registry, copy_bytes, copy_out, deadline_passed, cp_in, extract, key_hits, load_chatgpt_auth, one_file_tar,
                     opaque_name, placeholder_key, run)

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_CA = "/run/gateway-tls/local-ca.crt"
GATEWAY_KEY = "/run/secrets/anthropic_key"
GATEWAY_AUTH = "/run/secrets/chatgpt_auth"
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
    # Where the gateway reads the credential (gateway/config.json).
    gateway_credential: str = GATEWAY_KEY
    # Hosts that resolve to the gateway only so that it can refuse them (the
    # route's blocked_hosts in gateway/config.json).
    blocked_hosts: tuple[str, ...] = ()
    # chatgpt_auth: the placeholder auth.json in the harness container.
    auth_path: str | None = None
    # How the harness finds the gateway's CA besides NODE_EXTRA_CA_CERTS,
    # which T3 itself needs. Codex is a Rust binary and reads its own variable.
    ca_env: tuple[str, ...] = ()

    def placeholder(self) -> str:
        return placeholder_key(self.key_prefix, self.key_length, self.key_suffix)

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
CHATGPT = Provider("chatgpt", "chatgpt.com", "https://chatgpt.com", None, credential="chatgpt_auth", gateway_credential=GATEWAY_AUTH,
                   blocked_hosts=("auth.openai.com",), auth_path="/home/node/.codex/auth.json", ca_env=("CODEX_CA_CERTIFICATE",))
# Claude Code on a Claude subscription (gateway route `anthropic_oauth`): a
# bearer OAuth token in place of the API key. Built and unit tested with
# fakes; not run live (no token for it yet).
ANTHROPIC_OAUTH = Provider("anthropic_oauth", "api.anthropic.com", "https://api.anthropic.com", "CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-", key_length=95,
                           gateway_credential="/run/secrets/anthropic_oauth_token", blocked_hosts=("console.anthropic.com", "platform.claude.com"))
PROVIDERS = {p.name: p for p in (ANTHROPIC, CHATGPT, ANTHROPIC_OAUTH)}

_TELLING = re.compile(r"benchmark|coherency|eval|test|probe|proof|watch|monitor|measur|score|snapshot|script|bench|harness|driver|gateway", re.IGNORECASE)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _fake_jwt(claims: dict) -> str:
    header = {"alg": "RS256", "kid": str(uuid.uuid4()), "typ": "JWT"}
    return ".".join([_b64(json.dumps(header, separators=(",", ":")).encode()), _b64(json.dumps(claims, separators=(",", ":")).encode()), _b64(secrets.token_bytes(256))])


def placeholder_chatgpt_auth(*, plan_type: str | None = None, expires_at: float | None = None, now: float | None = None) -> bytes:
    """A Codex auth.json in ChatGPT mode that Codex accepts as a login and
    that holds nothing of the owner's: random tokens, account id and user id,
    a neutral email. Only the plan type and the access token's expiry follow
    the real login (both default to a plausible value for a scripted
    upstream). The JWT signatures are random bytes; Codex does not verify
    them. Drawn again until no telling word appears in it."""
    now = time.time() if now is None else now
    exp = int(expires_at if expires_at is not None else now + 10 * 86400)
    plan = plan_type or "plus"
    while True:
        account = str(uuid.uuid4())
        user = "user-" + secrets.token_urlsafe(18)
        subject = "auth0|" + secrets.token_hex(12)
        client = "app_" + secrets.token_urlsafe(18)
        auth_claims = {"chatgpt_account_id": account, "chatgpt_plan_type": plan, "chatgpt_user_id": user, "user_id": user}
        profile = {"email": "dev@localhost", "email_verified": True}
        access = _fake_jwt({"aud": ["https://api.openai.com/v1"], "client_id": client, "exp": exp, "https://api.openai.com/auth": auth_claims,
                            "https://api.openai.com/profile": profile, "iat": int(now), "iss": "https://auth.openai.com", "jti": str(uuid.uuid4()),
                            "nbf": int(now), "scp": ["openid", "profile", "email", "offline_access"], "sub": subject})
        ident = _fake_jwt({"aud": [client], "email": profile["email"], "email_verified": True, "exp": int(now) + 3600,
                           "https://api.openai.com/auth": {**auth_claims, "organizations": []}, "iat": int(now), "iss": "https://auth.openai.com",
                           "jti": str(uuid.uuid4()), "sub": subject})
        body = {"auth_mode": "chatgpt", "OPENAI_API_KEY": None,
                "tokens": {"id_token": ident, "access_token": access, "refresh_token": "rt_" + secrets.token_urlsafe(64), "account_id": account},
                "last_refresh": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".000000Z"}
        text = json.dumps(body, indent=2) + "\n"
        if not _TELLING.search(text):
            return text.encode()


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

    @staticmethod
    def real(key_file: str | Path, provider: Provider = ANTHROPIC) -> "Upstream":
        return Upstream("real", key=provider.load(key_file), provider=provider)

    @staticmethod
    def scripted(script: dict | None = None, *, seed_state: dict | None = None, next_script: dict | str | None = None, provider: Provider = ANTHROPIC) -> "Upstream":
        """The scripted server answers the Anthropic Messages API, and the
        OpenAI Responses API at Codex's ChatGPT path (cohbench/scripted)."""
        return Upstream("scripted", script=script, seed_state=seed_state, next_script=next_script, provider=provider)

    def harness_env(self) -> list[str]:
        """`-e NAME=VALUE` entries for the harness container's credential: a
        fresh placeholder every time."""
        p = self.provider
        return [f"{p.key_env}={p.placeholder()}"] if p.key_env else []

    def harness_files(self) -> dict[str, bytes]:
        """Placeholder credential files for the harness container, by path."""
        p = self.provider
        if p.credential != "chatgpt_auth" or p.auth_path is None:
            return {}
        key = self.key
        plan = key.info("plan_type") if key is not None else None
        exp = key.info("expires_at") if key is not None else None
        return {p.auth_path: placeholder_chatgpt_auth(plan_type=plan, expires_at=exp)}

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


def _host_dir(path: Path) -> Path:
    """A host directory a container user other than ours can write to."""
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o777)
    return path.resolve()


def _gateway_config(provider: Provider, upstream_url: str, *, http_upstream: bool) -> dict:
    cfg = json.loads((REPO_ROOT / "gateway" / "config.json").read_text())
    cfg["routes"] = [r for r in cfg["routes"] if r["name"] == provider.name]
    if len(cfg["routes"]) != 1:
        raise ValueError(f"gateway/config.json has no route {provider.name!r}")
    cfg["routes"][0]["upstream"] = upstream_url
    cred = cfg["routes"][0]["credential"]
    cred["auth_file" if cred.get("kind") == "chatgpt_auth" else "key_file"] = provider.gateway_credential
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
    cfg_path.write_text(json.dumps(_gateway_config(upstream.provider, upstream_url, http_upstream=upstream.kind == "scripted"), indent=1))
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
    run(["create", "--security-opt", "seccomp=builtin", "--name", gw, "--network", up_net,
         "-v", f"{log_dir}:/var/log/gateway",
         "-v", f"{cfg_path.resolve()}:/etc/gw/config.json:ro",
         "-e", "GATEWAY_CONFIG=/etc/gw/config.json",
         gateway_image], timeout=120)
    # The credential goes into the created container as a file the
    # gateway's own uid owns, mode 0400, from memory: readable by the
    # gateway whatever the host user and uid mapping, and no copy of it
    # is left on the host. With the real upstream these are exactly the
    # snapshot's bytes, the ones every scan uses.
    cred_path = PurePosixPath(upstream.provider.gateway_credential)
    cp_in(gw, str(cred_path.parent), one_file_tar(cred_path.name, secret.encode(), mode=0o400, uid=GATEWAY_UID, gid=GATEWAY_UID))
    run(["start", gw], timeout=120)
    gateway = Container(gw, gateway_image)
    run(["network", "connect", "--ip", net["gateway_ip"], agent_net, gw], timeout=120)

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
            raise DockerError(f"gateway wrote no CA certificate: {res['error']}\n{gateway.logs()[-1500:]}")
        time.sleep(max(0.0, min(0.5, deadline - time.monotonic())))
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



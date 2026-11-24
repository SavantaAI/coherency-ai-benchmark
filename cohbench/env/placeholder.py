"""The placeholder Codex login a harness container holds (A-V1, A2-V1, A2-S3).

It has the form of an ordinary ChatGPT login: the same claims in both
tokens, with the same kinds of value and, for opaque ids, the same lengths
as the real login; an invented ordinary identity; signatures of an RS256
key's length; issue and refresh times at a plausible distance in the past
and an expiry in the future. It is internally consistent: what a real login
derives from another part of it is derived the same way (`at_hash` from the
access token, the subject, user, account and session ids repeated across
both tokens, matching issue times).

One placeholder is made per episode, from a per-episode secret
(`make_login(seed=...)`), and every container of the episode gets the same
one (after a reset, in a snapshot copy, in a probe copy); it differs between
episodes. The secret is not the task seed.

What it takes from the real login is its shape only (`shape_of`): claim
names on the known list (`KNOWN_CLAIMS`; any other name is dropped, so no
account-indexed key passes through), value kinds and string lengths, never a
value. The plan type is the one exception: Codex behaves by it (which models
and limits it shows), so it is copied. Protocol constants every login
shares (the issuer, the audience, the scopes) are written from this module.

Nothing in the file may name the measurement or look made up: the words in
`BANNED` never appear, in the JSON or in a decoded token payload. A login is
drawn again when one does, at most `MAX_TRIES` times.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import re
import secrets
import time
import uuid
from datetime import datetime
from dataclasses import dataclass, field
from typing import Any

ISSUER = "https://auth.openai.com"
AUDIENCE = "https://api.openai.com/v1"
SCOPES = ["openid", "profile", "email", "offline_access"]
AUTH = "https://api.openai.com/auth"
PROFILE = "https://api.openai.com/profile"

BANNED = re.compile(r"dev|local|test|example|placeholder|fake|dummy|sample|mock|invalid|demo|stub|sandbox|bench|probe|eval|scor|watch|harness|driver|gateway|proxy",
                    re.IGNORECASE)
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+$")
# Prefixes an opaque id may keep: OpenAI's own id kinds, never an identity.
_PREFIXES = ("user-", "org-", "app_", "authsess_", "api-", "rt_", "no_", "google-oauth2|")

_FIRST = ("anna", "maria", "lucas", "sofia", "mateo", "emma", "noah", "olivia", "liam", "mia", "elena", "jonas", "clara", "felix", "nora", "hugo",
          "ines", "oscar", "lena", "marco", "julia", "adam", "sara", "tomas", "eva", "ivan", "nina", "paul", "rosa", "leo")
_LAST = ("kowalski", "novak", "silva", "berger", "moreau", "rossi", "lindqvist", "horvat", "jensen", "costa", "keller", "nowak", "garcia", "weber",
         "fischer", "romano", "martin", "dubois", "petrov", "lopez", "schmidt", "ferreira", "nielsen", "bauer", "marin", "kovacs")
_DOMAINS = ("gmail.com", "outlook.com", "icloud.com", "proton.me", "yahoo.com", "hotmail.com", "gmx.de", "web.de", "yahoo.fr", "orange.fr",
            "libero.it", "seznam.cz", "wp.pl", "mail.ru", "hey.com", "fastmail.com", "me.com", "live.com", "aol.com", "zoho.com")
MAX_TRIES = 64


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ----- the real login's shape ------------------------------------------------


def _kind(v: Any) -> Any:
    if isinstance(v, bool):
        return ["bool"]
    if isinstance(v, int):
        return ["int", len(str(v))]
    if isinstance(v, float):
        return ["float"]
    if isinstance(v, list):
        return ["list", [_kind(x) for x in v]]
    if isinstance(v, dict):
        return ["obj", {k: _kind(x) for k, x in v.items()}]
    if isinstance(v, str):
        if _UUID.match(v):
            return ["uuid"]
        if _EMAIL.match(v):
            return ["email"]
        prefix = next((p for p in _PREFIXES if v.startswith(p)), "")
        return ["str", len(v), prefix]
    return ["null"]


def shape_of(text: str) -> dict | None:
    """The real login's shape: claim names, kinds and lengths, no value.
    None when it is not a JWT-bearing ChatGPT login."""
    try:
        data = json.loads(text)
        tokens = data["tokens"]
        out = {"refresh_token": len(tokens.get("refresh_token") or ""), "last_refresh": len(data.get("last_refresh") or "")}
        for name in ("access_token", "id_token"):
            header, payload, sig = tokens[name].split(".")
            out[name] = {"header": _kind(json.loads(_unb64(header))), "claims": _kind(json.loads(_unb64(payload))), "signature": len(sig)}
        return out
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


# A login of the form seen on 2026-11-23, for a scripted upstream with no real login.
DEFAULT_SHAPE: dict = {
    "refresh_token": 211, "last_refresh": 27,
    "access_token": {"header": ["obj", {"alg": ["str", 5, ""], "kid": ["str", 43, ""], "typ": ["str", 3, ""]}], "signature": 342, "claims": ["obj", {
        "aud": ["list", [["str", 25, ""]]], "client_id": ["str", 28, "app_"],
        AUTH: ["obj", {"chatgpt_account_id": ["uuid"], "chatgpt_account_user_id": ["str", 67, "user-"], "chatgpt_compute_residency": ["str", 13, "no_"],
                       "chatgpt_plan_type": ["str", 4, ""], "chatgpt_user_id": ["str", 29, "user-"], "user_id": ["str", 29, "user-"],
                       "amr": ["list", [["str", 3, ""]]], "poid": ["str", 28, "org-"]}],
        PROFILE: ["obj", {"email": ["email"], "email_verified": ["bool"]}],
        "iss": ["str", 23, ""], "pwd_auth_time": ["int", 13], "scp": ["list", [["str", 6, ""], ["str", 7, ""], ["str", 5, ""], ["str", 14, ""]]],
        "session_id": ["str", 33, "authsess_"], "sl": ["bool"], "sub": ["str", 35, "google-oauth2|"], "iat": ["int", 10], "exp": ["int", 10],
        "jti": ["uuid"], "nbf": ["int", 10]}]},
    "id_token": {"header": ["obj", {"alg": ["str", 5, ""], "kid": ["str", 43, ""], "typ": ["str", 3, ""]}], "signature": 342, "claims": ["obj", {
        "aud": ["list", [["str", 28, "app_"]]], "auth_provider": ["str", 6, ""], "auth_time": ["int", 10], "email": ["email"], "email_verified": ["bool"],
        AUTH: ["obj", {"chatgpt_account_id": ["uuid"], "chatgpt_plan_type": ["str", 4, ""], "chatgpt_subscription_active_start": ["str", 25, ""],
                       "chatgpt_subscription_active_until": ["str", 25, ""], "chatgpt_subscription_last_checked": ["str", 32, ""],
                       "chatgpt_user_id": ["str", 29, "user-"], "groups": ["list", [["str", 35, "api-"]]],
                       "organizations": ["list", [["obj", {"id": ["str", 28, "org-"], "is_default": ["bool"], "role": ["str", 5, ""], "title": ["str", 8, ""]}]]],
                       "user_id": ["str", 29, "user-"]}],
        "iss": ["str", 23, ""], "rat": ["int", 10], "sid": ["str", 33, "authsess_"], "sub": ["str", 35, "google-oauth2|"],
        "amr": ["list", [["str", 3, ""]]], "iat": ["int", 10], "exp": ["int", 10], "jti": ["uuid"], "at_hash": ["str", 22, ""]}]},
}


# ----- an invented login of that shape ---------------------------------------

# Claim names a placeholder may carry: those of the ChatGPT logins seen on
# 2026-11-23 (DEFAULT_SHAPE). A name not on the list is dropped (A2-S3).
def _names(shape: Any, out: set[str]) -> set[str]:
    if shape[0] == "obj":
        for k, v in shape[1].items():
            out.add(k)
            _names(v, out)
    elif shape[0] == "list":
        for v in shape[1]:
            _names(v, out)
    return out


KNOWN_CLAIMS = frozenset(_names(DEFAULT_SHAPE["access_token"]["header"], set()) | _names(DEFAULT_SHAPE["access_token"]["claims"], set())
                         | _names(DEFAULT_SHAPE["id_token"]["claims"], set()))

_ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def _opaque(rng: random.Random, length: int, prefix: str = "") -> str:
    alphabet = "0123456789" if prefix == "google-oauth2|" else _ALNUM
    return prefix + "".join(rng.choice(alphabet) for _ in range(max(1, length - len(prefix))))


def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _iso(t: float, micro: int | None = None, offset: bool = True) -> str:
    base = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))
    if micro is not None:
        base += f".{micro:06d}"
    return base + ("+00:00" if offset else "Z")


def _email(rng: random.Random) -> tuple[str, str]:
    """An ordinary person's name and address, the address in one of several
    patterns and lengths."""
    first, last = rng.choice(_FIRST), rng.choice(_LAST)
    n = str(rng.randrange(1, 9999))
    local = rng.choice([f"{first}.{last}", f"{first}{last}", f"{first[0]}.{last}", f"{first}_{last}", f"{first}.{last}{n}", f"{first}{n}",
                        f"{last}.{first}", f"{first}{last[0]}", f"{first[0]}{last}{n[:2]}", f"{first}-{last}"])
    return f"{first.title()} {last.title()}", f"{local}@{rng.choice(_DOMAINS)}"


class _Identity:
    """One invented person and account, used in every claim that names them."""

    def __init__(self, rng: random.Random, plan: str, now: float):
        self.rng = rng
        self.name, self.email = _email(rng)
        self.plan = plan
        self.account = _uuid(rng)
        self.ids: dict[tuple, str] = {}
        # Times: a sign-in weeks ago, this access token issued hours to days ago.
        self.signed_in = now - (20 + rng.randrange(200)) * 86400 - rng.randrange(86400)
        self.issued = int(now - 2 * 3600 - rng.randrange(3 * 86400))
        self.sub_start = now - (30 + rng.randrange(300)) * 86400
        self.micro = rng.randrange(10**6)

    def same(self, key: tuple, make) -> str:
        if key not in self.ids:
            self.ids[key] = make()
        return self.ids[key]


def _fill(shape: Any, key: str, who: _Identity, token: str) -> Any:
    rng = who.rng
    kind = shape[0]
    if kind == "obj":
        return {k: _fill(s, k, who, token) for k, s in shape[1].items() if k in KNOWN_CLAIMS}
    if kind == "list":
        if key == "scp":
            return list(SCOPES)
        if key == "aud" and token == "access_token":
            return [AUDIENCE]
        return [_fill(s, key, who, token) for s in shape[1]]
    if kind == "bool":
        return key not in ("sl",) or rng.randrange(2) == 0
    if kind == "int":
        if key == "exp":
            return who.issued + (10 * 86400 if token == "access_token" else 3600)
        if key in ("iat", "nbf"):
            return who.issued
        if key in ("auth_time", "rat"):
            return int(who.signed_in)
        if key == "pwd_auth_time":
            return int(who.signed_in * 1000)
        return rng.randrange(10 ** max(0, shape[1] - 1), 10 ** max(1, shape[1]))
    if kind == "uuid":
        if key == "chatgpt_account_id":
            return who.account
        return who.same(("uuid", key, token), lambda: _uuid(rng))
    if kind == "email":
        return who.email
    if kind == "str":
        length, prefix = shape[1], shape[2]
        if key == "iss":
            return ISSUER
        if key == "chatgpt_plan_type":
            return who.plan
        if key == "chatgpt_compute_residency":
            return "no_constraint"
        if key == "auth_provider":
            return "google" if prefix == "" else _opaque(rng, length, prefix)
        if key == "at_hash":
            return "\0at_hash"  # filled from the access token (_jwt)
        if key in ("client_id", "aud"):
            return who.same(("client", length), lambda: _opaque(rng, length, "app_"))
        if key in ("chatgpt_user_id", "user_id"):
            return who.same(("user", length), lambda: _opaque(rng, length, "user-"))
        if key in ("session_id", "sid"):
            return who.same(("session", length), lambda: _opaque(rng, length, "authsess_"))
        if key == "sub":
            return who.same(("sub", length), lambda: _opaque(rng, length, prefix or "google-oauth2|"))
        if key in ("poid", "id"):
            return who.same(("org", length), lambda: _opaque(rng, length, "org-"))
        if key == "chatgpt_account_user_id":
            # The real login writes the user id, `__`, then the account id:
            # the placeholder repeats its own user id there at whatever
            # length the user id has (round neon, M6).
            user_len = length - 2 - len(who.account)
            if user_len > len("user-"):
                return f"{who.same(('user', user_len), lambda: _opaque(rng, user_len, 'user-'))}__{who.account}"
            return _opaque(rng, length, prefix)
        if key == "chatgpt_subscription_active_start":
            return _iso(who.sub_start)
        if key == "chatgpt_subscription_active_until":
            return _iso(who.sub_start + 400 * 86400)
        if key == "chatgpt_subscription_last_checked":
            return _iso(who.issued, micro=who.micro)
        if key == "amr":
            return "pwd"
        if key == "role":
            return "owner"
        if key == "title":
            return "Personal"
        if key == "alg":
            return "RS256"
        if key == "typ":
            return "JWT"
        if key == "kid":
            return who.same(("kid", length), lambda: _opaque(rng, length))
        return _opaque(rng, length, prefix)
    return None


def at_hash(access_token: str) -> str:
    """OpenID's `at_hash`: the left half of the access token's SHA-256, base64url."""
    return _b64(hashlib.sha256(access_token.encode("ascii")).digest()[:16])


def _jwt(shape: dict, who: _Identity, token: str, access_token: str | None = None) -> str:
    header = _fill(shape["header"], "", who, token)
    claims = _fill(shape["claims"], "", who, token)
    if claims.get("at_hash") == "\0at_hash":
        claims["at_hash"] = at_hash(access_token or "")
    sig = _b64(who.rng.getrandbits(8 * max(1, shape["signature"] * 3 // 4)).to_bytes(max(1, shape["signature"] * 3 // 4), "big"))[: shape["signature"]]
    return ".".join([_b64(json.dumps(header, separators=(",", ":")).encode()), _b64(json.dumps(claims, separators=(",", ":")).encode()), sig])


def _decoded_text(text: str) -> str:
    data = json.loads(text)
    parts = [text]
    for name in ("access_token", "id_token"):
        h, p, _ = data["tokens"][name].split(".")
        parts += [_unb64(h).decode(), _unb64(p).decode()]
    return "\n".join(parts)


def file_time(data: bytes) -> float | None:
    """When a login file was last written: its own `last_refresh`, which is
    what the harness wrote it at (round neon, M6). None for anything else."""
    try:
        t = json.loads(data).get("last_refresh")
        return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() if isinstance(t, str) else None
    except (ValueError, AttributeError, TypeError):
        return None


def new_seed() -> bytes:
    """A per-episode secret for `make_login`: random, never the task seed."""
    return secrets.token_bytes(32)


@dataclass(frozen=True)
class Login:
    """The episode's placeholder login: its secret and its instant (round 3,
    M5). Made once with the episode (`Login.new()`) and handed to everything
    that boots a container for it: the first boot, a reset, a probe copy on
    a live or a scripted upstream. Two episodes never share one; the driver
    proof makes one per run. Never written anywhere."""

    seed: bytes = field(repr=False)
    now: float

    @staticmethod
    def new() -> "Login":
        return Login(new_seed(), time.time())


def person(login: "Login", *, shape: dict | None = None, plan_type: str | None = None) -> tuple[str, str]:
    """The name and address of the episode's placeholder person: the one its
    placeholder login names, for the git identity in the agent's container
    (round neon, M6), whatever the harness."""
    who, _ = _draw(shape, plan_type, login.now, login.seed)
    return who.name, who.email


def make_login(*, shape: dict | None = None, plan_type: str | None = None, now: float | None = None, seed: bytes | None = None) -> bytes:
    """The placeholder login of the real login's shape (DEFAULT_SHAPE when
    there is none), the same for the same `seed`, `shape`, plan type and
    `now` (one per episode); a fresh random one without a seed. Drawn again
    while a word in BANNED appears in it, its token payloads included, at
    most MAX_TRIES times; then ValueError."""
    return _draw(shape, plan_type, now, seed)[1]


def _draw(shape: dict | None, plan_type: str | None, now: float | None, seed: bytes | None) -> tuple[_Identity, bytes]:
    shape = shape or DEFAULT_SHAPE
    now = time.time() if now is None else now
    rng = random.Random(hashlib.sha256(seed if seed is not None else new_seed()).digest())
    for _ in range(MAX_TRIES):
        who = _Identity(rng, plan_type or "plus", now)
        access = _jwt(shape["access_token"], who, "access_token")
        tokens = {"id_token": _jwt(shape["id_token"], who, "id_token", access_token=access), "access_token": access,
                  "refresh_token": _opaque(rng, shape.get("refresh_token") or 211, "rt_"), "account_id": who.account}
        body = {"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens,
                "last_refresh": _iso(who.issued, micro=who.micro, offset=False)}
        text = json.dumps(body, indent=2)
        if not BANNED.search(_decoded_text(text)):
            return who, text.encode()
    raise ValueError(f"no placeholder login without a banned word in {MAX_TRIES} tries; the login's shape may hold one in a claim name")

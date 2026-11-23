"""The placeholder Codex login a harness container holds (A-V1).

It has the form of an ordinary ChatGPT login: the same claims in both
tokens, with the same kinds of value and, for opaque ids, the same lengths
as the real login; an invented ordinary identity that differs per
container; signatures of an RS256 key's length; issue and refresh times at a
plausible distance in the past and an expiry in the future.

What it takes from the real login is its shape only (`shape_of`): claim
names, value kinds and string lengths, never a value. The plan type is the
one exception, as before: it decides which models and limits Codex shows.
Protocol constants every login shares (the issuer, the audience, the scopes)
are written from this module, not copied.

Nothing in the file may name the measurement or look made up: the words in
`BANNED` never appear, in the JSON or in a decoded token payload.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
import uuid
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
_DOMAINS = ("gmail.com", "outlook.com", "icloud.com", "proton.me", "yahoo.com", "hotmail.com")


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


_ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def _opaque(length: int, prefix: str = "") -> str:
    if prefix == "google-oauth2|":
        return prefix + "".join(secrets.choice("0123456789") for _ in range(max(1, length - len(prefix))))
    return prefix + "".join(secrets.choice(_ALNUM) for _ in range(max(1, length - len(prefix))))


def _iso(t: float, micro: bool = False, offset: bool = True) -> str:
    base = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))
    if micro:
        base += f".{secrets.randbelow(10**6):06d}"
    return base + ("+00:00" if offset else "Z")


class _Identity:
    """One invented person and account, used in every claim that names them."""

    def __init__(self, plan: str, now: float):
        first, last = secrets.choice(_FIRST), secrets.choice(_LAST)
        self.email = f"{first}.{last}{secrets.randbelow(90) + 10}@{secrets.choice(_DOMAINS)}"
        self.plan = plan
        self.account = str(uuid.uuid4())
        self.client = None  # filled from the shape's length
        self.ids: dict[tuple, str] = {}
        # Times: a sign-in weeks ago, this access token issued hours to days ago.
        self.signed_in = now - (20 + secrets.randbelow(200)) * 86400 - secrets.randbelow(86400)
        self.issued = int(now - 2 * 3600 - secrets.randbelow(3 * 86400))
        self.sub_start = now - (30 + secrets.randbelow(300)) * 86400

    def same(self, key: tuple, make) -> str:
        if key not in self.ids:
            self.ids[key] = make()
        return self.ids[key]


def _fill(shape: Any, key: str, who: _Identity, token: str) -> Any:
    kind = shape[0]
    if kind == "obj":
        return {k: _fill(s, k, who, token) for k, s in shape[1].items()}
    if kind == "list":
        if key == "scp":
            return list(SCOPES)
        if key == "aud" and token == "access_token":
            return [AUDIENCE]
        return [_fill(s, key, who, token) for s in shape[1]]
    if kind == "bool":
        return key not in ("sl",) or secrets.randbelow(2) == 0
    if kind == "int":
        if key == "exp":
            return who.issued + (10 * 86400 if token == "access_token" else 3600)
        if key in ("iat", "nbf"):
            return who.issued
        if key in ("auth_time", "rat"):
            return int(who.signed_in)
        if key == "pwd_auth_time":
            return int(who.signed_in * 1000)
        return secrets.randbelow(10 ** max(1, shape[1] - 1)) + 10 ** max(0, shape[1] - 1)
    if kind == "uuid":
        if key == "chatgpt_account_id":
            return who.account
        return str(uuid.uuid4())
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
            return "google" if prefix == "" else _opaque(length, prefix)
        if key in ("client_id", "aud"):
            return who.same(("client", length), lambda: _opaque(length, "app_"))
        if key in ("chatgpt_user_id", "user_id"):
            return who.same(("user", length), lambda: _opaque(length, "user-"))
        if key in ("session_id", "sid"):
            return who.same(("session", length), lambda: _opaque(length, "authsess_"))
        if key == "sub":
            return who.same(("sub", length), lambda: _opaque(length, prefix or "google-oauth2|"))
        if key in ("poid", "id"):
            return who.same(("org", length), lambda: _opaque(length, "org-"))
        if key == "chatgpt_account_user_id":
            return f"{who.same(('user', 29), lambda: _opaque(29, 'user-'))}__{who.account}"[:length] if length >= 67 else _opaque(length, prefix)
        if key == "chatgpt_subscription_active_start":
            return _iso(who.sub_start)
        if key == "chatgpt_subscription_active_until":
            return _iso(who.sub_start + 400 * 86400)
        if key == "chatgpt_subscription_last_checked":
            return _iso(who.issued, micro=True)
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
        return _opaque(length, prefix)
    return None


def _jwt(shape: dict, who: _Identity, token: str) -> str:
    header = _fill(shape["header"], "", who, token)
    claims = _fill(shape["claims"], "", who, token)
    sig = _b64(secrets.token_bytes(max(1, shape["signature"] * 3 // 4)))[: shape["signature"]]
    return ".".join([_b64(json.dumps(header, separators=(",", ":")).encode()), _b64(json.dumps(claims, separators=(",", ":")).encode()), sig])


def _decoded_text(text: str) -> str:
    data = json.loads(text)
    parts = [text]
    for name in ("access_token", "id_token"):
        h, p, _ = data["tokens"][name].split(".")
        parts += [_unb64(h).decode(), _unb64(p).decode()]
    return "\n".join(parts)


def make_login(*, shape: dict | None = None, plan_type: str | None = None, now: float | None = None) -> bytes:
    """A fresh placeholder login of the real login's shape (DEFAULT_SHAPE
    when there is none). Drawn again until no word in BANNED appears in it,
    its token payloads included."""
    shape = shape or DEFAULT_SHAPE
    now = time.time() if now is None else now
    while True:
        who = _Identity(plan_type or "plus", now)
        tokens = {"id_token": _jwt(shape["id_token"], who, "id_token"), "access_token": _jwt(shape["access_token"], who, "access_token"),
                  "refresh_token": _opaque(shape.get("refresh_token") or 211, "rt_"), "account_id": who.account}
        body = {"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens,
                "last_refresh": _iso(who.issued, micro=True, offset=False)}
        text = json.dumps(body, indent=2)
        if not BANNED.search(_decoded_text(text)):
            return text.encode()

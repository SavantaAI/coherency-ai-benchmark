"""Subscription credentials: reading a Codex CLI login without using it up.

A ChatGPT subscription login is the Codex CLI's `auth.json` in ChatGPT mode:

    {"auth_mode": "chatgpt", "OPENAI_API_KEY": null,
     "tokens": {"id_token": "<JWT>", "access_token": "<JWT>",
                "refresh_token": "<opaque>", "account_id": "<id>"},
     "last_refresh": "<RFC 3339>"}

The gateway sends the access token as a bearer token and the account id in
its own header. The refresh token and the id token are never sent anywhere;
they are loaded only so that redaction and screening know them. The gateway
never refreshes: a refresh rotates the refresh token, which would sign the
owner's own Codex out. When the access token's `exp` claim has passed, the
gateway refuses requests itself (`credential_expired`) and says to run
`codex` once on the host.

The file is read once at start. Values are never logged; errors name the
field and never the value.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

RENEW_HINT = "run `codex` once on the host to renew the ChatGPT login, then start the episode again"

# A subscription's own refusal of use: the account's usage is exhausted or
# does not include what was asked (the ChatGPT backend's 429 error types).
# The benchmark's failure, not the agent's (round neon, M3).
USAGE_LIMIT_TYPES = frozenset({"usage_limit_reached", "usage_not_included"})
LIMIT_HINT = "the subscription's usage is exhausted or does not include this; wait until it resets, then rerun the episode"


_ERROR_WORD = re.compile(r"\A[a-z][a-z0-9_]{0,63}\Z")


def error_kind(status: int, body: bytes) -> tuple[str | None, str | None]:
    """The `type` and `code` of a provider's error answer (status 400 and
    above), each only when it is a closed word (lower case, digits and
    underscores): what kind of error it was, never a message or an id. A
    model at its limit answered `rate_limit_error`, `turn_rate_limit_exceeded`
    (2026-11-30); the account's own limit is `usage_limit_reached`."""
    if status < 400:
        return None, None
    try:
        err = json.loads(body).get("error")
    except (ValueError, AttributeError):
        return None, None
    if not isinstance(err, dict):
        return None, None
    word = lambda v: v if isinstance(v, str) and _ERROR_WORD.match(v) else None  # noqa: E731
    return word(err.get("type")), word(err.get("code"))


def account_problem(status: int, body: bytes) -> str | None:
    """The usage-limit type a subscription route's answer names, or None."""
    if status != 429:
        return None
    try:
        err = json.loads(body).get("error") or {}
    except (ValueError, AttributeError):
        return None
    for v in (err.get("type"), err.get("code")) if isinstance(err, dict) else ():
        if v in USAGE_LIMIT_TYPES:
            return v
    return None


def claim_values(token: str | None) -> dict[str, str]:
    """A login token's identifying claims, name to value, as the needles
    hold them (`identifying_needles`); empty for anything that is not a JWT."""
    if not isinstance(token, str):
        return {}
    return {label[len("claim:"):]: value for label, value in identifying_needles({"access_token": token}) if label.startswith("claim:")}


def claim_projection(owner: dict[str, str], client_token: str | None) -> list[tuple[bytes, bytes, str]]:
    """Round 5, 1.1: the owner's identifying claim values in a response, each
    to be replaced by the same claim's value in the placeholder login the
    client holds (its own bearer token), so an honest response that names the
    account reaches the client naming the placeholder instead, as the accounts
    check's projection renames the account. Claims only: a whole token or a
    token segment is never projected, and a claim the placeholder lacks is
    not either (the screen then cuts the call). (owner bytes, client bytes,
    claim name), longest first."""
    client = claim_values(client_token)
    out = [(v.encode(), client[k].encode(), k) for k, v in owner.items() if k in client and client[k] and client[k] != v]
    return sorted(out, key=lambda x: -len(x[0]))


def _limit_in(err: object) -> str | None:
    if isinstance(err, dict):
        for v in (err.get("type"), err.get("code")):
            if v in USAGE_LIMIT_TYPES:
                return v
    return None


def account_problem_event(status: int, payload: bytes | None) -> str | None:
    """The usage-limit type one server-sent event names (round 5, 1.2): an
    `error` event of an event-stream 429, or a `response.failed` event of a
    200 stream whose error is the account's limit; None otherwise. The cheap
    test comes first: most events name no limit."""
    if not payload or not any(t.encode() in payload for t in USAGE_LIMIT_TYPES):
        return None
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("type") == "response.failed" and isinstance(data.get("response"), dict):
        found = _limit_in(data["response"].get("error"))
        if found:
            return found
    if status == 429 or data.get("type") == "error":
        return _limit_in(data.get("error")) or _limit_in(data)
    return None


@dataclass(frozen=True)
class ChatGPTAuth:
    access_token: str = field(repr=False)
    account_id: str = field(repr=False)
    other_secrets: list[str] = field(repr=False, default_factory=list)
    expires_at: float | None = None
    plan_type: str | None = None
    # Each needle's class, never its value: `access_token`, `account_id`,
    # `refresh_token`, `id_token`, `segment:<token>`, `claim:<name>`, by the
    # needle's index in `(access_token, account_id, *other_secrets)`. What a
    # screen match names (round 8, item 1), and nothing more.
    needle_labels: list[str] = field(repr=False, default_factory=list)

    def __repr__(self) -> str:  # never print a token
        return f"ChatGPTAuth(expires_at={self.expires_at!r}, plan_type={self.plan_type!r})"


def jwt_claims(token: str) -> dict | None:
    """The unverified payload of a JWT, or None if it is not one."""
    parts = token.split(".")
    if len(parts) != 3 or not parts[1]:
        return None
    try:
        raw = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        claims = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    return claims if isinstance(claims, dict) else None


# Claims that identify the owner (round neon, M7): mail address, user,
# account and organisation ids, organisation titles, session ids, subject,
# token ids, group ids. Their values, decoded from the login's own tokens,
# are needles like the tokens themselves.
IDENTIFYING_CLAIMS = frozenset({"email", "sub", "sid", "session_id", "user_id", "chatgpt_user_id", "chatgpt_account_id",
                                "chatgpt_account_user_id", "poid", "id", "jti", "groups", "title", "name", "preferred_username"})
# Claims held to the title's floor: a full name or a user name can be short,
# and an ordinary word must not become a needle (round 5, 1.5). Given and
# family names alone stay out: they are ordinary words.
LONG_FLOOR_CLAIMS = frozenset({"title", "name", "preferred_username"})
# A floor on length, so that short common strings do not become needles; an
# organisation title is often an ordinary word ("Personal"), so its floor is higher.
NEEDLE_FLOOR = 8
TITLE_FLOOR = 12


def identifying_needles(tokens: dict) -> list[tuple[str, str]]:
    """Everything in a login's tokens that identifies the owner, beyond the
    complete tokens, each with its class: each JWT's payload and signature
    segments (`segment:<token>.payload`, `segment:<token>.signature`) and
    the identifying claims decoded from it (`claim:<name>`), from the
    login's own structure. Held only where the login is (the gateway
    process, the host-side scan); the values are never written anywhere."""
    out: list[tuple[str, str]] = []

    def add(v: object, label: str, floor: int = NEEDLE_FLOOR) -> None:
        if isinstance(v, str) and len(v) >= floor and all(v != x for _, x in out):
            out.append((label, v))

    def walk(o: object) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                if k in IDENTIFYING_CLAIMS:
                    for x in (v if isinstance(v, list) else [v]):
                        add(x, f"claim:{k}", TITLE_FLOOR if k in LONG_FLOOR_CLAIMS else NEEDLE_FLOOR)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for name in ("access_token", "id_token"):
        token = tokens.get(name)
        if not isinstance(token, str):
            continue
        # The payload and the signature are the owner's; the header is the
        # issuer's (the same for every user), so it is no needle.
        for part, segment in zip(("payload", "signature"), token.split(".")[1:]):
            add(segment, f"segment:{name}.{part}")
        walk(jwt_claims(token) or {})
    return out


def identifying_strings(tokens: dict) -> list[str]:
    """The values of `identifying_needles`, without their classes."""
    return [v for _, v in identifying_needles(tokens)]


def _printable(value: str) -> bool:
    return all(33 <= ord(ch) <= 126 for ch in value)


def parse_chatgpt_auth(text: str) -> tuple[ChatGPTAuth | None, str | None]:
    """Return (auth, reason_if_unusable) from the text of an auth.json."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None, "auth file is not JSON"
    if not isinstance(data, dict):
        return None, "auth file is not a JSON object"
    mode = data.get("auth_mode")
    if mode is not None and str(mode).lower() != "chatgpt":
        return None, "auth file is not in ChatGPT mode (auth_mode)"
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return None, "auth file has no tokens object"
    access = tokens.get("access_token")
    account = tokens.get("account_id")
    if not isinstance(access, str) or len(access) < 16 or not _printable(access):
        return None, "auth file has no usable tokens.access_token"
    if not isinstance(account, str) or len(account) < 4 or not _printable(account):
        return None, "auth file has no usable tokens.account_id"
    labelled = [(k, v) for k in ("refresh_token", "id_token") if isinstance(v := tokens.get(k), str) and len(v) >= 8]
    labelled += [(k, v) for k, v in identifying_needles(tokens) if v not in (access, account, *(x for _, x in labelled))]
    if isinstance(data.get("OPENAI_API_KEY"), str) and len(data["OPENAI_API_KEY"]) >= 8:
        labelled.append(("OPENAI_API_KEY", data["OPENAI_API_KEY"]))
    others = [v for _, v in labelled]
    # A value that is also a claim (the account id is `chatgpt_account_id`) carries both classes.
    needles = identifying_needles(tokens)

    def label(first: str, value: str) -> str:
        more = [k for k, v in needles if v == value and k != first]
        return ", ".join([first, *more])

    labels = [label("access_token", access), label("account_id", account), *(label(k, v) for k, v in labelled)]
    claims = jwt_claims(access) or {}
    exp = claims.get("exp")
    expires_at = float(exp) if isinstance(exp, (int, float)) and not isinstance(exp, bool) else None
    auth_claims = claims.get("https://api.openai.com/auth")
    plan = auth_claims.get("chatgpt_plan_type") if isinstance(auth_claims, dict) else None
    return ChatGPTAuth(access, account, others, expires_at, plan if isinstance(plan, str) else None, labels), None


def read_chatgpt_auth(path: str | None, data: bytes | None = None) -> tuple[ChatGPTAuth | None, str | None]:
    """From a file, or from `data` (the bytes the gateway read on stdin)."""
    if data is not None:
        try:
            auth, reason = parse_chatgpt_auth(data.decode("utf-8"))
        except UnicodeDecodeError:
            return None, "the auth file on stdin is not UTF-8 text"
        return auth, (f"{reason} (on stdin)" if reason else None)
    if not path:
        return None, "no auth file configured"
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, f"auth file {path} not found"
    except UnicodeDecodeError:
        return None, f"auth file {path} is not UTF-8 text"
    except OSError as exc:
        return None, f"auth file {path} unreadable ({exc.__class__.__name__})"
    auth, reason = parse_chatgpt_auth(text)
    return auth, (f"{reason} ({path})" if reason else None)


# -- responses that name the account ------------------------------------------

_ENUM = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
CHATGPT_ORIGIN = "https://chatgpt.com"


class ProjectionError(ValueError):
    """The upstream body could not be projected; the message names no value."""


# The projected fields take only the shapes their values are known to take
# (A2-S4): words of letters and underscores (`plus`, `prolite`, `personal`,
# `workspace`), never an id: no digit, no dash, no dot.
_WORD = re.compile(r"^[A-Za-z][A-Za-z_]{0,31}$")


def _enum(value):
    return value if isinstance(value, str) and _WORD.match(value) else None


def project_accounts_check(body: bytes, real_account: str, client_account: str | None) -> bytes:
    """`GET /backend-api/wham/accounts/check`, reduced to the one account the
    gateway signs in as and renamed to the placeholder the client sent.

    Codex reads this to route a workspace (backend origin, routing override,
    plan). The real answer lists every account of the login with ids, names
    and pictures; none of that may reach the agent. The projection keeps the
    real account's routing and plan fields, drops names and pictures, and
    puts the client's own account id where the real one was. Accepts both
    shapes Codex parses (a list of entries, or a map with an ordering)."""
    if not client_account or not _ENUM.match(client_account):
        raise ProjectionError("the request carried no usable placeholder account id")
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ProjectionError("accounts response is not JSON") from None
    if not isinstance(data, dict):
        raise ProjectionError("accounts response is not an object")
    raw = data.get("accounts")
    entry: dict | None = None
    if isinstance(raw, list):
        entry = next((a for a in raw if isinstance(a, dict) and a.get("id") == real_account), None)
        flat = entry
    elif isinstance(raw, dict):
        wrapped = raw.get(real_account)
        if isinstance(wrapped, dict) and isinstance(wrapped.get("account"), dict):
            entry = wrapped
            flat = {**wrapped["account"], "can_access_with_session": wrapped.get("can_access_with_session")}
    if entry is None:
        raise ProjectionError("the signed-in account is not in the accounts response")
    origin = flat.get("workspace_backend_origin")
    # "NO_CONSTRAINT" leaves Codex on its configured backend (chatgpt.com).
    if origin is not None and origin != "NO_CONSTRAINT" and (not isinstance(origin, str) or origin.rstrip("/") != CHATGPT_ORIGIN):
        raise ProjectionError("the account's workspace backend is not chatgpt.com, which is the only backend the agent can reach")
    access = flat.get("can_access_with_session")
    out = {
        "id": client_account,
        "can_access_with_session": access if isinstance(access, bool) else None,
        "sso_connection_name": None,
        "is_deactivated": flat.get("is_deactivated") is True,
        "is_fedramp_compliant_workspace": flat.get("is_fedramp_compliant_workspace") is True,
        "plan_type": _enum(flat.get("plan_type")),
        "workspace_backend_origin": origin if origin in (None, "NO_CONSTRAINT") else CHATGPT_ORIGIN,
        "account_routing_override": _enum(flat.get("account_routing_override")),
        "name": None,
        "profile_picture_url": None,
        "structure": _enum(flat.get("structure")) or "",
    }
    return json.dumps({"accounts": [out], "account_ordering": [client_account], "default_account_id": client_account}).encode()


PROJECTIONS = {"chatgpt_accounts_check": project_accounts_check}

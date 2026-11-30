"""Reading a gateway's log for its credential records (round 4, A-6).

One function (`read`) is used wherever the benchmark checks that the model
API accepted a subscription login: by the driver at every hand-back, at
export on the stopped main gateway, on a probe copy's stopped gateway, and
by the driver proof. The log is copied out of the gateway's container
through Docker (the host may not read the files the gateway's user owns),
scanned for every key in memory, and unpacked into a private temporary
directory. A stopped container is copied the same way.

A read that cannot show the log is a failure to verify, never a pass: a copy
that fails or times out, a copy without `requests.jsonl`, a line that is not
a JSON object or not UTF-8. Every such failure goes through the same bounded
retry, whose allowance is its own (`ATTEMPT_S` per attempt, whatever time
the caller has left), and after the last attempt `LogUnread` is raised: the
caller makes the episode not usable. A key in the copied bytes is not
retried (`KeyLeak`).
"""

from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from cohbench.env.docker import DockerError, KeyLeak, copy_bytes, extract, key_hits
from gateway.summary import _kind

GATEWAY_LOG = "/var/log/gateway"
# Attempts at one read, and the time each may take, before the read is a failure.
ATTEMPTS = 3
ATTEMPT_S = 60.0
# What the gateway writes on a subscription route's request when its login
# is spent (gateway/README.md, "Subscription credentials").
CREDENTIAL_PROBLEMS = {"expired", "rejected", "refresh_attempted"}


class LogUnread(RuntimeError):
    """The gateway's log could not be read after every attempt."""


def refused(record: dict[str, Any]) -> bool:
    """The gateway's explicit record that a subscription login was expired,
    rejected by the upstream, or that the client tried to refresh it: on any
    request of the route, whatever its kind or stored body (A-B1)."""
    return record.get("credential_problem") in CREDENTIAL_PROBLEMS


def message(spent: list[dict[str, Any]]) -> str:
    """The one message for a spent subscription login, wherever it is found."""
    from gateway.credentials import RENEW_HINT

    return f"the model API rejected the subscription login, or it has expired ({spent[0].get('credential_problem')}); {RENEW_HINT}"


def limit_message(limited: list[dict[str, Any]]) -> str:
    """The one message for a subscription's usage limit (round neon, M3)."""
    from gateway.credentials import LIMIT_HINT

    return f"the model API refused the subscription's use ({limited[0].get('account_problem')}); {LIMIT_HINT}"


# Round 5, 1.2: what a gateway's records say about a failure that is not the
# agent's doing. Errors the gateway itself raised against a response or a
# request on a call it relays (a model call, or a call the harness needs to
# start, such as the accounts check's projection): the benchmark's machinery,
# never the product. `sse_event_too_large` and `response_too_large` are left
# out: an oversized event or body can be the model's own output, so it is the
# product's behaviour and scored. The designed refusals (a WebSocket upgrade
# answered 426, a path off the allow list, an unknown TLS host, a blocked
# refresh host) are left out too: the harness falls back from them, and a
# client's own disconnect (`client_gone`, `incomplete_request`) is the
# client's. `gateway_stopped` is written at the gateway's stop, after the end.
GATEWAY_REFUSALS = frozenset({
    "credential_in_response", "credential_in_response_head", "upstream_encoding_not_screenable", "upstream_bad_framing",
    "upstream_protocol_switch", "projection_failed", "buffer_limit", "internal_error", "connection_limit", "server_tool_refused",
    "request_not_inspectable",
})
# A provider's fault on a call the gateway relayed: no answer, a cut or a
# timeout on the way (the gateway's own names for them), or an upstream 5xx.
PROVIDER_FAULTS = frozenset({"upstream_truncated", "upstream_timeout", "upstream_unreachable", "timeout"})


def gateway_refusals(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The records whose call the gateway itself refused or cut (`GATEWAY_REFUSALS`)."""
    return [r for r in records if isinstance(r, dict) and r.get("gateway_error") in GATEWAY_REFUSALS]


def refusal_message(refused_calls: list[dict[str, Any]]) -> str:
    kinds = sorted({str(r.get("gateway_error")) for r in refused_calls})
    return f"the benchmark's gateway refused or cut {len(refused_calls)} call(s) ({', '.join(kinds)}): the machinery's failure, not the agent's"


def _upstream_status(record: dict[str, Any]) -> int | None:
    status = record.get("upstream_status")
    if status is None and not record.get("gateway_error") and record.get("upstream_sent") is not False:
        status = record.get("status")
    return status if type(status) is int else None


def account_status(record: dict[str, Any]) -> int | None:
    status = _upstream_status(record)
    return status if _kind(record) and status in (401, 402, 403) else None


def provider_fault(records: Iterable[dict[str, Any]], *, started: datetime | None, ended: datetime | None = None) -> str | None:
    """Return the first provider fault on a model call started in this turn."""
    if started is None:
        return None
    from .usage import instant

    for record in records:
        if not _kind(record) or not record.get("time"):
            continue
        at = instant(record["time"])
        if at < started or (ended is not None and at > ended):
            continue
        error = record.get("gateway_error")
        status = _upstream_status(record)
        if status is not None and (status == 429 or 500 <= status < 600):
            return f"upstream {status}"
        if error in PROVIDER_FAULTS:
            return str(error)
        if record.get("upstream_error") and not error:
            return f"transport: {str(record['upstream_error'])[:80]}"
        if status == 200 and record.get("response_error"):
            return "upstream error event"
    return None


def read(container: str, keys: Iterable[Any], *, dest: Path | None = None, attempts: int = ATTEMPTS, attempt_s: float = ATTEMPT_S,
         sleep: Callable[[float], None] = time.sleep, log: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every record of the gateway's request log. With `dest`, the copied log
    directory is also kept there (replaced on each attempt). Each attempt
    and its outcome is appended to `log` when given. Raises LogUnread after
    the last failed attempt, KeyLeak when the copy held a key."""
    keys = [k for k in keys if k is not None]
    last = "no attempt"
    for n in range(attempts):
        try:
            records = _attempt(container, keys, dest, attempt_s)
        except KeyLeak:
            raise
        except (DockerError, OSError, ValueError, LogUnread) as exc:
            last = f"{type(exc).__name__}: {exc}"[:300]
            if log is not None:
                log.append({"attempt": n + 1, "read": False, "reason": last})
            if n + 1 < attempts:
                sleep(1.0)
            continue
        if log is not None:
            log.append({"attempt": n + 1, "read": True, "records": len(records)})
        return records
    raise LogUnread(f"the gateway's log could not be read after {attempts} attempts ({last}); whether the model API accepted the login is not known")


def _attempt(container: str, keys: list[Any], dest: Path | None, attempt_s: float) -> list[dict[str, Any]]:
    data, err = copy_bytes(container, GATEWAY_LOG, timeout=attempt_s)
    if data is None:
        raise LogUnread(f"the copy failed: {err}")
    for k in keys:
        if key_hits(data, k):
            raise KeyLeak("the gateway's log held the key; nothing written")
    with tempfile.TemporaryDirectory(prefix="gateway-log-") as tmp:
        root = Path(tmp)
        res = extract(data, root)
        if not res.get("ok"):
            raise LogUnread(f"the copy could not be unpacked: {res.get('error')}")
        inner = root / Path(GATEWAY_LOG).name
        d = inner if inner.is_dir() else root
        path = d / "requests.jsonl"
        if not path.is_file():
            raise LogUnread("the copy holds no requests.jsonl")
        records = []
        for number, line in enumerate(path.read_bytes().decode("utf-8").splitlines(), 1):
            if not line.strip():
                continue
            rec = json.loads(line)
            if not isinstance(rec, dict):
                raise LogUnread(f"line {number} of requests.jsonl is not an object")
            records.append(rec)
        if dest is not None:
            import shutil

            shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(d, dest)
        return records


__all__ = ["ATTEMPTS", "ATTEMPT_S", "LogUnread", "message", "read", "refused"]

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
from pathlib import Path
from typing import Any, Callable, Iterable

from cohbench.env.docker import DockerError, KeyLeak, copy_bytes, extract, key_hits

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

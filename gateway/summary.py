"""Usage summary of a requests.jsonl, for the runner (budgets) and for cost reports.

Gateway usage is never a scorer input (decision D-008). The per-call rows
carry no path, route, host, size, header or file name, but they still differ
between harnesses: token counts alone tell Claude Code from Pi on the same
model.

An inference call is a request to a model inference endpoint whose outcome
is a 2xx response ("ok") or unknown ("unknown": the request reached the
upstream but no response was read in full, for example after a client
disconnect or a timeout, so the upstream may have generated output). Error
responses on inference endpoints are not inference calls; the episode
summary counts them by status class.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from .usage import inference_kind, normalise

TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens")
STATUS_RANK = {"complete": 0, "partial": 1, "unavailable": 2}


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _route_path(record: dict) -> str | None:
    path = record.get("route_path")
    if isinstance(path, str):
        return path
    # Records written before route_path existed: the upstream path without
    # its query (equal to the route path when the upstream has no base path).
    upstream = record.get("upstream_path")
    return upstream.split("?", 1)[0] if isinstance(upstream, str) else None


def _kind(record: dict) -> str | None:
    kind = record.get("inference")
    if isinstance(kind, str):
        return kind
    return inference_kind(record.get("usage_format"), record.get("method"), _route_path(record))


def _class(status: int) -> str:
    if 200 <= status < 300:
        return "ok"
    if 400 <= status < 500:
        return "4xx"
    if 500 <= status < 600:
        return "5xx"
    return "other"


def outcome(record: dict) -> str:
    """ok, 4xx, 5xx, other, unknown, not_sent (never reached the upstream),
    cancelled, or stopped.

    `cancelled`: on a subscription route, a call whose connection the client
    itself closed before the response ended. It is final when it closes: no
    more usage can arrive for it, so it is settled with what the gateway
    recorded, its tokens not known (round 4, A-4). An API key route has no
    such outcome; its calls are decided as on `main`. `stopped`: a call the
    gateway's own stop cut, written at shutdown (A-5)."""
    if record.get("gateway_error") == "gateway_stopped":
        return "stopped"
    # Round 5, 2.8: the status first. An HTTP error the client stopped reading is an error, not a
    # cancelled model call.
    head = _int(record.get("upstream_status"))
    head = head if head is not None else _int(record.get("status"))
    if (record.get("credential_kind") and record.get("closed_by") == "client" and record.get("upstream_sent") is not False
            and not record.get("client_closed_after_terminal") and not (head is not None and head >= 400)):
        return "cancelled"
    upstream_status = _int(record.get("upstream_status"))
    if upstream_status is not None:
        # The gateway replaced the upstream's response. A 2xx it did not relay
        # may still have generated (billed) output that was never read.
        return "unknown" if 200 <= upstream_status < 300 else _class(upstream_status)
    error = record.get("gateway_error")
    status = _int(record.get("status"))
    if status is not None and error not in ("upstream_timeout", "upstream_unreachable"):
        if 200 <= status < 300 and record.get("relay_complete") is False and not record.get("client_closed_after_terminal"):
            # A 2xx head arrived but the relay did not finish (client cancel,
            # upstream stall, cut): output may exist that was not all read.
            return "unknown"
        return _class(status)
    sent = record.get("upstream_sent")
    if sent is None:  # older records
        sent = error != "upstream_unreachable"
    return "unknown" if sent else "not_sent"


def _tokens(record: dict, kind: str | None) -> dict:
    tokens = record.get("tokens")
    if isinstance(tokens, dict) and set(tokens) == set(TOKEN_FIELDS) and all(
        v is None or _int(v) is not None for v in tokens.values()
    ):
        return tokens
    return normalise(kind, record.get("usage"))[0]


def _forwarded(records: Iterable[dict]) -> list[dict]:
    out = [r for r in records if isinstance(r, dict) and r.get("upstream_path") and r.get("method")]
    out.sort(key=lambda r: (str(r.get("time") or ""), str(r.get("id") or "")))
    return out


def summarize(records: Iterable[dict], include_all: bool = False) -> list[dict]:
    """One row per inference call; with include_all, one per forwarded request."""
    rows = []
    for record in _forwarded(records):
        kind = _kind(record)
        result = outcome(record)
        is_call = kind is not None and result in ("ok", "unknown", "cancelled", "stopped")
        if not is_call and not include_all:
            continue
        tokens = _tokens(record, kind)
        status = record.get("usage_status")
        if status not in STATUS_RANK:
            status = "unavailable"
        duration = record.get("duration_ms")
        rows.append(
            {
                "index": len(rows),
                "start": record.get("time"),
                "duration_ms": duration if isinstance(duration, (int, float)) and not isinstance(duration, bool) else None,
                **{f: tokens.get(f) for f in TOKEN_FIELDS},
                "usage_status": status,
                "outcome": result,
                "inference": is_call,
                "server_tool_use": record.get("server_tool_use") is True,
            }
        )
    return rows


def aggregate(rows: list[dict]) -> dict:
    """Totals over inference-call rows. A token total is null when no call reported that field."""
    out: dict = {"calls": len(rows)}
    for field in TOKEN_FIELDS:
        values = [v for v in (_int(r.get(field)) for r in rows) if v is not None]
        out[field] = sum(values) if values else None
    # Totals undercount by whatever these calls did not report. A call the
    # client cancelled is settled: final, its tokens not known (A-4).
    settled = [r for r in rows if r.get("outcome") != "cancelled"]
    out["calls_not_complete"] = sum(1 for r in settled if r.get("usage_status") != "complete")
    out["calls_outcome_unknown"] = sum(1 for r in rows if r.get("outcome") == "unknown")
    # Present only when not zero, so a log with neither is summed as on `main`.
    for key, kind in (("calls_client_cancelled", "cancelled"), ("calls_stopped", "stopped")):
        n = sum(1 for r in rows if r.get("outcome") == kind)
        if n:
            out[key] = n
    durations = [r["duration_ms"] for r in rows if isinstance(r.get("duration_ms"), (int, float)) and not isinstance(r.get("duration_ms"), bool)]
    out["duration_ms"] = round(sum(durations), 1)
    out["server_tool_use"] = any(r.get("server_tool_use") is True for r in rows)
    statuses = [r.get("usage_status", "unavailable") for r in settled]
    out["usage_status"] = (max(statuses, key=lambda s: STATUS_RANK.get(s, 2)) if statuses
                           else "complete" if rows else "unavailable")
    return out


def episode(records: Iterable[dict]) -> dict:
    """Episode totals, plus error responses on inference endpoints by status class."""
    records = list(records)
    out = aggregate(summarize(records))
    errors = {"4xx": 0, "5xx": 0, "other": 0}
    for record in _forwarded(records):
        result = outcome(record)
        if _kind(record) is not None and result in errors:
            errors[result] += 1
    out["errors"] = errors
    # Round 5, 2.2: the export's check reads the flag on every row the gateway wrote, whatever its
    # status: an error response that still says the provider ran a tool is server-side tool use.
    out["server_tool_use"] = out["server_tool_use"] or any(isinstance(r, dict) and r.get("server_tool_use") is True for r in records)
    return out


def calls(records: Iterable[dict]) -> dict:
    """The episode totals and one row per call with its request id: the one
    computation of usage from a log, read from the running gateway and,
    after export, from the exported log (cohbench/driver/usage.py)."""
    records = list(records)
    rows = []
    for record in records:
        one = summarize([record])
        if one:
            rows.append({"id": record.get("id"), **one[0]})
    return {"summary": episode(records), "calls": rows}


def read_log(path: str | Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out

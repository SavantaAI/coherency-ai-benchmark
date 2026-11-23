"""Settle gateway calls canceled by a recorded driver interrupt.

Only the main gateway's accounting rows are returned to the host. While the
episode runs, the log is parsed inside the gateway; after export, the
exported copy is parsed on the host with the same code. No request bodies or headers are returned;
configuration and key files are not opened.
"""

import json
import sys
from datetime import datetime, timedelta

from cohbench.env.docker import DockerError

TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens")

# Runs inside the gateway so its private log bind mount stays there. Return
# only usage fields and the request id needed to identify a canceled call.
READ_USAGE = '''
import json
from pathlib import Path
from gateway.summary import calls, read_log
path = Path("/var/log/gateway/requests.jsonl")
print(json.dumps(calls(read_log(path) if path.exists() else [])))
'''


def read_calls(env):
    """The running gateway's calls (`gateway.summary.calls`); after export,
    those of the exported log (`env.final_calls`), which holds every call."""
    final = getattr(env, "final_calls", None)
    if final is not None:
        return final
    proc = env.site.gateway.exec(["python", "-c", READ_USAGE], check=False, timeout=60)
    if proc.returncode:
        raise DockerError(f"gateway usage rows failed ({proc.returncode}): {proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout)


def exported_calls(log_dir):
    """`gateway.summary.calls` over an exported gateway log directory."""
    from pathlib import Path

    from cohbench.env.site import REPO_ROOT

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from gateway.summary import calls, read_log

    path = Path(log_dir) / "requests.jsonl"
    return calls(read_log(str(path)) if path.exists() else [])


def instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _open_at(call, at):
    """Whether the call's connection was open at the instant `at`."""
    if not call.get("start"):
        return False
    start = instant(call["start"])
    if call.get("closed_at"):
        end = instant(call["closed_at"])
    elif isinstance(call.get("duration_ms"), (int, float)):
        end = start + timedelta(milliseconds=call["duration_ms"])
    else:
        return start <= at
    return start <= at < end


def cut_by_steer(call, steers, *, conversations=None, calls=()):
    """The steer that cut this call, or None. The call's connection was open
    at the steer (it started before it), and the client closed that
    connection after the steer, before the response ended (outcome
    unknown); no time window decides it (A-B3). It also belongs to the
    steered conversation (A2-B2): a steer names its conversations (the main
    thread's harness thread ids); when the call names its own, they must
    match; when it names none, it is settled only if it was the single call
    open at the steer. A steer is an instant (UTC) or {"at", "conversations"}."""
    if call.get("outcome") != "unknown" or call.get("closed_by") != "client" or not call.get("start") or not call.get("closed_at"):
        return None
    start, closed = instant(call["start"]), instant(call["closed_at"])
    for s in steers:
        at = s["at"] if isinstance(s, dict) else s
        if not start <= instant(at) < closed:
            continue
        convs = set((s.get("conversations") if isinstance(s, dict) else None) or conversations or ())
        if call.get("conversation") is not None and convs:
            if call["conversation"] in convs:
                return at
            continue
        if sum(_open_at(c, instant(at)) for c in calls) == 1:
            return at
    return None


def settled_usage(snapshot, interrupts, steers=()):
    """Unknown-outcome calls overlapping a confirmed interrupt, or cut by
    the client after a steer the driver sent (`cut_by_steer`), are settled.

    A completed call with missing usage is still incomplete. So is an
    unknown-outcome call that ended before, or started after, the interrupt,
    and one that started after a steer. Tokens remain exactly what the
    gateway recorded, with zero charged for a canceled call that recorded
    none.
    """
    summary, calls = snapshot["summary"], snapshot["calls"]
    cancelled = []
    pending = []
    for call in calls:
        start = instant(call["start"]) if call.get("start") else None
        duration = call.get("duration_ms")
        end = start + timedelta(milliseconds=duration) if start is not None and isinstance(duration, (int, float)) else None
        window = next((w for w in interrupts if start is not None and end is not None
                       and start <= instant(w["end"]) and end >= instant(w["start"])), None)
        steer = cut_by_steer(call, steers, calls=calls)
        if steer is not None:
            window = {"steer": steer}
        if window is not None and call.get("outcome") == "unknown":
            cancelled.append({"id": call.get("id"), "start": call["start"], "interrupt": window,
                              **{k: call.get(k) for k in TOKEN_FIELDS}})
        else:
            pending.append(call)
    out = {**summary, "recorded": dict(summary), "runner_cancelled_calls": cancelled,
           "interrupts": list(interrupts), "steers": list(steers)}
    out["calls_not_complete"] = sum(c.get("usage_status") != "complete" for c in pending)
    out["usage_status"] = "complete" if out["calls_not_complete"] == 0 else summary.get("usage_status", "unavailable")
    if cancelled and not pending:
        for key in TOKEN_FIELDS:
            if out.get(key) is None:
                out[key] = 0
    return out

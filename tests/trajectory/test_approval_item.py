"""Round 8: T3's `approval_request` item, which the trajectory unit did not
map (the pilot's export was refused for it), is an audit event: in the full
trajectory, never in the scorer's view."""

from __future__ import annotations

from cohbench.trajectory import Hints, Segment, t3, validate
from cohbench.trajectory.adapters import CodexProfile
from cohbench.trajectory.view import scorer_view

from . import mini
from .conftest import run

REQ = "runtime-request:provider:codex:approval-1"


def _norm(status):
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 7)
    approval = mini.item(r, "approval_request", 2, 3, status=status, requestId=REQ, requestKind="command",
                         prompt="/bin/bash -lc 'trap \"rm -rf $t\" EXIT'")
    approval["nativeItemRef"] = None
    items = [mini.user(r, 0, "go"), approval, mini.command(r, 3, 4, "true", "", title=None), mini.assistant(r, 6, "Done.")]
    obj = mini.export([(th, [r], items)])
    obj["threads"][0]["runtimeRequests"] = [{"id": REQ, "kind": "command", "status": "resolved", "createdAt": mini.ts(2), "resolvedAt": mini.ts(3)}]
    r["threadId"] = th["id"]
    return run([Segment(t3.from_export(obj))], CodexProfile(), Hints())


def test_an_approval_request_is_an_audit_event_and_stays_out_of_the_scorer_s_view():
    res = _norm("completed")
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    (a,) = [e for e in res.trajectory.events if e["type"] == "approval"]
    assert (a["kind"], a["status"], a["turn"]) == ("command", "ok", 1)
    assert not [e for e in res.trajectory.events if e["type"] == "unknown"]
    view = scorer_view(res.trajectory)
    assert not [e for e in view.events if e["type"] in ("approval", "unknown")]
    assert [e["text"] for e in view.events if e["type"] == "to_user"] == ["Done."]


def test_an_approval_cancelled_or_accepted_maps_its_status():
    assert [e["status"] for e in _norm("cancelled").trajectory.events if e["type"] == "approval"] == ["cancelled"]
    assert [e["status"] for e in _norm("accepted").trajectory.events if e["type"] == "approval"] == ["ok"]

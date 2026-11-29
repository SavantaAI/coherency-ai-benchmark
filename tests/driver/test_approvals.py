"""Round 8: an approval request nobody answers. The pilot's `routing-h80-s3-A`
sat an hour on Codex's request to run a command with an `rm -rf` trap,
until its time budget, and export refused the unmapped item. The driver now
approves at once, records it, and ends the episode at once when it cannot."""

from __future__ import annotations

import time

import pytest

REQ = "runtime-request:approval-1"


def _proj(status="pending"):
    run = {"id": "run-1", "status": "running", "ordinal": 1}
    item = {"id": "turn-item:approval-1", "type": "approval_request", "requestId": REQ, "requestKind": "command", "status": "waiting",
            "runId": "run-1", "startedAt": "2026-11-30T00:00:01Z", "ordinal": 3, "prompt": "/bin/bash -lc 'rm -rf \"$tmp\"'"}
    return {"runs": [run], "turnItems": [item], "runtimeRequests": [{"id": REQ, "kind": "command", "status": status}], "messages": []}


def test_a_pending_approval_is_listed_never_a_hand_back_and_never_idle():
    from cohbench.driver import turns

    st = turns.busy_state({"t": _proj()}, "t")
    assert [(t, i["requestId"]) for t, i in st["approvals"]] == [("t", REQ)] and st["requests"] == [] and not st["idle"]
    assert turns.busy_state({"t": _proj("resolved")}, "t")["approvals"] == []


class _T3:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def approve(self, tid, rid, **kw):
        self.calls.append((tid, rid))
        if self.fail:
            raise RuntimeError("the dispatch was refused")
        return {"request_id": rid}


def _ep(t3):
    from cohbench.driver.episode import Episode

    ep = Episode.__new__(Episode)
    ep.t3, ep.failure = t3, None
    return ep


def test_the_driver_approves_at_once_records_it_and_answers_each_request_once():
    from cohbench.driver import turns

    t3 = _T3()
    ep = _ep(t3)
    pending = turns.busy_state({"t": _proj()}, "t")["approvals"]
    ep._approve(pending, time.monotonic() + 30)
    ep._approve(pending, time.monotonic() + 30)  # the next poll may still see it pending: not answered twice
    assert t3.calls == [("t", REQ)]
    assert [(a["kind"], a["decision"], a["request_id"]) for a in ep.approvals] == [("command", "accept", REQ)]
    import inspect

    from cohbench.driver.episode import Episode

    assert 'self._approve(st["approvals"], fin)' in inspect.getsource(Episode.wait)


def test_an_approval_that_cannot_be_answered_ends_the_episode_at_once_as_a_rerun():
    from cohbench.driver import turns
    from cohbench.driver.episode import ApprovalUnanswered

    ep = _ep(_T3(fail=True))
    with pytest.raises(ApprovalUnanswered) as e:
        ep._approve(turns.busy_state({"t": _proj()}, "t")["approvals"], time.monotonic() + 30)
    assert e.value.end_reason == "approval_unanswered" and ep.failure and ep.approvals[0]["error"]
    from cohbench.scoring.score import RERUN_REASONS

    assert "approval_unanswered" in RERUN_REASONS


def test_the_run_manifest_counts_the_approvals_by_kind(tmp_path):
    import json

    from cohbench.runner.record import approvals_recorded

    (tmp_path / "episode.json").write_text(json.dumps({"approvals": [{"kind": "command"}, {"kind": "command"}, {"kind": "file_change", "error": "x"}]}))
    assert approvals_recorded(tmp_path) == {"count": 3, "kinds": {"command": 2, "file_change": 1}, "unanswered": 1}
    assert approvals_recorded(tmp_path / "none") == {"count": 0, "kinds": {}, "unanswered": 0}

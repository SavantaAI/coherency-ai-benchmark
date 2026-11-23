"""Accounting for calls canceled by the runner's confirmed interrupts."""

from copy import deepcopy

import pytest

from cohbench.driver.usage import TOKEN_FIELDS, settled_usage


WINDOW = {"start": "2026-11-22T12:00:35Z", "end": "2026-11-22T12:00:37Z"}


def call(name="cancelled", *, start="2026-11-22T12:00:30Z", duration_ms=6000, status="unavailable", outcome="unknown", tokens=None):
    return {"id": name, "start": start, "duration_ms": duration_ms, "usage_status": status, "outcome": outcome,
            **{k: tokens for k in TOKEN_FIELDS}}


def snapshot(*calls):
    bad = sum(c["usage_status"] != "complete" for c in calls)
    return {"calls": list(calls), "summary": {"calls": len(calls), "calls_not_complete": bad,
            "usage_status": "unavailable" if bad else "complete",
            **{k: sum(c[k] or 0 for c in calls) if any(c[k] is not None for c in calls) else None for k in TOKEN_FIELDS}}}


@pytest.mark.parametrize("tokens", [None, 23])
def test_cancelled_call_is_settled_with_its_recorded_tokens(tokens):
    raw = snapshot(call(tokens=tokens))
    before = deepcopy(raw)
    effective = settled_usage(raw, [WINDOW])
    assert effective["calls_not_complete"] == 0 and effective["usage_status"] == "complete"
    assert all(effective[k] == (tokens or 0) for k in TOKEN_FIELDS)
    assert effective["recorded"] == before["summary"] and raw == before
    assert effective["runner_cancelled_calls"][0]["id"] == "cancelled"
    assert effective["interrupts"] == [WINDOW]


@pytest.mark.parametrize("other", [
    call("earlier", start="2026-11-22T12:00:20Z", duration_ms=5000),
    call("later", start="2026-11-22T12:00:38Z"),
    call("completed", outcome="ok", status="partial"),
    call("unknown-time", duration_ms=None),
])
def test_unrelated_incomplete_calls_still_need_usage(other):
    raw = snapshot(call(tokens=7), other)
    effective = settled_usage(raw, [WINDOW])
    assert effective["calls_not_complete"] == 1 and effective["usage_status"] == "unavailable"
    assert [r["id"] for r in effective["runner_cancelled_calls"]] == ["cancelled"]
    assert all(effective[k] == 7 for k in TOKEN_FIELDS)


def test_interrupt_does_not_change_complete_usage_totals():
    raw = snapshot(call(tokens=7), call("complete", status="complete", outcome="ok", tokens=23))
    effective = settled_usage(raw, [WINDOW])
    assert effective["usage_status"] == "complete" and effective["calls_not_complete"] == 0
    assert all(effective[k] == raw["summary"][k] == 30 for k in TOKEN_FIELDS)


def test_unknown_outcome_without_an_interrupt_is_not_settled():
    effective = settled_usage(snapshot(call()), [])
    assert effective["calls_not_complete"] == 1 and effective["usage_status"] == "unavailable"
    assert effective["runner_cancelled_calls"] == []


# ----- A-B3: a call the client cut after a steer -----------------------------

STEER = "2026-11-22T12:00:33Z"


def cut(name, *, start="2026-11-22T12:00:30Z", closed_at="2026-11-22T12:00:33.400Z", closed_by="client", duration_ms=1000):
    # The gateway's logged duration can end before the steer even though the
    # connection stayed open until the client cut it.
    return {**call(name, start=start, duration_ms=duration_ms), "closed_by": closed_by, "closed_at": closed_at}


def test_a_call_open_at_the_steer_and_closed_by_the_client_after_it_is_settled():
    effective = settled_usage(snapshot(cut("cut")), [], [STEER])
    assert effective["usage_status"] == "complete" and [c["id"] for c in effective["runner_cancelled_calls"]] == ["cut"]
    assert effective["runner_cancelled_calls"][0]["interrupt"] == {"steer": STEER}


@pytest.mark.parametrize("other", [
    cut("started after the steer", start="2026-11-22T12:00:34Z", closed_at="2026-11-22T12:00:35Z"),
    cut("closed before the steer", closed_at="2026-11-22T12:00:32Z"),
    cut("closed by the gateway", closed_by=None),
    {**call("no close record", duration_ms=600000)},
])
def test_no_time_window_settles_an_unrelated_call(other):
    effective = settled_usage(snapshot(other), [], [STEER])
    assert effective["runner_cancelled_calls"] == [] and effective["calls_not_complete"] == 1

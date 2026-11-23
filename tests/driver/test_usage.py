"""Accounting for calls canceled by the runner's confirmed interrupts."""

from copy import deepcopy

import pytest

from cohbench.driver.usage import TOKEN_FIELDS, settled_usage


WINDOW = {"start": "2026-11-22T12:00:35Z", "end": "2026-11-22T12:00:37Z"}


def call(name="cancelled", *, start="2026-11-22T12:00:30Z", duration_ms=6000, status="unavailable", outcome="unknown", tokens=None):
    return {"id": name, "start": start, "duration_ms": duration_ms, "usage_status": status, "outcome": outcome,
            **{k: tokens for k in TOKEN_FIELDS}}


def snapshot(*calls, starts=None):
    """A gateway reading; its start rows are the calls' own unless given."""
    bad = sum(c["usage_status"] != "complete" for c in calls)
    starts = [{"id": c["id"], "time": c["start"], "conversation": c.get("conversation")} for c in calls] if starts is None else starts
    return {"calls": list(calls), "starts": starts, "summary": {"calls": len(calls), "calls_not_complete": bad,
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


# ----- A2-B2: only a call of the steered conversation ------------------------

STEER_MAIN = {"at": STEER, "conversations": ["01a2-main"]}


def test_a_steer_settles_only_a_call_of_its_own_conversation():
    """A main-thread steer does not settle a child thread's call cut at the
    same time: the gateway records each call's conversation (Codex's
    thread-id header) and the steer names the main thread's."""
    main, child = {**cut("main"), "conversation": "01a2-main"}, {**cut("child"), "conversation": "01a2-child"}
    effective = settled_usage(snapshot(main, child), [], [STEER_MAIN])
    assert [c["id"] for c in effective["runner_cancelled_calls"]] == ["main"] and effective["calls_not_complete"] == 1


def test_without_conversation_ids_only_a_single_open_call_is_settled():
    alone = settled_usage(snapshot(cut("one")), [], [STEER_MAIN])
    assert [c["id"] for c in alone["runner_cancelled_calls"]] == ["one"]
    two = settled_usage(snapshot(cut("a"), cut("b")), [], [STEER_MAIN])
    assert two["runner_cancelled_calls"] == [] and two["calls_not_complete"] == 2


def test_a_call_naming_a_conversation_is_settled_only_when_the_steered_ids_are_known_and_equal():
    """Round 3, M3: the steer's conversations unknown (no native root id in
    the driver's sample) settle no call that names one, even a single one."""
    child = {**cut("child"), "conversation": "01a2-child"}
    assert settled_usage(snapshot(child), [], [STEER])["runner_cancelled_calls"] == []
    assert settled_usage(snapshot(child), [], [{"at": STEER, "conversations": []}])["runner_cancelled_calls"] == []


def test_the_single_call_fallback_reads_open_calls_from_the_gateways_start_rows():
    """Round 3, M3: a call naming no conversation is settled only when the
    log shows exactly one call open at the steer. A call still running at
    the reading (a start row and no end row) counts; with no start rows, an
    older log, nothing is settled."""
    one = cut("one")
    running = {"id": "running", "time": "2026-11-22T12:00:31Z", "conversation": None}
    assert settled_usage(snapshot(one), [], [STEER])["runner_cancelled_calls"][0]["id"] == "one"
    assert settled_usage(snapshot(one, starts=[{"id": "one", "time": one["start"]}, running]), [], [STEER])["runner_cancelled_calls"] == []
    assert settled_usage({**snapshot(one), "starts": None}, [], [STEER])["runner_cancelled_calls"] == []


def test_the_gateway_records_the_conversation_a_request_names():
    from gateway.proxy import _conversation

    assert _conversation({"thread-id": "01a20843-f56a-7332-a6ef-214caf920707"}) == "01a20843-f56a-7332-a6ef-214caf920707"
    assert _conversation({"session-id": "s-1"}) == "s-1" and _conversation({}) is None
    assert _conversation({"thread-id": "x" * 200}) is None and _conversation({"thread-id": "a b\nc"}) is None


def test_after_export_usage_is_the_exported_logs(tmp_path):
    """Round 3, M4: a call that ended after the driver's last live reading
    is in the exported log; once the export has run, `usage()` settles over
    that log, not over the stale reading."""
    import json
    from types import SimpleNamespace

    from cohbench.driver.episode import Episode
    from cohbench.driver.usage import exported_calls

    def record(rid, start, status, *, usage=None, relay_complete=True):
        return {"id": rid, "time": start, "route": "anthropic", "method": "POST", "upstream_path": "/v1/messages", "status": status, "stream": True,
                "inference": "anthropic_messages", "upstream_sent": True, "relay_complete": relay_complete, "duration_ms": 6000.0,
                "usage": usage, "usage_status": "complete" if usage else "unavailable"}

    full = {"input_tokens": 5, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 3}
    log = tmp_path / "gateway"
    log.mkdir()
    (log / "requests.jsonl").write_text("\n".join(json.dumps(r) for r in [
        record("r1", "2026-11-22T12:00:20Z", 200, usage=full),
        record("r2", "2026-11-22T12:00:30Z", 200, relay_complete=False)]) + "\n")
    final = exported_calls(log)
    assert [c["id"] for c in final["calls"]] == ["r1", "r2"]
    ep = Episode.__new__(Episode)
    stale = {"summary": {**final["summary"], "calls": 1}, "calls": final["calls"][:1]}
    ep.env = SimpleNamespace(final_usage=final["summary"], final_calls=final, usage=lambda: final["summary"])
    ep._usage_interrupts, ep._usage_steers, ep._usage_snapshot = [WINDOW], [], stale
    got = ep.usage()
    assert [c["id"] for c in got["runner_cancelled_calls"]] == ["r2"] and got["usage_status"] == "complete"
    assert got["recorded"] == final["summary"]

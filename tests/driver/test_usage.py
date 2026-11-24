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
    ep.upstream = SimpleNamespace(provider=SimpleNamespace(credential="api_key"))
    ep._usage_interrupts, ep._usage_snapshot = [WINDOW], stale
    got = ep.usage()
    assert [c["id"] for c in got["runner_cancelled_calls"]] == ["r2"] and got["usage_status"] == "complete"
    assert got["recorded"] == final["summary"]


# ----- round 4, A-4 and A-7: a call the client itself closed -----------------


def _record(rid, *, sub, closed=True, usage=None):
    r = {"id": rid, "time": "2026-11-22T12:00:30Z", "route": "chatgpt" if sub else "openai", "method": "POST",
         "upstream_path": "/backend-api/codex/responses" if sub else "/v1/responses", "status": 200, "stream": True,
         "inference": "openai_responses", "upstream_sent": True, "relay_complete": not closed, "duration_ms": 900.0,
         "usage": usage, "usage_status": "complete" if usage else "unavailable"}
    if sub:
        r["credential_kind"] = "chatgpt_auth"
    if closed:
        r.update(client_disconnected=True, closed_by="client", closed_at="2026-11-22T12:00:31Z")
    return r


def test_on_a_subscription_route_a_call_the_client_closed_is_final():
    """A-4: no steer or interrupt is asked about. The call is settled with
    what the gateway recorded (nothing), counted as cancelled by the client,
    and the usage is complete. On an API key route the same record is an
    unknown outcome and incomplete usage, as on `main`."""
    from gateway.summary import calls, outcome

    full = {"input_tokens": 9, "input_tokens_details": {"cached_tokens": 4}, "output_tokens": 2}
    sub = calls([_record("done", sub=True, closed=False, usage=full), _record("cut", sub=True)])
    assert outcome(_record("cut", sub=True)) == "cancelled"
    s = sub["summary"]
    assert (s["calls"], s["calls_client_cancelled"], s["calls_not_complete"], s["calls_outcome_unknown"], s["usage_status"]) == (2, 1, 0, 0, "complete")
    assert [c["outcome"] for c in sub["calls"]] == ["ok", "cancelled"] and sub["calls"][1]["input_tokens"] is None
    api = calls([_record("cut", sub=False)])["summary"]
    assert outcome(_record("cut", sub=False)) == "unknown"
    assert ("calls_client_cancelled" not in api, api["calls_not_complete"], api["usage_status"]) == (True, 1, "unavailable")


def test_on_a_subscription_route_usage_is_the_gateways_one_total():
    """A-7: one computation; after export `usage()` is the manifest's total,
    with no separate effective count, whatever interrupts the driver made."""
    from types import SimpleNamespace

    from cohbench.driver.episode import Episode
    from gateway.summary import calls

    final = calls([_record("cut", sub=True)])
    ep = Episode.__new__(Episode)
    ep.env = SimpleNamespace(final_usage=final["summary"], final_calls=final, usage=lambda: final["summary"])
    ep.upstream = SimpleNamespace(provider=SimpleNamespace(credential="chatgpt_auth"))
    ep._usage_interrupts, ep._usage_snapshot = [WINDOW], None
    assert ep.usage() is final["summary"] and ep.usage()["usage_status"] == "complete"


def test_an_episode_with_server_side_tool_use_is_not_usable():
    """Round neon, M4(c), every route: the gateway's total says a tool ran
    on the provider's side; the export refuses the episode."""
    import inspect

    from cohbench.driver import export as export_mod
    from gateway.summary import calls

    used = {"id": "r1", "time": "2026-11-22T12:00:30Z", "route": "anthropic", "method": "POST", "upstream_path": "/v1/messages", "status": 200,
            "inference": "anthropic_messages", "upstream_sent": True, "relay_complete": True, "duration_ms": 900.0, "server_tool_use": True,
            "usage": {"input_tokens": 3, "output_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}, "usage_status": "complete"}
    total = calls([used])["summary"]
    assert total["server_tool_use"] is True and "server-side tool use" in export_mod.server_tool_problem(total)
    assert export_mod.server_tool_problem(calls([{**used, "server_tool_use": False}])["summary"]) is None
    assert 'raise ExportFailed("server_tools", [problem])' in inspect.getsource(export_mod)

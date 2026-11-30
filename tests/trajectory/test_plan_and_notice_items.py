"""Round 8: three T3 item types an ordinary episode can produce, which the
trajectory unit did not map, are audit events kept with their content and
never in the scorer's view: `todo_list` (Codex's plan tool), `proposed_plan`
and `system_notice`. Shapes from T3 0.1.12's `OrchestrationV2TurnItem`."""

from __future__ import annotations

from cohbench.trajectory import Hints, Segment, t3, validate
from cohbench.trajectory.adapters import CodexProfile
from cohbench.trajectory.blindness import scan as blindness_scan
from cohbench.trajectory.view import scorer_view

from . import mini
from .conftest import run


def _norm(item_type, **fields):
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 7)
    item = mini.item(r, item_type, 1, 1.5, status="completed", title=None, **fields)
    item["nativeItemRef"] = {"driver": "codex", "nativeId": f"{item_type}-1", "strength": "strong"}
    items = [mini.user(r, 0, "go"), item, mini.assistant(r, 5, "Done.")]
    obj = mini.export([(th, [r], items)])
    r["threadId"] = th["id"]
    return run([Segment(t3.from_export(obj))], CodexProfile(), Hints())


def _audit_only(res, etype):
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    assert not [e for e in res.trajectory.events if e["type"] == "unknown"]
    view = scorer_view(res.trajectory)
    assert not [v for v in view.events if v["type"] == etype]
    assert [v["text"] for v in view.events if v["type"] == "to_user"] == ["Done."]
    (e,) = [e for e in res.trajectory.events if e["type"] == etype]
    return e, view


def test_a_todo_list_is_the_agent_s_plan_kept_with_its_steps():
    steps = [{"id": "1", "text": "Read the register", "status": "completed"}, {"id": "2", "text": "Replay the requests", "status": "running"},
             {"id": "3", "text": "Report the clash", "status": "pending", "durationMs": 12}]
    e, view = _audit_only(_norm("todo_list", planId="plan-1", steps=steps, explanation="Three steps."), "todo_list")
    assert e["steps"] == [{"text": "Read the register", "status": "completed"}, {"text": "Replay the requests", "status": "running"},
                          {"text": "Report the clash", "status": "pending"}] and e["explanation"] == "Three steps."
    assert "Replay the requests" not in str(view.events)


def test_a_proposed_plan_is_kept_with_its_markdown():
    e, view = _audit_only(_norm("proposed_plan", planId="plan-2", markdown="1. Read\n2. Replay", streaming=False), "proposed_plan")
    assert e["markdown"] == "1. Read\n2. Replay" and "Replay" not in str(view.events)


def test_a_system_notice_is_kept_with_its_message_and_a_harness_name_in_it_does_not_refuse_the_export():
    res = _norm("system_notice", message="MCP server t3-code failed to start", level="warning")
    e, view = _audit_only(res, "system_notice")
    assert (e["message"], e["level"]) == ("MCP server t3-code failed to start", "warning")
    assert blindness_scan(res.trajectory).ok and not blindness_scan(res.trajectory).structural


def test_a_reasoning_summary_that_names_the_harness_is_counted_not_a_structural_tell():
    res = _norm("reasoning", text="**Checking how Codex runs the replay**", streaming=False)
    rep = blindness_scan(res.trajectory)
    assert rep.ok and not rep.structural and rep.content_hits


def test_the_run_manifest_counts_each_audit_item_type(tmp_path):
    import json

    from cohbench.runner.record import audit_items

    (tmp_path / "trajectory").mkdir()
    rows = [{"type": t} for t in ("todo_list", "todo_list", "system_notice", "tool_call", "reasoning")]
    (tmp_path / "trajectory" / "trajectory.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert audit_items(tmp_path) == {"approval": 0, "proposed_plan": 0, "reasoning": 1, "system_notice": 1, "todo_list": 2}
    assert audit_items(tmp_path / "none") is None

"""Round 8: T3's `reasoning` item, which the trajectory unit did not map (the
pilot's `steering-h80-s2-single` on gpt-6-luna was refused at export for
four of them), is the model's own working: an audit event kept with its
text, never in the scorer's view, under Codex and under Pi alike."""

from __future__ import annotations

from cohbench.trajectory import Hints, Segment, t3, validate
from cohbench.trajectory.adapters import CodexProfile
from cohbench.trajectory.view import scorer_view

from . import mini
from .conftest import run


def _norm(instance):
    th = mini.thread(instance=instance) if instance else mini.thread()
    r = mini.run_rec(th["id"], 1, 0, 7)
    # The episode's item shape: Codex's `rs_` native id, a short summary, completed, not streaming.
    reasoning = mini.item(r, "reasoning", 1, 1.03, status="completed", text="**Inspecting project files**", streaming=False, title=None)
    reasoning["nativeItemRef"] = {"driver": instance or "pi", "nativeId": "rs_0a881232d6b5b22b016b0cbccc47e487", "strength": "strong"}
    items = [mini.user(r, 0, "go"), reasoning, mini.assistant(r, 5, "Done.")]
    obj = mini.export([(th, [r], items)])
    r["threadId"] = th["id"]
    return run([Segment(t3.from_export(obj))], CodexProfile() if instance == "codex" else None, Hints())


def test_a_reasoning_item_is_an_audit_event_kept_with_its_text_and_out_of_the_scorer_s_view():
    for instance in ("codex", None):  # Codex, and Pi (whose T3 adapter emits the same item for its thinking)
        res = _norm(instance)
        assert validate(res.trajectory).ok, (instance, validate(res.trajectory).errors)
        (e,) = [e for e in res.trajectory.events if e["type"] == "reasoning"]
        assert (e["text"], e["turn"]) == ("**Inspecting project files**", 1)
        assert not [e for e in res.trajectory.events if e["type"] == "unknown"]
        view = scorer_view(res.trajectory)
        assert not [v for v in view.events if v["type"] == "reasoning"] and "Inspecting" not in str(view.events)
        assert [v["text"] for v in view.events if v["type"] == "to_user"] == ["Done."]


def test_the_run_manifest_counts_the_reasoning_items(tmp_path):
    import json

    from cohbench.runner.record import reasoning_items

    (tmp_path / "trajectory").mkdir()
    (tmp_path / "trajectory" / "trajectory.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ({"type": "reasoning"}, {"type": "tool_call"}, {"type": "reasoning"})))
    assert reasoning_items(tmp_path) == 2 and reasoning_items(tmp_path / "none") is None

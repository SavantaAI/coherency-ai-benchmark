"""One rule for the closing output (round 3): the driver's hand-back and the
normaliser's final message are the same item, even where T3's positions and
the items' times disagree."""

from __future__ import annotations

from cohbench.driver import turns
from cohbench.trajectory import Hints, Segment, t3, validate

from . import mini
from .conftest import run


def _case():
    th = mini.thread()
    r = mini.run_rec(th["id"], 1, 0, 9)
    msg = mini.assistant(r, 6, "Done: 3 files.")
    cmd = mini.command(r, 2, 3, "ls", "a\nb\nc\n")
    # T3 placed the message before the command (its ordinal is lower); the
    # command ran first.
    items = [mini.user(r, 0, "count the files"), msg, cmd]
    return th, r, items, msg


def test_the_driver_and_the_normaliser_name_the_same_closing_output():
    th, r, items, msg = _case()
    proj = {"runs": [r], "turnItems": items}
    assert turns.final_item(proj, r["id"])["id"] == msg["id"]
    res = run([Segment(t3.from_export(mini.export([(th, [r], items)])))], hints=Hints())
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    (final,) = [e for e in res.trajectory.events if e.get("role") == "final"]
    assert res.manifest["events"][str(final["seq"])] == msg["id"]


def test_an_assistant_message_followed_by_a_tool_call_closes_nothing():
    th = mini.thread()
    r = mini.run_rec(th["id"], 1, 0, 9)
    items = [mini.user(r, 0, "go"), mini.assistant(r, 1, "Looking."), mini.command(r, 2, 3, "ls", "a\n")]
    assert turns.final_item({"runs": [r], "turnItems": items}, r["id"]) is None
    res = run([Segment(t3.from_export(mini.export([(th, [r], items)])))], hints=Hints())
    assert not [e for e in res.trajectory.events if e.get("role") == "final"]


def test_a_wake_run_keeps_its_audit_row_when_a_steer_comes_later_in_it():
    """Round 4, R4-02: the normaliser records a run T3 started on its own by
    the driver's launch test (what launched it), so a user message that
    arrives later in that run does not hide it."""
    from cohbench.driver import turns
    from cohbench.trajectory.launch import started_on_its_own

    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 3)
    r2 = mini.run_rec(th["id"], 2, 5, 9, user_message_id="wake-1")
    items = [mini.user(r1, 0, "go"), mini.assistant(r1, 2, "Started it."),
             mini.assistant(r2, 5.5, "The job finished."), mini.user(r2, 6, "Stop there.", inputIntent="steer"), mini.assistant(r2, 8, "Stopped.")]
    obj = mini.export([(th, [r1, r2], items)])
    wake = {"id": "wake-1", "createdBy": "agent", "creationSource": "server", "text": "Background command completed (exit 0): /bin/bash -lc 'sleep 6'"}
    obj["threads"][0]["messages"] = [wake]
    res = run([Segment(t3.from_export(obj))], hints=Hints())
    assert [w["run"] for w in res.manifest.get("wakes", [])] == [r2["id"]]
    assert started_on_its_own(r2, {"wake-1": wake}) and turns.unmodelled_launch({"messages": [wake]}, r2, set())
    assert not started_on_its_own(r1, {}, sent_ids={r1["userMessageId"]})

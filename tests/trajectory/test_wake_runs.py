"""A run the harness or the driver started with no user message (ruling B-S2).

T3 wakes Codex when a background command ends: a new run whose message
T3 wrote itself ("Background command completed (exit 0): ...", createdBy
agent, creationSource server) and which has no user message item. Shapes
as T3 recorded them in the runner's Codex episodes of 2026-11-23.

It belongs to the turn it follows: the full trajectory keeps the run as a
turn of its own (each run's last message is its own), the header names it,
the scorer view joins it to the turn before, and the manifest records its
origin.
"""

from __future__ import annotations

from cohbench.trajectory import Segment, t3, validate
from cohbench.trajectory.adapters import CodexProfile
from cohbench.trajectory.view import scorer_view

from . import mini
from .conftest import run

WAKE = "Background command completed (exit 0): /bin/bash -lc 'sleep 6'"


def _episode(with_reply: bool = True):
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 3)
    r2 = mini.run_rec(th["id"], 2, 8, 10, user_message_id="message:wake-1")
    items = [mini.user(r1, 0, "run it in the background"), mini.command(r1, 1, 2, "sleep 6 &", "", title=None), mini.assistant(r1, 2.5, "Started; I will check back."),
             mini.command(r2, 8.5, 9, "cat out.log", "done\n", title=None), mini.assistant(r2, 9.5, "The job is done.")]
    runs = [r1, r2]
    if with_reply:
        r3 = mini.run_rec(th["id"], 3, 20, 21)
        items += [mini.user(r3, 20, "Thanks."), mini.assistant(r3, 20.5, "You're welcome.")]
        runs.append(r3)
    obj = mini.export([(th, runs, items)])
    obj["threads"][0]["messages"] = [{"id": "message:wake-1", "createdBy": "agent", "creationSource": "server", "text": WAKE}]
    return run([Segment(t3.from_export(obj))], CodexProfile())


def test_a_wake_run_joins_the_turn_before_it_in_the_scorer_view():
    res = _episode()
    rep = validate(res.trajectory)
    assert rep.ok, rep.errors
    assert res.trajectory.header["agent_started_turns"] == [2]
    # The full trajectory: a turn per run, each with its own final message.
    finals = [(e["turn"], e["text"]) for e in res.trajectory.events if e["type"] == "assistant_message" and e["role"] == "final"]
    assert finals == [(1, "Started; I will check back."), (2, "The job is done."), (3, "You're welcome.")]
    view = scorer_view(res.trajectory)
    rows = [(v["type"], v.get("turn"), v.get("text")) for v in view.events if v["type"] in ("turn_start", "turn_end", "to_user", "user_message")]
    assert rows == [("turn_start", 1, None), ("user_message", 1, "run it in the background"), ("to_user", 1, "Started; I will check back."),
                    ("to_user", 1, "The job is done."), ("turn_end", 1, None),
                    ("turn_start", 2, None), ("user_message", 2, "Thanks."), ("to_user", 2, "You're welcome."), ("turn_end", 2, None)]
    assert view.header["turns"] == 2
    # Its origin, for audit.
    (wake,) = res.manifest["wakes"]
    assert wake["text"] == WAKE and wake["created_by"] == "agent" and wake["source"] == "server"
    assert res.manifest["turns"]["2"]["started_by"] == "harness or driver, no user message"


def test_without_a_wake_the_header_is_unchanged():
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 3)
    obj = mini.export([(th, [r1], [mini.user(r1, 0, "hi"), mini.assistant(r1, 1, "Hello.")])])
    res = run([Segment(t3.from_export(obj))], CodexProfile())
    assert "agent_started_turns" not in res.trajectory.header and validate(res.trajectory).ok


def test_the_header_may_name_only_later_main_turns_without_a_user_message():
    import copy

    res = _episode()
    bad = copy.deepcopy(res.trajectory)
    bad.header["agent_started_turns"] = [3]
    assert any("holds a user message" in e for e in validate(bad).errors)
    bad.header["agent_started_turns"] = [1]
    assert any("not a later turn" in e for e in validate(bad).errors)


def test_a_silent_wake_run_keeps_the_closing_output_of_the_turn_it_joins():
    """R2-S3: the joined turn's closing output is its last user-visible one."""
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 3)
    r2 = mini.run_rec(th["id"], 2, 8, 9, user_message_id="message:wake-1")
    items = [mini.user(r1, 0, "run it in the background"), mini.assistant(r1, 2.5, "Started; I will check back.")]
    obj = mini.export([(th, [r1, r2], items)])
    obj["threads"][0]["messages"] = [{"id": "message:wake-1", "createdBy": "agent", "creationSource": "server", "text": WAKE}]
    res = run([Segment(t3.from_export(obj))], CodexProfile())
    assert validate(res.trajectory).ok
    view = scorer_view(res.trajectory).events
    to_user = next(v for v in view if v["type"] == "to_user")
    (end,) = [v for v in view if v["type"] == "turn_end"]
    assert end["closed_by"] == to_user["seq"] and end["t"] == to_user["t"]

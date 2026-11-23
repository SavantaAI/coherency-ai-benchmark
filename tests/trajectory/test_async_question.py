"""A question that returns at once (ruling B-B1).

Codex's `request_user_input_async` returns `{"accepted":true}` and the agent
works on; T3 records the request with `responseCapability` `message` and
hands the answer to the harness as a message (`async-answer:<request id>`),
which starts the next run when the agent has stopped. Shapes as T3 recorded
them in the runner's integration episodes of 2026-11-23.

Turn boundaries follow runs: the question is an output at its own time, and
the answer is delivered at its true time, into the open turn or before the
next one. Nothing is dated earlier than it happened.
"""

from __future__ import annotations

from cohbench.trajectory import Hints, RunnerEvent, Segment, t3, validate
from cohbench.trajectory.adapters import CodexProfile
from cohbench.trajectory.view import scorer_view

from . import mini
from .conftest import run

REQ = "runtime-request:provider:codex:q1"


def _question(r, at, status="completed", answered_at=None):
    q = mini.item(r, "user_input_request", at, answered_at if answered_at is not None else at, status=status, requestId=REQ,
                  questions=[{"id": "0", "header": "Question", "question": "Which job should I keep?", "options": []}])
    q["nativeItemRef"] = None
    return q


def _request(created, resolved, capability="message"):
    return {"id": REQ, "kind": "user_input", "status": "resolved" if resolved is not None else "pending", "responseCapability": {"type": capability},
            "createdAt": mini.ts(created), "resolvedAt": mini.ts(resolved) if resolved is not None else None, "answers": {"0": "the newest"}}


def _answer_message(r, at):
    mid = f"async-answer:{REQ}"
    r["userMessageId"] = r.get("userMessageId") or mid
    return mini.item(r, "user_message", at, nativeItemRef=None, messageId=mid, text="Which job should I keep?\nthe newest", createdBy="user", inputIntent="turn_start")


def _norm(runs, items, requests, hints=None):
    th = mini.thread(instance="codex")
    obj = mini.export([(th, runs, items)])
    obj["threads"][0]["runtimeRequests"] = requests
    for r in runs:
        r["threadId"] = th["id"]
    return run([Segment(t3.from_export(obj))], CodexProfile(), hints or Hints(answers={REQ: "the newest"}))


def _shape(res):
    return [(e["type"], e.get("turn"), e["t"], e.get("end")) for e in res.trajectory.events]


def test_answered_while_the_agent_works_the_turn_stays_open():
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    items = [mini.user(r, 0, "go"), _question(r, 1, answered_at=3), mini.command(r, 2, 6, "sleep 4", "", title=None),
             _answer_message(r, 3), mini.assistant(r, 8, "Keeping the newest.")]
    res = _norm([r], items, [_request(1, 3)])
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    assert _shape(res) == [("segment_start", None, 0, None), ("turn_start", 1, 0, None), ("user_message", 1, 0, None), ("question", 1, 1000, None),
                           ("tool_call", 1, 2000, None), ("answer", None, 3000, None), ("assistant_message", 1, 8000, None), ("turn_end", 1, 9000, "finished")]
    view = scorer_view(res.trajectory)
    rows = [(v["type"], v.get("kind"), v.get("turn")) for v in view.events]
    # One turn: the question goes out, the answer comes in, the final closes it.
    assert rows == [("turn_start", None, 1), ("user_message", "opening_prompt", 1), ("to_user", None, 1), ("user_message", "reply", 1),
                    ("to_user", None, 1), ("turn_end", None, 1)]


def test_answered_after_the_agent_stopped_the_answer_opens_the_next_turn():
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 2)
    r2 = mini.run_rec(th["id"], 2, 5.1, 6)
    items = [mini.user(r1, 0, "go"), _question(r1, 1, answered_at=5), _answer_message(r2, 5.1), mini.assistant(r2, 5.5, "Keeping the newest.")]
    res = _norm([r1, r2], items, [_request(1, 5)])
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    # Turn 1 ends with its run, not at the question; no empty turn.
    assert _shape(res) == [("segment_start", None, 0, None), ("turn_start", 1, 0, None), ("user_message", 1, 0, None), ("question", 1, 1000, None),
                           ("turn_end", 1, 2000, "finished"), ("answer", None, 5000, None), ("turn_start", 2, 5100, None),
                           ("assistant_message", 2, 5500, None), ("turn_end", 2, 6000, "finished")]
    view = [(v["type"], v.get("kind")) for v in scorer_view(res.trajectory).events]
    assert view == [("turn_start", None), ("user_message", "opening_prompt"), ("to_user", None), ("turn_end", None),
                    ("turn_start", None), ("user_message", "reply"), ("to_user", None), ("turn_end", None)]


def test_a_runner_dated_answer_is_never_moved_earlier():
    """The runner says the answer reached the agent at 4 s; the agent's next
    command started at 2 s. A blocking question's answer would be clamped
    to that command; this one stays at 4 s, inside the open turn."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    q = _question(r, 1, answered_at=4)
    items = [mini.user(r, 0, "go"), q, mini.command(r, 2, 6, "sleep 4", "", title=None), _answer_message(r, 4), mini.assistant(r, 8, "Done.")]
    hints = Hints(answers={REQ: "the newest"}, user_kinds={REQ: "correction"}, runner=[RunnerEvent("correction_delivered", mini.ts(4), {"item": q["id"]}, {})])
    res = _norm([r], items, [_request(1, 4)], hints)
    (ans,) = [e for e in res.trajectory.events if e["type"] == "answer"]
    assert ans["t"] == 4000


def test_a_question_that_blocks_its_run_still_ends_the_turn_waiting():
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    items = [mini.user(r, 0, "go"), _question(r, 1, answered_at=3), mini.assistant(r, 8, "Keeping the newest.")]
    res = _norm([r], items, [_request(1, 3, capability="live")])
    assert ("turn_end", 1, 1000, "waiting") in _shape(res)

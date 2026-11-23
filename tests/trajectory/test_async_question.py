"""A question that returns at once (round 2, B-2, narrowing round 1's B-B1).

Codex's `request_user_input_async` returns `{"accepted":true}` and the agent
works on; T3 records the request with `responseCapability` `message` and
hands the answer to the harness as a message (`async-answer:<request id>`),
which starts the next run. Shapes as T3 recorded them in the runner's
integration episodes of 2026-11-23.

The question is a mid-run output at its own time; its turn follows the run.
The runner answers at the next hand-back, so the answer opens the next turn
at the instant T3 resolved the request. Answers sent together are one reply
at the first one's instant. No answer arrives inside a running turn.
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


def test_two_answers_sent_together_are_one_reply_at_the_first_instant():
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 3)
    r2 = mini.run_rec(th["id"], 2, 5.2, 7)
    q1 = _question(r1, 1, answered_at=5)
    q2 = mini.item(r1, "user_input_request", 2, 5.1, status="completed", requestId=REQ + "-2",
                   questions=[{"id": "0", "header": "Question", "question": "And the colour?", "options": []}])
    q2["nativeItemRef"] = None
    items = [mini.user(r1, 0, "go"), q1, q2, _answer_message(r2, 5.2), mini.assistant(r2, 6, "Thanks.")]
    req2 = {**_request(2, 5.1), "id": REQ + "-2"}
    res = _norm([r1, r2], items, [_request(1, 5), req2], Hints(answers={REQ: "the newest", REQ + "-2": "the newest"}))
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    answers = [e for e in res.trajectory.events if e["type"] == "answer"]
    assert [a["t"] for a in answers] == [5000, 5000]
    view = [(v["type"], v.get("kind")) for v in scorer_view(res.trajectory).events]
    assert view.count(("turn_start", None)) == 2 and view.count(("user_message", "reply")) == 2


def test_an_answer_inside_a_running_turn_is_refused():
    """Round 2 removed the open-turn exception: a record whose answer came
    while the agent still worked fails validation, closed."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    items = [mini.user(r, 0, "go"), _question(r, 1, answered_at=3), mini.command(r, 2, 6, "sleep 4", "", title=None),
             _answer_message(r, 3), mini.assistant(r, 8, "Keeping the newest.")]
    res = _norm([r], items, [_request(1, 3)])
    assert any("an answer arrives while agent 0 has an open turn" in e for e in validate(res.trajectory).errors)


def test_a_question_that_blocks_its_run_still_ends_the_turn_waiting():
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    items = [mini.user(r, 0, "go"), _question(r, 1, answered_at=3), mini.assistant(r, 8, "Keeping the newest.")]
    res = _norm([r], items, [_request(1, 3, capability="live")])
    assert ("turn_end", 1, 1000, "waiting") in _shape(res)


def test_a_question_that_did_not_block_never_closes_its_turn():
    """The agent asked, worked on and stopped silently: the turn ends when it
    stopped, closed by nothing, not at the question's delivery."""
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 7)
    r2 = mini.run_rec(th["id"], 2, 9.1, 10)
    items = [mini.user(r1, 0, "go"), _question(r1, 1, answered_at=9), mini.command(r1, 2, 6.5, "sleep 4", "", title=None),
             _answer_message(r2, 9.1), mini.assistant(r2, 9.5, "Done.")]
    res = _norm([r1, r2], items, [_request(1, 9)])
    view = scorer_view(res.trajectory).events
    first_end = next(v for v in view if v["type"] == "turn_end")
    assert first_end["closed_by"] is None and first_end["t"] == 7000

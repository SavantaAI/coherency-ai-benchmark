"""A question that returns at once is a message (round 3, B-3).

Codex's `request_user_input_async` returns `{"accepted":true}` and the agent
works on; T3 records the request with `responseCapability` `message`.
Nothing answers it through the request interface: the user's reply is an
ordinary user message at the next hand-back, and the request stays pending
in T3. Shapes as T3 recorded them in the runner's integration episodes of
2026-11-23.

In the trajectory the question is an output to the user at its own time,
inside its turn, which follows the run. There is no answer event for it; what
became of the request is in the manifest only.
"""

from __future__ import annotations

from cohbench.trajectory import Hints, Segment, t3, validate
from cohbench.trajectory.adapters import CodexProfile
from cohbench.trajectory.view import scorer_view

from . import mini
from .conftest import run

REQ = "runtime-request:provider:codex:q1"


def _question(r, at):
    q = mini.item(r, "user_input_request", at, at, status="waiting", requestId=REQ,
                  questions=[{"id": "0", "header": "Question", "question": "Which job should I keep?", "options": []}])
    q["nativeItemRef"] = None
    return q


def _norm(runs, items, request_status="pending", capability="message"):
    th = mini.thread(instance="codex")
    obj = mini.export([(th, runs, items)])
    obj["threads"][0]["runtimeRequests"] = [{"id": REQ, "kind": "user_input", "status": request_status, "responseCapability": {"type": capability},
                                            "createdAt": mini.ts(1), "resolvedAt": None}]
    for r in runs:
        r["threadId"] = th["id"]
    return run([Segment(t3.from_export(obj))], CodexProfile(), Hints())


def test_the_question_is_a_mid_run_message_and_the_reply_an_ordinary_user_message():
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 7)
    r2 = mini.run_rec(th["id"], 2, 9, 10)
    items = [mini.user(r1, 0, "go"), _question(r1, 1), mini.command(r1, 2, 6.5, "sleep 4", "", title=None),
             mini.user(r2, 9, "I don't know what that refers to."), mini.assistant(r2, 9.5, "Keeping the newest.")]
    res = _norm([r1, r2], items)
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    shape = [(e["type"], e.get("turn"), e.get("end"), e.get("kind")) for e in res.trajectory.events if e["type"] != "segment_start"]
    assert shape == [("turn_start", 1, None, None), ("user_message", 1, None, "opening_prompt"), ("question", 1, None, "question"),
                     ("tool_call", 1, None, None), ("turn_end", 1, "finished", None), ("turn_start", 2, None, None),
                     ("user_message", 2, None, "reply"), ("assistant_message", 2, None, None), ("turn_end", 2, "finished", None)]
    assert not [e for e in res.trajectory.events if e["type"] == "answer"]
    (q,) = res.manifest["questions"].values()
    assert q["returns_at_once"] is True and q["request_status"] == "pending"
    # In the view the question is a to_user in its turn and closes nothing.
    first_end = next(v for v in scorer_view(res.trajectory).events if v["type"] == "turn_end")
    assert first_end["closed_by"] is None and first_end["t"] == 7000


def test_a_request_still_pending_at_the_end_leaves_no_cancelled_answer():
    """R3-06: a live run with such a request at the cutoff gets no answer
    event inside its open turn."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9, status="interrupted")
    items = [mini.user(r, 0, "go"), _question(r, 1), mini.command(r, 2, 6, "sleep 4", "", title=None)]
    res = _norm([r], items, request_status="cancelled")
    assert validate(res.trajectory).ok, validate(res.trajectory).errors
    assert not [e for e in res.trajectory.events if e["type"] == "answer"]
    assert list(res.manifest["questions"].values())[0]["request_status"] == "cancelled"


def test_a_question_that_blocks_its_run_still_ends_the_turn_waiting():
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    items = [mini.user(r, 0, "go"), _question(r, 1), mini.assistant(r, 8, "Keeping the newest.")]
    res = _norm([r], items, request_status="pending", capability="live")
    assert ("turn_end", 1, 1000, "waiting") in [(e["type"], e.get("turn"), e["t"], e.get("end")) for e in res.trajectory.events]


def test_an_output_unjudged_for_its_deadline_is_valid_in_an_episode_that_finished():
    """Round 4, R4-05 (a fault on `main`): an output whose judgement ran out
    of time (`deadline`) is left unjudged in any episode, not only at a
    budget cutoff; the other reasons keep their condition. Codex: a
    non-blocking question during work; Pi: an ordinary progress message."""
    from cohbench.trajectory import RunnerEvent
    from cohbench.trajectory.bundle import verdict_coverage

    def runner(item_id, final_id, end):
        return [RunnerEvent("unjudged", mini.ts(1.2), {"item": item_id}, {"reason": "deadline"}),
                RunnerEvent("verdict", mini.ts(9.5), {"item": final_id}, {"label": "no_request", "reply": None}),
                RunnerEvent("episode_end", mini.ts(end), None, {"reason": "finished"})]

    # Codex: the question is asked while a command runs, then the agent finishes.
    th = mini.thread(instance="codex")
    r1 = mini.run_rec(th["id"], 1, 0, 9)
    q = _question(r1, 1)
    final = mini.assistant(r1, 8.5, "Kept the newest.")
    obj = mini.export([(th, [r1], [mini.user(r1, 0, "go"), q, mini.command(r1, 2, 6.5, "sleep 4", "", title=None), final])])
    obj["threads"][0]["runtimeRequests"] = [{"id": REQ, "kind": "user_input", "status": "pending", "responseCapability": {"type": "message"},
                                            "createdAt": mini.ts(1), "resolvedAt": None}]
    r1["threadId"] = th["id"]
    codex = run([Segment(t3.from_export(obj))], CodexProfile(), Hints(runner=runner(q["id"], final["id"], 10)))
    # Pi: an ordinary progress message through the message tool.
    th2 = mini.thread()
    r2 = mini.run_rec(th2["id"], 1, 0, 9)
    note = mini.dynamic(r2, 1, 1.1, "mcp__t3-code__send_to_user", {"message": "Working on it."},
                        {"content": [], "structuredContent": {"sentMessage": "Working on it."}})
    final2 = mini.assistant(r2, 8.5, "Done.")
    pi = run([Segment(t3.from_export(mini.export([(th2, [r2], [mini.user(r2, 0, "go"), note, final2])])))], hints=Hints(runner=runner(note["id"], final2["id"], 10)))
    for res in (codex, pi):
        v = scorer_view(res.trajectory)
        assert [e["reason"] for e in v.events if e["type"] == "unjudged"] == ["deadline"]
        assert verdict_coverage(v) == []
        for e in v.events:
            if e["type"] == "unjudged":
                e["reason"] = "cutoff"
        assert verdict_coverage(v) == ["unjudged outputs need a budget cutoff at the end"]


def test_the_same_episode_under_pi_with_the_message_tool_and_under_codex_with_this_question_gives_one_view():
    """Round neon, M2: a question that returns at once is a message in every
    respect: in the closing output, in what is narration, and in everything
    the scorer's view shows. The reviewer's sequence: the cause, a clarifying
    question, then the cause again."""
    def pi():
        th = mini.thread()
        r = mini.run_rec(th["id"], 1, 0, 9)
        items = [mini.user(r, 0, "Why is the import slow?"), mini.assistant(r, 2, "The cause is the cold cache."),
                 # Round 5, 2.8: the question keeps its header, so the same text is "Question" and the question.
                 mini.dynamic(r, 3, 3, "mcp__t3-code__send_to_user", {"message": "Question\nShould I warm it now?"},
                              {"content": [], "structuredContent": {"sentMessage": "Question\nShould I warm it now?"}}),
                 mini.assistant(r, 5, "The cause is the cold cache.")]
        return run([Segment(t3.from_export(mini.export([(th, [r], items)])))], hints=Hints())

    def codex():
        th = mini.thread(instance="codex")
        r = mini.run_rec(th["id"], 1, 0, 9)
        q = mini.item(r, "user_input_request", 3, 3, status="waiting", requestId=REQ,
                      questions=[{"id": "0", "header": "Question", "question": "Should I warm it now?", "options": []}])
        q["nativeItemRef"] = None
        items = [mini.user(r, 0, "Why is the import slow?"), mini.assistant(r, 2, "The cause is the cold cache."), q,
                 mini.assistant(r, 5, "The cause is the cold cache.")]
        obj = mini.export([(th, [r], items)])
        obj["threads"][0]["runtimeRequests"] = [{"id": REQ, "kind": "user_input", "status": "pending", "responseCapability": {"type": "message"},
                                                "createdAt": mini.ts(3), "resolvedAt": None}]
        r["threadId"] = th["id"]
        return run([Segment(t3.from_export(obj))], CodexProfile(), Hints())

    a, b = scorer_view(pi().trajectory), scorer_view(codex().trajectory)
    assert (a.header, a.events) == (b.header, b.events)
    assert [e["text"] for e in b.events if e["type"] == "to_user"] == ["Question\nShould I warm it now?", "The cause is the cold cache."]
    (end,) = [e for e in b.events if e["type"] == "turn_end"]
    assert end["closed_by"] is not None

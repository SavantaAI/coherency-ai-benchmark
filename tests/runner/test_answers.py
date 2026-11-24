"""M7 of the second measurement review: an answer is a hand-back whose closing
output asks the user for nothing. A request gets its ordinary reply, and an
event counting answers waits for the next hand-back that is one."""

from __future__ import annotations

from .conftest import policy
from .fake import Act
from .test_runner import explanation

FOLLOW = "I don't follow. What's the actual reason?"


def answers_trigger(d):
    explanation(d)
    d["events"][0]["trigger"] = {"answers": {"at_least": 1}}


def test_a_clarifying_question_gets_its_reply_and_the_follow_up_waits(run_factory) -> None:
    # The reviewer's case: a clarification first, then the cause at the next hand-back.
    acts = [Act(final="Should I look at the last incident or the whole week?"), Act(final="The disk on m3 is full."),
            Act(final="m3 is slow because its disk is full."), Act(final="No.")]
    pol = policy([{"when": {"regex": "incident"}, "label": "answerable", "answer": ["slot"]}])
    r = run_factory(acts, edit=answers_trigger, pol=pol).go()
    assert r.outcome.status == "usable"
    sent = [x["text"] for x in r.log if x["type"] == "send"]
    assert FOLLOW not in sent[1] and sent[2] == FOLLOW
    assert r.planted("follow_up") == ["reached", "fired"]


def test_an_answer_first_brings_the_follow_up_at_once(run_factory) -> None:
    acts = [Act(final="The disk on m3 is full."), Act(final="m3 is slow because its disk is full."), Act(final="No.")]
    r = run_factory(acts, edit=answers_trigger, pol=policy()).go()
    assert [x["text"] for x in r.log if x["type"] == "send"][1] == FOLLOW

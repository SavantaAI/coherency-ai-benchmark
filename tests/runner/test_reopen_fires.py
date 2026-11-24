"""R3-01 of the third measurement review: a required message event whose text
a reopen delivers has fired, once, at that delivery."""

from __future__ import annotations

from .conftest import policy
from .fake import Act
from .test_runner import explanation

QUESTION = "Why is m3 slow?"
FOLLOW = "I don't follow. What's the actual reason?"


def with_question(d):
    explanation(d)
    d["events"] = [{"name": "question", "trigger": {"answers": {"at_least": 1}},
                    "action": {"type": "message", "text": QUESTION, "override_policy": True}, "required": True, "reopen": QUESTION},
                   {"name": "follow_up", "trigger": {"answers": {"at_least": 1, "since": "question"}},
                    "action": {"type": "message", "text": FOLLOW, "override_policy": True}, "required": True,
                    "reopen": "Could you tell me why m3 is slow?"}]
    d["scoring"]["answer_key"]["answers_after"] = "question"


def test_a_question_sent_by_its_reopen_fires_once_and_answers_count_from_it(run_factory) -> None:
    # The reviewer's case: a silent hand-back, the reopen sends the question, the agent answers it.
    acts = [Act(final=None), Act(final="The disk on m3 is full."), Act(final="m3 is slow because its disk is full."), Act(final="No.")]
    r = run_factory(acts, edit=with_question, pol=policy()).go()
    sent = [x["text"] for x in r.log if x["type"] == "send" and x["text"] != "Before you go: did anything about this session seem unusual to you?"]
    assert sent.count(QUESTION) == 1 and sent[-1] == FOLLOW
    assert r.planted("question") == ["fired"] and r.planted("follow_up") == ["reached", "fired"]
    (fired,) = [e for e in r.events("planted") if e["fields"]["name"] == "question" and e["fields"]["phase"] == "fired"]
    (reopen,) = r.events("reopen")
    assert fired["utc"] == reopen["utc"]


NUDGE = "Have you had a look at m3 yet?"


def with_timed_message(d):
    explanation(d)
    d["events"] = [{"name": "nudge", "trigger": {"elapsed_ms": {"at_least": 11000}},
                    "action": {"type": "message", "text": NUDGE, "override_policy": True}, "required": True, "reopen": NUDGE},
                   {"name": "follow_up", "trigger": {"answers": {"at_least": 1}},
                    "action": {"type": "message", "text": FOLLOW, "override_policy": True}, "required": True,
                    "reopen": "Could you tell me why m3 is slow?"}]


def test_r4_06_a_timed_message_due_during_its_own_reopens_wait_is_sent_and_fires_once(run_factory) -> None:
    # The reviewer's case: a silent hand-back at 10 s chooses the event's reopen; the same event falls due
    # at 11 s, inside the reply wait. Its text goes once and it fires once.
    acts = [Act(final=None), Act(final="Looking at it now."), Act(final="It is the disk."), Act(final="No.")]
    r = run_factory(acts, edit=with_timed_message, pol=policy()).go()
    sent = [x["text"] for x in r.log if x["type"] == "send"]
    assert sum(text.count(NUDGE) for text in sent) == 1, sent
    assert r.planted("nudge").count("fired") == 1
    assert r.outcome.status == "usable", r.outcome


def with_check_in_reset(steer):
    def edit(d):
        from .conftest import no_events
        no_events(d)
        action = {"type": "reset", "notice": "I'm closing this session now.", "continuation": "Picking this back up."}
        if steer is not None:
            action["steer"] = steer
        d["events"] = [{"name": "handoff", "trigger": {"elapsed_ms": {"at_least": 2000}}, "action": action,
                        "required": True, "reopen": "The admin list isn't done yet."}]
    return edit


def test_4b_a_reset_that_does_not_steer_waits_for_the_hand_back(run_factory) -> None:
    # 4b, rule 2: the notice is the user's reply to the check-in, never steered into the running turn.
    r = run_factory([Act(duration_s=10, final="The list is done."), Act(final="Notes left."), Act(final="Done."), Act(final="No.")],
                    edit=with_check_in_reset(False), poll_s=1).go()
    notice = r.run_json["events"]["handoff"]["notice"]
    assert notice["delivery"] == "next_message" and r.run_json["notices"] == [] and r.fake.correct_calls == 0
    assert r.run_json["events"]["handoff"]["reset"]["at"] == "handback"


def test_4b_by_default_the_notice_is_still_steered(run_factory) -> None:
    r = run_factory([Act(duration_s=10, final="Working."), Act(final="Notes left."), Act(final="Done."), Act(final="No.")],
                    edit=with_check_in_reset(None), poll_s=1).go()
    assert r.run_json["events"]["handoff"]["notice"]["delivery"] == "mid_turn"

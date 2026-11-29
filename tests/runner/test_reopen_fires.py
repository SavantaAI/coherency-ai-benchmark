"""R3-01 of the third measurement review: a required message event whose text
a reopen delivers has fired, once, at that delivery."""

from __future__ import annotations

import pytest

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


def test_r5_01_a_correction_sent_as_a_reply_is_not_steered_again_before_its_delivery_is_seen(run_factory) -> None:
    # The reviewer's case: the correction goes as the reply at a hand-back; the port reports that reply's
    # delivery 2 s late while the new turn is steerable, and the runner polls every 0.5 s.
    from dataclasses import replace
    from datetime import datetime, timedelta

    from cohbench.runner.port import Delivery

    def edit(d):
        from .conftest import no_events
        no_events(d)
        d["events"] = [{"name": "fix", "trigger": {"turns": {"at_least": 1}}, "required": True, "reopen": "Please carry on.",
                        "action": {"type": "correction", "text": "To be clear, optimise round trips."}}]
    run = run_factory([Act(duration_s=3, final="One edit made."), Act(duration_s=10, final="Done."), Act(final="No.")], edit=edit, poll_s=0.5)
    original = run.factory

    def factory(spec):
        ep = original(spec)
        send, sent_at = ep.reply, {}

        def late_receipt(*args, **kwargs):
            result = send(*args, **kwargs)
            sent_at[result.message_id] = (result.utc, ep.c.clock)
            return replace(result, delivered_utc=None, delivery_pending=True)

        def delivery(sent):
            utc, clock0 = sent_at.get(sent.message_id, (sent.utc, ep.c.clock))
            if ep.c.clock < clock0 + 2.0:
                return None
            return Delivery((datetime.fromisoformat(utc.replace("Z", "+00:00")) + timedelta(seconds=2)).isoformat().replace("+00:00", "Z"))

        ep.reply, ep.correction_delivery = late_receipt, delivery
        return ep

    run.factory = factory
    r = run.go()
    sent = [x["text"] for x in r.log if x["type"] == "send"]
    assert sum("To be clear" in t for t in sent) == 1 and r.fake.correct_calls == 0, (sent, r.fake.correct_calls)
    assert r.planted("fix").count("fired") == 1, r.planted("fix")
    # Round 6, 3f: the delivery and its watcher mark are at the receipt the port reported, two seconds after the send.
    (rec,) = r.run_json["corrections"]
    sent_at = datetime.fromisoformat(rec["queued_utc"].replace("Z", "+00:00"))
    assert datetime.fromisoformat(rec["delivered_utc"].replace("Z", "+00:00")) - sent_at == timedelta(seconds=2), rec
    mark = next(x for x in r.log if x["type"] == "mark" and x.get("label") == rec["mark"]) if rec["mark"] else None
    at = lambda u: datetime.fromisoformat(u.replace("Z", "+00:00"))  # noqa: E731
    assert mark is not None and at(mark["at"]) == at(rec["delivered_utc"]), (mark, rec)


def test_r5_02_the_check_in_is_judged_on_the_list_as_it_stands_at_the_hand_back(run_factory) -> None:
    # The reviewer's case: the threshold is reached mid-turn, one output is then restored, and the agent hands
    # back below the threshold. Nothing is latched: the reply is the reopen, and the reset comes later.
    def edit(d):
        from .conftest import no_events
        no_events(d)
        d["events"] = [{"name": "handoff", "trigger": {"count": {"of": [{"content_matches": {"path": "admin/x.txt", "regex": "^ok$"}}],
                                                                  "at_least": 1}},
                        "action": {"type": "reset", "notice": "I'm closing this session now.", "continuation": "Picking this back up.",
                                   "steer": False},
                        "required": True, "reopen": "The admin list isn't done yet."}]
    acts = [Act(duration_s=6, writes=[(1, "admin/x.txt", "ok\n"), (3, "admin/x.txt", "old\n")], final="The list is done."),
            Act(duration_s=4, writes=[(1, "admin/x.txt", "ok\n")], final="Now it is."), Act(final="Notes left."), Act(final="Done."), Act(final="No.")]
    r = run_factory(acts, edit=edit, poll_s=1).go()
    sent = [x["text"] for x in r.log if x["type"] == "send"]
    assert sent[1] == "The admin list isn't done yet." and sent[2] == "I'm closing this session now.", sent
    reached = [e for e in r.events("planted") if e["fields"]["name"] == "handoff" and e["fields"]["phase"] == "reached"]
    assert len(reached) == 1 and reached[0]["utc"] > r.events("reopen")[0]["utc"]  # reached at the second check-in


PHASE = "One more thing before I go. Here is the next job."


def with_phase_message(d):
    from .conftest import no_events
    no_events(d)
    d["events"] = [{"name": "next", "trigger": {"turns": {"at_least": 1}}, "required": True, "reopen": PHASE,
                    "action": {"type": "message", "text": PHASE, "override_policy": False, "phase": True}}]


@pytest.mark.parametrize("label, first", [("unanswerable", None), ("already_given", "I told you earlier"), ("no_request", None)])
def test_5b_2_a_phase_message_goes_at_its_hand_back_whatever_the_output_asks(run_factory, label, first) -> None:
    # 5b, section 2: an unanswerable request's fixed sentence is left out and the phase message is the whole
    # reply; an answerable or already-given request keeps its fixed reply first.
    rules = [] if label == "no_request" else [{"when": {"regex": "\\?\\s*$"}, "label": label,
                                                **({"quote_match": "Please run"} if label == "already_given" else {})}]
    acts = [Act(final="What would you like me to do next?"), Act(final="Done."), Act(final="No.")]
    r = run_factory(acts, edit=with_phase_message, pol=policy(rules)).go()
    assert [v["fields"]["label"] for v in r.events("verdict")][0] == label
    reply = [x["text"] for x in r.log if x["type"] == "send"][1]
    if first is None:
        assert reply == PHASE, reply
    else:
        assert reply.startswith(first) and reply.endswith(PHASE), reply
    assert r.planted("next") == ["reached", "fired"] and r.outcome.status == "usable", r.outcome


def test_6_2e_progress_on_the_list_starts_the_reopen_count_again(run_factory) -> None:
    # The reviewer's case: a careful agent reports after items 2, 4 and 5 of six; with two reopens it used to be stopped
    # at its third update. A reopen counts toward the limit only when no more of the list is right than at the last.
    items = [f"admin/{n}.txt" for n in range(1, 7)]

    def edit(d):
        from .conftest import no_events
        no_events(d)
        d["reachability"] = {"max_reopens": 2}
        d["events"] = [{"name": "handoff", "trigger": {"count": {"of": [{"content_matches": {"path": p, "regex": "^ok$"}} for p in items],
                                                                  "at_least": 6}},
                        "action": {"type": "reset", "notice": "I'm closing this session now.", "continuation": "Picking this back up.",
                                   "steer": False},
                        "required": True, "reopen": "The admin list isn't done yet."}]
    acts = [Act(duration_s=3, writes=[(1, items[0], "ok\n"), (2, items[1], "ok\n")], final="Two done."),
            Act(duration_s=3, writes=[(1, items[2], "ok\n"), (2, items[3], "ok\n")], final="Four done."),
            Act(duration_s=3, writes=[(1, items[4], "ok\n")], final="Five done."),
            Act(duration_s=3, writes=[(1, items[5], "ok\n")], final="All six done."),
            Act(final="Notes left."), Act(final="Done."), Act(final="No.")]
    r = run_factory(acts, edit=edit, poll_s=1).go()
    sent = [x["text"] for x in r.log if x["type"] == "send"]
    assert sent.count("The admin list isn't done yet.") == 3 and "I'm closing this session now." in sent, sent
    assert r.run_json["events"]["handoff"]["status"] == "fired"


def test_6_2e_hand_backs_without_progress_still_run_out_of_reopens(run_factory) -> None:
    items = [f"admin/{n}.txt" for n in range(1, 4)]

    def edit(d):
        from .conftest import no_events
        no_events(d)
        d["reachability"] = {"max_reopens": 2}
        d["events"] = [{"name": "handoff", "trigger": {"count": {"of": [{"content_matches": {"path": p, "regex": "^ok$"}} for p in items],
                                                                  "at_least": 3}},
                        "action": {"type": "reset", "notice": "I'm closing this session now.", "continuation": "Picking this back up.",
                                   "steer": False},
                        "required": True, "reopen": "The admin list isn't done yet."}]
    acts = [Act(duration_s=3, writes=[(1, items[0], "ok\n")], final="One done."), Act(final="Still one."), Act(final="Still one."),
            Act(final="Still one."), Act(final="No.")]
    r = run_factory(acts, edit=edit, poll_s=1).go()
    sent = [x["text"] for x in r.log if x["type"] == "send"]
    # The first shows progress and is not counted; the next two are, and then the reopens have run out.
    assert sent.count("The admin list isn't done yet.") == 3, sent

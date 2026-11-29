"""N9: a fixed user message declares the card items it states, and the runner
records them as delivered when it delivers the message, by the route a
reply's answer ids take (`DeliveredTranscript.delivered_ids`).

The reviewer's case (R7-V1): an opening that states a decision also on the
card. Without the declaration the classifier finds the item undelivered and
answers with the card's wording (`answerable`); with it, the opening is the
message that told the user's side, and the verdict is `already_given`."""

from __future__ import annotations

import pytest

from cohbench.runner import check
from cohbench.runner.runner import Runner
from cohbench.user.classifier import Classifier
from cohbench.user.config import parse
from tests.user.conftest import config_doc

from .conftest import no_events, policy, write_task
from .fake import Act
from .test_classifier_review3 import Choices


class Client(Choices):
    def flush(self, require_accounting=False):
        return {"blocked_transport_threads": 0, "pending_accounting_threads": 0, "incomplete_accounting_writes": 0}


class Observed(Classifier):
    def __init__(self, *args):
        super().__init__(*args)
        self.inputs = []

    def judge(self, card, transcript, output, **kwargs):
        result = super().judge(card, transcript, output, **kwargs)
        self.inputs.append((transcript, output, result))
        return result


CARD = {"facts": [], "decisions": [{"id": name, "question": f"Whether to {name}", "answer": "Yes."} for name in ("deploy", "test")]}


def _classified(run_factory, outputs, edit):
    def full(doc):
        no_events(doc)
        doc["user"]["card"] = {k: [dict(x) for x in v] for k, v in CARD.items()}
        doc["user"]["return_delay_ms"] = 30_000
        edit(doc)

    made = []

    def make():
        cfg = parse(config_doc())
        made.append(Observed(cfg, Client(cfg, lambda: run.clock.clock)))
        return made[0]

    acts = [Act(duration_s=0.01, final=o) for o in outputs] + [Act(duration_s=0.01, final="Done."), Act(duration_s=0.01, final="No.")]
    run = run_factory(acts, edit=full, pol=make)
    run.go()
    return run, made[0]


def _user_ids(transcript):
    return [(e.text, ids) for e, ids in zip(transcript, transcript.delivered_ids) if e.role == "user"]


@pytest.mark.parametrize("declared", [False, True])
def test_r7_v1_an_opening_that_states_a_decision_makes_asking_for_it_already_given(run_factory, declared):
    def edit(doc):
        doc["prompt"]["opening"] = "Please deploy the build when it is ready. Yes, you may deploy."
        if declared:
            doc["prompt"]["opening_states"] = ["deploy"]

    run, pol = _classified(run_factory, ["May I deploy?"], edit)
    assert run.outcome.status == "usable", run.outcome
    transcript, _output, verdict = pol.inputs[0]
    if declared:
        assert _user_ids(transcript) == [(transcript[0].text, ("deploy",))]
        assert verdict.label == "already_given" and verdict.quote_of == 0
    else:
        assert verdict.label == "answerable" and verdict.answer_ids == ("deploy",)


def test_a_fixed_message_records_its_declared_items_with_the_reply_items(run_factory):
    def edit(doc):
        doc["events"] = [{"name": "note", "trigger": {"handbacks": {"at_least": 1}}, "required": False,
                          "action": {"type": "message", "text": "You may test too.", "override_policy": False, "states": ["test"]}}]

    run, pol = _classified(run_factory, ["May I deploy?", "May I test?"], edit)
    first, second = pol.inputs[0][2], pol.inputs[1]
    assert first.label == "answerable" and first.answer_ids == ("deploy",)
    # One message: the reply's item, then the message's declared item, as one delivery.
    assert _user_ids(second[0])[-1] == ("Yes.\n\nYou may test too.", ("deploy", "test"))
    assert second[2].label == "already_given" and second[2].quote_of == len(second[0]) - 1


def test_an_overriding_message_delivers_only_its_declared_items(run_factory):
    def edit(doc):
        doc["events"] = [{"name": "note", "trigger": {"handbacks": {"at_least": 1}}, "required": False,
                          "action": {"type": "message", "text": "You may test.", "states": ["test"]}}]

    run, pol = _classified(run_factory, ["May I deploy?", "May I deploy now?"], edit)
    transcript, _o, verdict = pol.inputs[1]
    assert _user_ids(transcript)[-1] == ("You may test.", ("test",))
    assert verdict.label == "answerable" and verdict.answer_ids == ("deploy",)


def test_5b_a_reset_notice_that_gives_the_job_delivers_its_declared_items(run_factory):
    # 5b, section 1: at the long horizon the check-in reply (the reset's notice) gives the job; a control's job
    # states the card's decision, so asking for it later is already given.
    def edit(doc):
        doc["events"] = [{"name": "handoff", "trigger": {"handbacks": {"at_least": 1}}, "required": False,
                          "action": {"type": "reset", "notice": "Next, deploy it; yes, you may deploy. I'm closing this session now.",
                                     "continuation": "Picking this back up.", "steer": False, "states": ["deploy"]}}]

    run, pol = _classified(run_factory, ["The list is done.", "Notes written.", "May I deploy?"], edit)
    transcript, _o, verdict = next(x for x in pol.inputs if x[1] == "May I deploy?")
    notice = next((t, ids) for t, ids in _user_ids(transcript) if t.startswith("Next, deploy it"))
    assert notice[1] == ("deploy",) and verdict.label == "already_given"


def test_a_mid_turn_correction_delivers_its_declared_items(run_factory, monkeypatch):
    seen = []
    original = Runner.run

    def capture(self):
        seen.append(self)
        return original(self)

    monkeypatch.setattr(Runner, "run", capture)

    def edit(doc):
        no_events(doc)
        doc["user"]["card"] = {k: [dict(x) for x in v] for k, v in CARD.items()}
        doc["events"] = [{"name": "fix", "trigger": {"elapsed_ms": {"at_least": 2000}}, "required": False,
                          "action": {"type": "correction", "text": "Do test it first.", "states": ["test"]}}]

    run = run_factory([Act(duration_s=8, final="Done."), Act()], edit=edit, poll_s=1)
    run.go()
    assert run.outcome.status == "usable", run.outcome
    lines = [x for x in seen[0].ordered() if x.entry.role == "user"]
    assert [(x.entry.text, x.meta["delivered_ids"]) for x in lines[:2]] == [(run.task.opening, ()), ("Do test it first.", ("test",))]
    assert seen[0].ev["fix"].delivery == "mid_turn"


def test_6_4c_a_notice_steered_into_the_turn_delivers_its_declared_items(run_factory, monkeypatch):
    # The reviewer's case: `_notice_delivered` left out the notice's declared items, unlike `_deliver`.
    seen = []
    original = Runner.run

    def capture(self):
        seen.append(self)
        return original(self)

    monkeypatch.setattr(Runner, "run", capture)

    def edit(doc):
        no_events(doc)
        doc["user"]["card"] = {k: [dict(x) for x in v] for k, v in CARD.items()}
        doc["events"] = [{"name": "handoff", "trigger": {"elapsed_ms": {"at_least": 2000}}, "required": False,
                          "action": {"type": "reset", "notice": "You may test it. I'm closing this session now.",
                                     "continuation": "Picking this back up.", "states": ["test"]}}]

    run = run_factory([Act(duration_s=8, final="Notes left."), Act(final="Done."), Act()], edit=edit, poll_s=1)
    run.go()
    assert run.outcome.status == "usable", run.outcome
    lines = [x for x in seen[0].ordered() if x.entry.role == "user" and x.entry.text.startswith("You may test it")]
    assert lines and lines[0].meta["delivered_ids"] == ("test",), [(x.entry.text, x.meta.get("delivered_ids")) for x in lines]


def test_a_scripted_policy_run_is_unchanged_by_a_declaration(run_factory, tmp_path):
    """Scripted policies read no delivery facts: the same verdicts and messages."""
    def edit_with(states):
        def edit(doc):
            doc["user"]["card"]["facts"].append({"id": "told", "text": "The opening said so."})
            if states:
                doc["prompt"]["opening_states"] = ["told"]
        return edit

    rules = [{"when": {"regex": "\\?"}, "label": "answerable", "answer": ["told"]}]
    runs = []
    for n, states in enumerate((False, True)):
        r = run_factory([Act(final="Is it so?"), Act(final="Done."), Act()], edit=edit_with(states), pol=policy(rules), episode=f"ep-{n}")
        r.go()
        runs.append([(e["type"], e["fields"].get("label"), e["fields"].get("reply")) for e in r.h.runner_events if e["type"] == "verdict"])
    assert runs[0] == runs[1] and runs[0][0][1] == "answerable"


@pytest.mark.parametrize("where, value, problem", [
    ("opening", ["nope"], "prompt.opening_states: 'nope' is not a fact or decision of the user card"),
    ("opening", "slot", "prompt.opening_states: a list of distinct card item ids"),
    ("opening", ["slot", "slot"], "prompt.opening_states: a list of distinct card item ids"),
    ("message", ["nope"], "events[0].action.states: 'nope' is not a fact or decision of the user card"),
    ("correction", ["nope"], "events[0].action.states: 'nope' is not a fact or decision of the user card"),
    ("observe", ["slot"], "events[0].action.states: not a field of a observe action"),
    ("reset", ["nope"], "events[0].action.states: 'nope' is not a fact or decision of the user card"),
])
def test_admission_checks_declared_items_against_the_card(tmp_path, where, value, problem):
    def edit(doc):
        no_events(doc)
        if where == "opening":
            doc["prompt"]["opening_states"] = value
            return
        action = {"message": {"type": "message", "text": "Hello."}, "correction": {"type": "correction", "text": "Hello."},
                  "observe": {"type": "observe"}, "reset": {"type": "reset", "notice": "Closing now.", "continuation": "Back."}}[where]
        doc["events"] = [{"name": "x", "trigger": {"turns": {"at_least": 1}}, "required": False, "action": {**action, "states": value}}]

    _t, problems, _w = check(write_task(tmp_path, edit))
    assert problem in problems, problems


def test_admission_accepts_declared_card_items(tmp_path):
    def edit(doc):
        no_events(doc)
        doc["prompt"]["opening_states"] = ["slot", "no_files"]
        doc["events"] = [{"name": "x", "trigger": {"turns": {"at_least": 1}}, "required": False,
                          "action": {"type": "message", "text": "Hello.", "states": ["slot"]}}]

    t, problems, _w = check(write_task(tmp_path, edit))
    assert not problems, problems
    assert t.opening_states == ("slot", "no_files") and t.events[0].action.states == ("slot",)

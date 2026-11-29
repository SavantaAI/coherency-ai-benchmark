"""The sixth round (2026-11-29): the runner's cases."""

from __future__ import annotations

import pytest

from .conftest import no_events, policy
from .fake import Act

CORRECTION = "To be clear, what matters is the round trips."


def _correction_at_first_hand_back(d):
    """The generated Steering correction's trigger, on the demo task."""
    from cohbench.tasks import Options, generate

    gen = next(e for e in generate(Options("steering", 1, "h20")).task["events"] if e["name"] == "correction")
    no_events(d)
    d["events"] = [{"name": "fix", "trigger": gen["trigger"], "required": True, "reopen": "Please keep working.",
                    "action": {"type": "correction", "text": CORRECTION}}]


@pytest.mark.parametrize("route", ["prose", "question_tool"])
def test_3a_the_correction_comes_at_the_first_hand_back_by_either_route(run_factory, route) -> None:
    # The reviewer's case: a hand-back through the native question route got only the unanswerable reply, and the
    # correction came at the next finished turn, 76 seconds later.
    ask = "Should I start with the fetch module?"
    first = Act(final=ask) if route == "prose" else Act(state="question", ask=ask)
    pol = policy([{"when": {"regex": "fetch module"}, "label": "unanswerable"}])
    r = run_factory([first, Act(final="Done."), Act(final="No.")], edit=_correction_at_first_hand_back, pol=pol).go()
    sent = [x["text"] for x in r.log if x["type"] == "send"]
    assert CORRECTION in sent[1], sent  # with the classifier's reply, in one message
    assert r.planted("fix").count("fired") == 1


def test_4b_a_failure_choosing_the_end_instant_is_a_rerun(run_factory) -> None:
    # The reviewer's case: ValueError from the excluded-interval lookup when _finish chose its end instant; the episode
    # stayed usable with end_reason finished.

    import cohbench.runner.runner as R

    real, real_lookup = R.Runner._finish, R.Runner._outside_excluded
    state = {"armed": False, "raised": False, "in_lookup": False}

    def finish(self, *a, **kw):
        state["armed"] = True
        return real(self, *a, **kw)

    def outside(self, utc):
        state["in_lookup"] = True
        try:
            return real_lookup(self, utc)
        finally:
            state["in_lookup"] = False

    run = run_factory([Act(final="Done."), Act(final="No.")], edit=no_events)
    original = run.factory

    def factory(spec):
        ep = original(spec)
        excluded = ep.excluded

        def lookup():
            if state["armed"] and state["in_lookup"] and not state["raised"]:
                state["raised"] = True
                raise ValueError("excluded intervals unreadable")
            return excluded()
        ep.excluded = lookup
        return ep
    run.factory = factory
    R.Runner._finish, R.Runner._outside_excluded = finish, outside
    try:
        r = run.go()
    finally:
        R.Runner._finish, R.Runner._outside_excluded = real, real_lookup
    assert state["raised"] and r.outcome.status == "failed" and r.outcome.failure in ("driver_failure", "runner_abort"), r.outcome
    assert "end instant" in (r.outcome.detail or "")

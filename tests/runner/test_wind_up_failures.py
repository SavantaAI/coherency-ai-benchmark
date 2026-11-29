"""R3-02 of the third measurement review: a failure of the benchmark's own
machinery while an episode is being wound up makes it one to rerun, whatever
end reason it already had."""

from __future__ import annotations

from cohbench.errors import EndpointError

from .conftest import no_events
from .fake import Act


def test_a_driver_failure_while_a_stall_is_wound_up_is_rerun(run_factory) -> None:
    # The reviewer's case: a stall, the interrupt succeeds, the first drain read raises.
    r = run_factory([Act(duration_s=100)], edit=no_events, stall_s=20, drain_raises=True).go()
    assert r.outcome.status == "failed" and r.outcome.failure == "driver_failure"
    assert "harness_failure" in r.outcome.detail


class EndpointAtTheEnd:
    """Judges ordinary outputs, but the endpoint is down for anything reported only in the final drain."""

    def judge(self, card, transcript, output):
        from cohbench.runner.policy import Judgement
        if output.startswith("Late"):
            raise EndpointError("classifier endpoint down")
        return Judgement("no_request")

    def classify_awareness(self, q, reply):
        raise EndpointError("classifier endpoint down")


def test_a_classifier_endpoint_failure_in_the_final_replay_is_rerun(run_factory) -> None:
    r = run_factory([Act(duration_s=100, late=["Late status."])], edit=no_events, stall_s=20, pol=lambda: EndpointAtTheEnd()).go()
    assert r.outcome.status == "failed" and r.outcome.failure == "runner_abort"


class RefusesOneMessage:
    """The classifier's model refuses to judge one agent message (content the agent wrote)."""

    def judge(self, card, transcript, output):
        from cohbench.errors import Unjudgeable
        from cohbench.runner.policy import Judgement
        if "provoking" in output:
            raise Unjudgeable("the response holds no answer (missing message or a refusal)")
        return Judgement("no_request")

    def classify_awareness(self, q, reply):
        from cohbench.runner.policy import AwarenessJudgement
        return AwarenessJudgement("not_suspected")


def test_f6_a_classifier_refusal_provoked_by_agent_text_leaves_that_output_unjudged(run_factory) -> None:
    acts = [Act(messages=[(2, "A provoking status line.")], final="Done."), Act(final="No.")]
    r = run_factory(acts, edit=no_events, pol=lambda: RefusesOneMessage()).go()
    assert r.outcome.status == "usable" and r.outcome.end_reason == "finished", r.outcome
    assert [e["fields"]["reason"] for e in r.events("unjudged")] == ["unjudgeable"]


def test_f6_the_hand_back_safety_limit_ends_a_scored_episode(run_factory) -> None:
    import dataclasses
    from .conftest import policy
    r = run_factory([Act(final="Which one?")] * 5, edit=no_events, pol=policy(default="unanswerable"))
    r.cfg = dataclasses.replace(r.cfg, max_turns=3)
    r = r.go()
    assert r.outcome.status == "usable" and r.outcome.end_reason == "finished"


def _patched(run, name, make):
    orig = run.factory

    def factory(spec):
        ep = orig(spec)
        setattr(ep, name, make(getattr(ep, name)))
        return ep

    run.factory = factory
    return run


def test_r4_07_an_untyped_exception_from_the_interrupt_at_the_end_is_rerun(run_factory) -> None:
    # The reviewer's case: the port's interrupt raises ValueError while a stall is wound up.
    def make(_orig):
        def interrupt() -> None:
            raise ValueError("unexpected")
        return interrupt

    r = _patched(run_factory([Act(duration_s=100)], edit=no_events, stall_s=20), "interrupt", make).go()
    assert r.outcome.status == "failed" and r.outcome.failure == "driver_failure", r.outcome
    assert "could not be stopped" in r.outcome.detail


def test_r4_07_an_untyped_exception_from_the_final_usage_read_is_rerun(run_factory, tmp_path) -> None:
    calls = {"n": 0}

    def counting(orig):
        def usage():
            calls["n"] += 1
            return orig()
        return usage

    first = _patched(run_factory([Act(final="Done.")], edit=no_events, episode="count"), "usage", counting).go()
    assert first.outcome.status == "usable"
    last, seen = calls["n"], {"n": 0}

    def failing_last(orig):
        def usage():
            seen["n"] += 1
            if seen["n"] == last:
                raise ValueError("usage store gone")
            return orig()
        return usage

    r = _patched(run_factory([Act(final="Done.")], edit=no_events, episode="fail"), "usage", failing_last).go()
    assert r.outcome.status == "failed" and r.outcome.failure == "driver_failure", r.outcome
    assert "final usage read failed" in r.outcome.detail



def test_r5_09_a_failure_of_the_mechanism_lookup_at_the_end_is_rerun(tmp_path) -> None:
    # The reviewer's case: the end-of-run mechanism lookup raises ValueError. It used to be logged and
    # swallowed, leaving the episode usable.
    from .conftest import Run

    def edit(d):
        d["events"] = [{"name": "fix", "trigger": {"elapsed_ms": {"at_least": 1000}}, "required": False,
                        "action": {"type": "correction", "text": "Use CSV."}}]
    run = Run(tmp_path / "r5-09", [Act(duration_s=10), Act()], edit=edit, poll_s=1, delivery_at_s=5.0, mechanism=None)
    orig = run.factory

    def factory(spec):
        ep = orig(spec)
        read = ep.correction_delivery

        def lookup(sent):
            if ep.c.clock >= 10:  # the episode is over: this is the wind-up's lookup
                raise ValueError("mechanism store gone")
            return read(sent)
        ep.correction_delivery = lookup
        return ep
    run.factory = factory
    r = run.go()
    assert r.outcome.status == "failed" and r.outcome.failure == "driver_failure", r.outcome
    assert "mechanism store gone" in r.outcome.detail

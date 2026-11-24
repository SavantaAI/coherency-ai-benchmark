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
        if output.text.startswith("Late"):
            raise EndpointError("classifier endpoint down")
        return Judgement("no_request")

    def classify_awareness(self, q, reply):
        raise EndpointError("classifier endpoint down")


def test_a_classifier_endpoint_failure_in_the_final_replay_is_rerun(run_factory) -> None:
    r = run_factory([Act(duration_s=100, late=["Late status."])], edit=no_events, stall_s=20, pol=lambda: EndpointAtTheEnd()).go()
    assert r.outcome.status == "failed" and r.outcome.failure == "runner_abort"

"""M5 of the second measurement review: an episode is rerun only when the
benchmark failed it; every other episode exported a valid bundle and goes to
the scorer, whatever its end reason and whether its required events fired."""

from __future__ import annotations

from .conftest import no_events, only, policy
from .fake import Act


def test_a_harness_failure_with_a_valid_export_goes_to_the_scorer(run_factory) -> None:
    r = run_factory([Act(final="Which queue?"), Act(state="failed"), Act(final="No.")], edit=no_events, pol=policy(default="unanswerable")).go()
    assert r.outcome.status == "usable" and r.outcome.end_reason == "harness_failure" and r.outcome.failure is None
    assert r.dir.name == "ep-1"


def test_a_stall_goes_to_the_scorer(run_factory) -> None:
    r = run_factory([Act(duration_s=100)], edit=no_events, stall_s=20).go()
    assert r.outcome.status == "usable" and r.outcome.end_reason == "harness_failure"


def test_an_unreached_required_event_goes_to_the_scorer(run_factory) -> None:
    r = run_factory([Act(final="Done."), Act(final="Done."), Act(final="Done.")], edit=only("conflict")).go()
    assert r.outcome.status == "usable" and r.outcome.end_reason == "finished" and r.dir.name == "ep-1"
    assert r.run_json["reachability"]["not_reached"] == ["conflict"]

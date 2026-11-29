"""R3-03 of the third measurement review (main's fault, also fixed on the
codex-subscription branch as R4-05): an output whose judgement ran out of
time (`deadline`) may be unjudged in any episode; the other reasons keep the
budget-cutoff condition."""

from __future__ import annotations

from cohbench.trajectory import Hints, RunnerEvent, Segment, scorer_view, t3
from cohbench.trajectory.bundle import verdict_coverage

from . import mini
from .conftest import run


def test_an_output_unjudged_for_its_deadline_is_valid_in_an_episode_that_finished():
    th = mini.thread()
    r = mini.run_rec(th["id"], 1, 0, 9)
    note = mini.dynamic(r, 1, 1.1, "mcp__t3-code__send_to_user", {"message": "Working on it."},
                        {"content": [], "structuredContent": {"sentMessage": "Working on it."}})
    final = mini.assistant(r, 8.5, "Done.")
    evs = [RunnerEvent("unjudged", mini.ts(1.2), {"item": note["id"]}, {"reason": "deadline"}),
           RunnerEvent("verdict", mini.ts(9.5), {"item": final["id"]}, {"label": "no_request", "reply": None}),
           RunnerEvent("episode_end", mini.ts(10), None, {"reason": "finished"})]
    res = run([Segment(t3.from_export(mini.export([(th, [r], [mini.user(r, 0, "go"), note, final])])))], hints=Hints(runner=evs))
    v = scorer_view(res.trajectory)
    assert [e["reason"] for e in v.events if e["type"] == "unjudged"] == ["deadline"]
    assert verdict_coverage(v) == []
    for e in v.events:
        if e["type"] == "unjudged":
            e["reason"] = "cutoff"
    assert verdict_coverage(v) == ["unjudged outputs need a budget cutoff at the end"]

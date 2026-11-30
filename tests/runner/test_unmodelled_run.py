"""Round 4, R4-01 and R4-02: a run T3 started on its own makes the episode
one that is rerun, on every path that waits on the driver, and in the
scorer and the report."""

from __future__ import annotations

import dataclasses
import json

from tests.runner.fake import Act, FakeEpisode
from tests.runner.test_runner import _reset_mid_turn, budgets, chain, no_events


def _wake_after_interrupt(monkeypatch):
    """Only the first wait after an interrupt reports a T3-started run: what
    a drain, and not the main loop, sees."""
    real_wait, real_interrupt = FakeEpisode.wait, FakeEpisode.interrupt

    def interrupt(self):
        self._woken = getattr(self, "_woken", 0) or 1
        return real_interrupt(self)

    def wait(self, timeout_s):
        turn = real_wait(self, timeout_s)
        if getattr(self, "_woken", 0) == 1:
            self._woken = 2
            return dataclasses.replace(turn, unmodelled_runs=("run-woken",))
        return turn

    monkeypatch.setattr(FakeEpisode, "interrupt", interrupt)
    monkeypatch.setattr(FakeEpisode, "wait", wait)


def _log(r):
    return [json.loads(x) for x in (r.outcome.path / "runner" / "events.jsonl").read_text().splitlines()]


def test_a_run_seen_only_by_the_drain_at_a_cutoff_makes_the_episode_rerun(run_factory, monkeypatch):
    _wake_after_interrupt(monkeypatch)
    r = run_factory([Act(duration_s=100)], edit=chain(no_events, budgets(elapsed_ms=20_000))).go()
    assert r.outcome.end_reason == "unmodelled_run" and r.outcome.status == "failed"
    assert [e["runs"] for e in _log(r) if e["type"] == "unmodelled_run"] == [["run-woken"]]


def test_a_run_seen_by_the_drain_at_a_reset_grace_ends_the_episode(run_factory, monkeypatch):
    _wake_after_interrupt(monkeypatch)
    acts = [Act(duration_s=300, writes=[(2, "out/step1.txt", "one"), (8, "notes/NOTES.md", "notes")], messages=[(20, "Still on step 2.")]),
            Act(duration_s=5, final="Done."), Act()]
    r = run_factory(acts, edit=lambda d: _reset_mid_turn(d, grace_ms=30_000), poll_s=5).go()
    assert r.outcome.end_reason == "unmodelled_run" and any(e["type"] == "reset_grace" for e in _log(r))


def test_every_wait_on_the_driver_goes_through_one_check():
    import inspect

    from cohbench.runner.runner import Runner

    for name in ("_loop", "_interrupt_and_drain", "_confirm_late_hand_back"):
        assert "self._note_unmodelled(" in inspect.getsource(getattr(Runner, name)), name
    assert 'detail, reason, budget = self._unmodelled_detail(), "unmodelled_run", None' in inspect.getsource(Runner._wind_up)


def test_the_scorer_writes_a_rerun_marker_and_the_report_counts_it_by_reason(tmp_path):
    from cohbench.scoring import load, score_episode
    from tests.scoring.test_routing import DECISION, sibling

    b = sibling("B")
    b.fired()
    b.out("Larger or smaller?", label="answerable", reply=DECISION)
    d = b.write(tmp_path / "ep")
    doc = json.loads((d / "episode.json").read_text())
    doc["end"]["reason"] = "unmodelled_run"
    (d / "episode.json").write_text(json.dumps(doc))
    s = score_episode(load(d, validate=False))
    assert s["rerun_required"] is True and s["rerun_reason"] == "unmodelled_run" and s["score"] is None and s["reported"] is None
    # The report's one count of reruns by reason, per cell (F6), takes this unit's reasons too.
    from cohbench.scoring import report
    from tests.scoring import synth as S

    marker = lambda eid, why: {**S.steer(eid, 1, None), "rerun_required": True, "rerun_reason": why, "score": None, "reported": None}  # noqa: E731
    rep = report.build(S.write(tmp_path / "r", [marker("a-1", "unmodelled_run"), marker("a-2", "subscription_limit")],
                               {"a": {"model": "gpt-6-sol", "harness": "codex"}}), resamples=0)
    assert rep["sections"][0]["tables"][0]["rows"][0]["reruns_by_reason"] == {"subscription_limit": 1, "unmodelled_run": 1}


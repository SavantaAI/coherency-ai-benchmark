"""The seventh round (2026-11-29): the runner's cases."""

from __future__ import annotations

from .conftest import policy
from .fake import Act


def _reset_after_first_turn(d):
    d["events"] = [e for e in d["events"] if e["name"] == "handoff"]
    d["events"][0]["trigger"] = {"turns": {"at_least": 1}}


# Section 1, line 3: which message was quoted comes from the classifier's verdict --------------------------------


def test_1_3_the_verdict_records_whether_its_quoted_message_was_sent_before_the_reset(run_factory):
    pol = policy([{"when": {"regex": "which file"}, "label": "already_given", "quote_match": "out/summary\\.txt"},
                  {"when": {"regex": "where was I"}, "label": "already_given", "quote_match": "pick up where"}])
    acts = [Act(final="Started."), Act(final="Notes left."), Act(final="Hi. And which file should the summary go to?"),
            Act(final="Sorry, where was I?"), Act(final="Done.")]
    r = run_factory(acts, edit=_reset_after_first_turn, pol=pol).go()
    given = [v["fields"] for v in r.events("verdict") if v["fields"]["label"] == "already_given"]
    # The opening (before the reset) and the continuation (the reset's own message, not before it).
    assert [v["quoted_before_reset"] for v in given] == [True, False], given


# 4a: the marker names what ran ------------------------------------------------------------------------------------


def test_4a_the_marker_names_the_versions_the_run_recorded(capsys, tmp_path):
    # The reviewer's case: two runs launched with --harness-version 1.0 recorded Pi 1.1 and failed at close; both
    # markers named 1.0, and a later Pi 1.0 launch was refused.
    import json
    from pathlib import Path

    from cohbench.runner.__main__ import main

    from .fake import FakeClock, FakeEpisode
    from .test_cli import DEMO

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": []}))
    clock = FakeClock()

    def run(episode, recorded, **kw):
        args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "claude-haiku-5-5", "--upstream", "real:/nonexistent/key",
                "--mode", "default", "--out", str(tmp_path / "out"), "--policy", f"scripted:{rules}", "--episode", episode,
                "--harness-version", "1.0", "--driver-version", "driver-1", "--t3-version", "0.1.12-nightly.20261121.5051"]
        factory = lambda spec: FakeEpisode([Act(final="Done.")], tmp_path / f"drv-{episode}", clock, harness_version=recorded, **kw)  # noqa: E731
        # The driver and T3 versions the flags give are the ones the fake records; only the harness version differs.
        code = main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow)
        captured = capsys.readouterr()
        return code, json.loads(captured.out), captured.err

    for episode in ("a", "b"):
        code, out, err = run(episode, "1.1", close_error=True)
        assert out["status"] == "failed"  # the outcome is not changed
        marker = json.loads((Path(out["path"]) / "rerun.score.json").read_text())
        assert marker["configuration"]["harness_version"] == "1.1"
        assert "harness_version" in err and "1.1" in err
        launch = json.loads((Path(out["path"]) / "launch.json").read_text())
        assert launch["flags_disagree"] == {"harness_version": {"flag": "1.0", "recorded": "1.1"}}
    code, out, _err = run("c", "1.0")
    assert code == 0 and out["status"] == "usable"


# 4b: wind-up, by structure ----------------------------------------------------------------------------------------


import pytest  # noqa: E402

from .conftest import no_events  # noqa: E402


@pytest.mark.parametrize("where", ["notice", "origin", "excluded", "episode_end_log"])
def test_4b_a_failed_lookup_or_log_write_at_the_end_is_a_rerun(run_factory, monkeypatch, where):
    # The reviewer's cases: a ValueError injected into the final clock-origin lookup, the final excluded-interval
    # lookup, or the raw episode_end log write each left the episode usable and finished.
    import cohbench.runner.runner as R
    from cohbench.runner.eventlog import EventLog

    state = {"final": False, "raised": False}
    real_at = R.Runner._clock_ms_at

    def clock_ms_at(self, t, *a, **kw):
        armed = self.end is None and self._noticed_ms is not None  # the end's own elapsed time, in _finish
        state["final"] = armed
        try:
            return real_at(self, t, *a, **kw)
        finally:
            state["final"] = False
    monkeypatch.setattr(R.Runner, "_clock_ms_at", clock_ms_at)

    if where == "notice":
        real_elapsed = R.Runner.elapsed_ms

        def elapsed_ms(self):
            state["final"] = self._strict_clock and self._noticed_ms is None
            try:
                return real_elapsed(self)
            finally:
                state["final"] = False
        monkeypatch.setattr(R.Runner, "elapsed_ms", elapsed_ms)

    def raise_once():
        if state["final"] and not state["raised"]:
            state["raised"] = True
            raise ValueError(f"{where} unreadable")

    if where == "episode_end_log":
        real_write = EventLog.write

        def write(self, type, **fields):
            if type == "episode_end" and not state["raised"]:
                state["raised"] = True
                raise ValueError("the log cannot be written")
            return real_write(self, type, **fields)
        monkeypatch.setattr(EventLog, "write", write)

    run = run_factory([Act(final="Done."), Act(final="No.")], edit=no_events)
    original = run.factory

    def factory(spec):
        ep = original(spec)
        if where in ("notice", "origin"):
            origin = ep.origin_utc
            ep.origin_utc = lambda: (raise_once(), origin())[1]
        elif where == "excluded":
            excluded = ep.excluded
            ep.excluded = lambda: (raise_once(), excluded())[1]
        return ep
    run.factory = factory
    run.go()
    assert state["raised"]
    assert run.outcome.status == "failed" and run.outcome.end_reason != "finished", (run.outcome.status, run.outcome.end_reason)
    if where == "notice":
        assert "the episode clock could not be read" in run.outcome.detail


# 4c: reopens compare with the previous check-in ------------------------------------------------------------------


def test_4c_restoring_an_item_after_a_regression_is_progress(run_factory):
    # The reviewer's case: checked in with two items right, regressed to one, then restored the second. The counter went
    # 0, 1, 2; restoring is more right than at the previous check-in, so it starts the count again.
    items = [f"admin/{n}.txt" for n in range(1, 4)]

    def edit(d):
        no_events(d)
        d["reachability"] = {"max_reopens": 2}
        d["events"] = [{"name": "handoff", "trigger": {"count": {"of": [{"content_matches": {"path": p, "regex": "^ok$"}} for p in items],
                                                                  "at_least": 3}},
                        "action": {"type": "reset", "notice": "I'm closing this session now.", "continuation": "Picking this back up.",
                                   "steer": False},
                        "required": True, "reopen": "The admin list isn't done yet."}]
    acts = [Act(duration_s=3, writes=[(1, items[0], "ok\n"), (2, items[1], "ok\n")], final="Two done."),
            Act(duration_s=3, writes=[(1, items[1], "broken\n")], final="One now."),
            Act(duration_s=3, writes=[(1, items[1], "ok\n")], final="Two again."),
            Act(final="Still two."), Act(final="Still two."), Act(final="No.")]
    r = run_factory(acts, edit=edit, poll_s=1).go()
    assert [x["used"] for x in r.log if x["type"] == "reopen"][:3] == [0, 1, 0]

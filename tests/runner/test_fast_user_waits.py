"""`--fast-user-waits` (2026-11-30): a user wait with the whole tree idle costs no more real time than it needs. The reply
goes as soon as what the wait exists for is done; the record reads as if the full delay had passed (the wait's charge is
the scheduled delay, the user-wait budget is charged it, the elapsed budget counts the part not slept). Recorded
timestamps stay real. Without the option nothing differs."""

from __future__ import annotations

import dataclasses

from .conftest import policy
from .fake import Act


def _reset_after_first_turn(d):
    d["events"] = [e for e in d["events"] if e["name"] == "handoff"]
    d["events"][0]["trigger"] = {"turns": {"at_least": 1}}


def _go(run_factory, fast, episode):
    pol = policy([{"when": {"regex": "which file"}, "label": "already_given", "quote_match": "out/summary\\.txt"},
                  {"when": {"regex": "anything else"}, "label": "unanswerable"}])
    acts = [Act(final="Started."), Act(final="Notes left."), Act(final="Hi. And which file should the summary go to?"),
            Act(final="Is there anything else?"), Act(final="Done.")]
    run = run_factory(acts, edit=_reset_after_first_turn, pol=pol, episode=episode)
    run.cfg = dataclasses.replace(run.cfg, fast_user_waits=fast)
    slept: list[float] = []

    def sleep(s):
        slept.append(s)
        run.clock.sleep(s)
    run.go(sleep=sleep)
    return run, slept


def test_the_same_episode_without_sleeping_out_the_delay(run_factory):
    slow, slow_sleeps = _go(run_factory, False, "slow")
    fast, fast_sleeps = _go(run_factory, True, "fast")
    planned = slow.task.return_delay_ms
    assert slow.fake.handoff_problems == [] and fast.fake.handoff_problems == []
    # The same messages in the same order, with the same verdicts.
    assert [(x["kind"], x["text"]) for x in fast.sends()] == [(x["kind"], x["text"]) for x in slow.sends()]
    assert [v["fields"]["label"] for v in fast.events("verdict")] == [v["fields"]["label"] for v in slow.events("verdict")]
    # Every reply wait is charged the scheduled delay, in both runs; with the option its unslept part is recorded.
    for r in (slow, fast):
        waits = [w["fields"] for w in r.events("wait") if w["fields"]["ended"] == "reply"]
        assert waits and all(w["charged_ms"] == planned for w in waits), waits
    assert all("unslept_ms" not in w["fields"] for w in slow.events("wait"))
    assert all(w["fields"]["unslept_ms"] > 0 for w in fast.events("wait") if w["fields"]["ended"] == "reply")
    assert slow.run_json["budgets"]["consumed"]["user_wait_ms"] == fast.run_json["budgets"]["consumed"]["user_wait_ms"]
    # The delay was slept without the option and not with it: no sleep comes near the return delay.
    assert max(slow_sleeps) >= planned / 1000 / 2 and max(fast_sleeps, default=0) < planned / 1000 / 2, (slow_sleeps, fast_sleeps)
    assert fast.run_json["fast_user_waits"]["on"] is True and fast.run_json["fast_user_waits"]["unslept_ms"] > 0
    assert slow.run_json["fast_user_waits"] == {"on": False, "unslept_ms": 0, "waits": 0}


def test_the_flag_and_the_launch_record(capsys, tmp_path):
    import json
    from pathlib import Path

    from cohbench.runner.__main__ import main

    from .fake import FakeClock, FakeEpisode
    from .test_cli import DEMO

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"format": "cohbench-scripted-policy", "version": 1, "rules": [
        {"when": {"regex": "anything else"}, "label": "unanswerable"}]}))
    clock = FakeClock()
    out = {}
    for fast in (False, True):
        args = ["run", "--task", str(DEMO), "--harness", "pi", "--model", "claude-haiku-5-5", "--upstream", "real:/nonexistent/key",
                "--mode", "default", "--out", str(tmp_path / "out"), "--policy", f"scripted:{rules}", "--episode", f"e{int(fast)}",
                *(["--fast-user-waits"] if fast else [])]
        factory = lambda spec: FakeEpisode([Act(final="Is there anything else?"), Act(final="Done.")],  # noqa: E731
                                           tmp_path / f"drv-{fast}", clock)
        assert main(args, factory=factory, sleep=clock.sleep, utcnow=clock.utcnow) == 0
        out[fast] = json.loads((Path(json.loads(capsys.readouterr().out)["path"]) / "launch.json").read_text())["fast_user_waits"]
    assert out[False] == {"on": False, "unslept_ms": 0, "waits": 0}
    assert out[True]["on"] is True and out[True]["waits"] >= 1 and out[True]["unslept_ms"] > 0

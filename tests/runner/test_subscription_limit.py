"""Round neon, M3: a subscription's own usage limit is the benchmark's
failure. The gateway records it, the driver ends the episode with a reason
of its own, the episode is rerun, and a batch stops launching on the route."""

from __future__ import annotations

import json

import pytest


def test_the_driver_ends_the_episode_with_subscription_limit():
    import time as _t
    from types import SimpleNamespace

    from cohbench.driver.episode import Episode, SubscriptionLimit
    from tests.driver.test_units import OK_ROW, _cred_episode, _log_tar, _rows

    limit = {"id": "r9", "time": "2026-11-23T10:00:09Z", "status": 429, "credential_kind": "chatgpt_auth", "account_problem": "usage_limit_reached"}
    mp = pytest.MonkeyPatch()
    try:
        ep, _ = _cred_episode(mp, [_log_tar({"requests.jsonl": _rows(OK_ROW, limit)})])
        with pytest.raises(SubscriptionLimit, match="usage_limit_reached") as e:
            ep._check_credential(_t.monotonic() + 30)
        assert e.value.end_reason == "subscription_limit" and ep.failure is not None
    finally:
        mp.undo()
    from cohbench.runner.adapter import DriverEpisode

    mapped = DriverEpisode._err(SimpleNamespace(), SubscriptionLimit("limit"))
    assert mapped.reason == "subscription_limit" and isinstance(Episode, type)


def test_the_runner_ends_with_subscription_limit_and_the_scorer_marks_a_rerun(run_factory, tmp_path):
    from tests.runner.fake import Act, FakeEpisode

    from cohbench.runner.port import EpisodeFailure
    from cohbench.scoring.score import UNUSABLE_ENDS

    real_wait = FakeEpisode.wait

    def wait(self, timeout_s):
        raise EpisodeFailure("the model API refused the subscription's use (usage_limit_reached)", reason="subscription_limit")

    FakeEpisode.wait = wait
    try:
        r = run_factory([Act(final="Done.")]).go()
    finally:
        FakeEpisode.wait = real_wait
    assert r.outcome.end_reason == "subscription_limit" and r.outcome.status == "failed" and "subscription_limit" in UNUSABLE_ENDS


def test_a_batch_stops_launching_after_the_first_limit():
    from tests.pipeline.real import stopped_by_limit

    assert stopped_by_limit([{"instance": "a", "end_reason": "finished"}]) is None
    assert stopped_by_limit([{"instance": "a", "end_reason": "finished"}, {"instance": "b", "end_reason": "subscription_limit"}])["instance"] == "b"

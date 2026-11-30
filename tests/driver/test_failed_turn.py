"""A live fault (2026-11-30, 57 episodes): a failed turn that was not the
product's own failure was recorded `usable`, `harness_failure`. Records
shaped as those episodes' gateway logs and T3 error items, nothing
identifying."""

from __future__ import annotations

from datetime import datetime, timezone

from cohbench.driver import gateway_log

T0 = datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc)
T1 = datetime(2026, 11, 30, 14, 41, tzinfo=timezone.utc)
CALL = {"method": "POST", "route_path": "/backend-api/codex/responses", "usage_format": "openai"}


def rec(time, **fields):
    return {"time": time, **fields}


# gpt-6.2-astra at its limit: Codex's three retries of one call, each the provider's 429.
RATE_LIMITED = [rec("2026-11-30T14:30:33.763Z", method="GET", route_path="/backend-api/codex/responses", status=426, gateway_error="websocket_not_relayed"),
                *(rec(t, **CALL, status=429, usage_status="unavailable", upstream_error_type="rate_limit_error",
                      upstream_error_code="turn_rate_limit_exceeded", retry_after_s=414)
                  for t in ("2026-11-30T14:30:33.793Z", "2026-11-30T14:37:28.286Z", "2026-11-30T14:40:39.220Z"))]
# "workspace routing discovery failed": the accounts check could not reach the provider (a name lookup failed).
ROUTING = [rec(t, method="GET", route_path="/backend-api/wham/accounts/check", status=502, gateway_error="upstream_unreachable", upstream_error="gaierror")
           for t in ("2026-11-30T14:31:05.887Z", "2026-11-30T14:31:07.479Z", "2026-11-30T14:31:10.977Z")]
# "The provider event stream closed unexpectedly": the last model call looks ordinary; the harness process was killed.
CLOSED = [rec("2026-11-30T14:39:58.501Z", **CALL, status=200, usage_status="complete", relay_complete=False, closed_by="client"),
          rec("2026-11-30T14:40:11.375Z", **CALL, status=200, usage_status="unavailable", relay_complete=False, closed_by="client")]
STREAM_ERROR = "Provider error | The provider event stream closed unexpectedly. Retry the turn; if it keeps failing, check the provider and server logs."
KILLED_LOG = ("  [cause]: CodexAppServerTransportError: Codex App Server transport operation 'read-process-exit-status' failed.\n"
              "      [cause]: Error: Process interrupted due to receipt of signal: 'SIGKILL'\n")


def test_a_failed_turn_whose_model_calls_ended_in_the_provider_s_rate_limit_is_provider_rate_limit_with_its_retry_after():
    """Ruling: a 429 naming a rate or capacity limit is the provider's and the launcher's state, a rerun of its own."""
    msg, reason = gateway_log.failed_turn_problem(RATE_LIMITED, started=T0, ended=T1)
    assert reason == "provider_rate_limit" and "turn_rate_limit_exceeded" in msg and "retry_after_s=414" in msg


def test_a_429_that_names_neither_a_usage_nor_a_rate_limit_stays_provider_failure():
    other = [rec("2026-11-30T14:30:33.793Z", **CALL, status=429, upstream_error_type="invalid_request_error", upstream_error_code="something_else")]
    bare = [rec("2026-11-30T14:30:33.793Z", **CALL, status=429)]
    for records in (other, bare):
        msg, reason = gateway_log.failed_turn_problem(records, started=T0, ended=T1)
        assert reason == "provider_failure" and "429" in msg


def test_provider_rate_limit_is_a_rerun_that_does_not_count_toward_the_two_rerun_limit():
    from cohbench.driver.episode import ProviderRateLimit, classified
    from cohbench.scoring.measures import exhausted
    from cohbench.scoring.score import NOT_COUNTED_REASONS, RERUN_REASONS

    assert isinstance(classified("x", "provider_rate_limit"), ProviderRateLimit) and ProviderRateLimit.end_reason == "provider_rate_limit"
    assert "provider_rate_limit" in RERUN_REASONS and "provider_rate_limit" in NOT_COUNTED_REASONS
    assert exhausted(["provider_rate_limit"] * 3) is None and exhausted(["provider_failure"] * 2) == "provider_failure"


def test_the_launch_record_carries_the_retry_after():
    from cohbench.runner.__main__ import retry_after_of

    assert retry_after_of("provider_rate_limit", "driver: a model call ... (upstream 429 rate_limit_error/turn_rate_limit_exceeded, retry_after_s=414)") == 414
    assert retry_after_of("provider_failure", "retry_after_s=414") is None and retry_after_of("provider_rate_limit", "no hint") is None


def test_the_account_s_usage_limit_on_a_model_call_is_subscription_limit():
    limited = [rec("2026-11-30T14:30:33.793Z", **CALL, status=429, account_problem="usage_limit_reached", upstream_error_type="usage_limit_reached")]
    assert gateway_log.failed_turn_problem(limited, started=T0, ended=T1)[1] == "subscription_limit"


def test_a_failed_turn_whose_accounts_check_could_not_reach_the_provider_is_a_provider_failure():
    msg, reason = gateway_log.failed_turn_problem(ROUTING, started=T0, ended=T1)
    assert reason == "provider_failure" and "/backend-api/wham/accounts/check" in msg


def test_a_harness_process_killed_from_outside_is_a_provider_failure_and_a_crash_of_its_own_is_not():
    msg, reason = gateway_log.failed_turn_problem(CLOSED, started=T0, ended=T1, errors=[STREAM_ERROR], harness_log=lambda: KILLED_LOG)
    assert reason == "provider_failure" and "SIGKILL" in msg
    assert gateway_log.failed_turn_problem(CLOSED, started=T0, ended=T1, errors=[STREAM_ERROR], harness_log=lambda: "exited with code 1") is None
    assert gateway_log.failed_turn_problem(CLOSED, started=T0, ended=T1, errors=["Provider error | something else"], harness_log=lambda: KILLED_LOG) is None


def test_the_designed_refusals_and_an_ordinary_turn_are_no_fault():
    ok = [RATE_LIMITED[0], rec("2026-11-30T14:31:00.000Z", method="GET", route_path="/backend-api/wham/usage", status=403, gateway_error="path_not_allowed"),
          rec("2026-11-30T14:32:00.000Z", **CALL, status=200, usage_status="complete")]
    assert gateway_log.failed_turn_problem(ok, started=T0, ended=T1) is None
    assert gateway_log.failed_turn_problem(RATE_LIMITED, started=T1, ended=None) is None  # calls before the turn are not its own


def test_the_driver_raises_the_failed_turn_s_reason_at_the_hand_back(monkeypatch):
    """At a failed turn's hand-back the driver classifies by this rule and ends the episode with its reason."""
    import time as _t
    from types import SimpleNamespace

    import pytest

    from cohbench.driver.episode import Episode, ProviderFailure

    ep = Episode.__new__(Episode)
    ep.failure = None
    ep.env = SimpleNamespace(site=SimpleNamespace(gateway=SimpleNamespace(name="gw")), harness=SimpleNamespace(logs=lambda: KILLED_LOG))
    monkeypatch.setattr(ep, "_gateway_records", lambda name, **kw: CLOSED, raising=False)
    ep._check_credential(_t.monotonic() + 30, failed=False, started=T0, ended=T1, errors=[STREAM_ERROR])  # not failed: nothing
    with pytest.raises(ProviderFailure, match="SIGKILL"):
        ep._check_credential(_t.monotonic() + 30, failed=True, started=T0, ended=T1, errors=[STREAM_ERROR])

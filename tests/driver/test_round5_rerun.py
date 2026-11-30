"""Round 5, 1.2: what is not the agent's doing is a rerun, by one rule read
from the gateway's records: an account limit, an error the gateway itself
raised, and a provider fault on a model call started in a failed turn."""

from __future__ import annotations

import time as _t
from datetime import datetime

import pytest

from cohbench.env import Upstream
from cohbench.env.site import CHATGPT, EXPLABS
from tests.driver.test_units import OK_ROW, _cred_episode, _log_tar, _rows

CUT = {"id": "r3", "time": "2026-11-23T10:00:03Z", "method": "POST", "route_path": "/backend-api/codex/responses", "usage_format": "openai",
       "status": 200, "gateway_error": "credential_in_response"}
CALL_503 = {"id": "r4", "time": "2026-11-23T10:00:04Z", "method": "POST", "route_path": "/backend-api/codex/responses", "usage_format": "openai",
            "status": 503}
TURN_START = datetime.fromisoformat("2026-11-23T10:00:03Z")
DESIGNED = [{"id": "r5", "time": "2026-11-23T10:00:01Z", "method": "GET", "route_path": "/backend-api/codex/responses", "status": 426,
             "gateway_error": "websocket_not_relayed"},
            {"id": "r6", "time": "2026-11-23T10:00:01Z", "method": "GET", "route_path": "/backend-api/wham/usage", "status": 403,
             "gateway_error": "path_not_allowed"},
            {"id": "r7", "time": "2026-11-23T10:00:02Z", "method": "POST", "route_path": "/backend-api/codex/responses", "usage_format": "openai",
             "status": 200, "gateway_error": "sse_event_too_large"}]


@pytest.mark.parametrize(("provider", "path"), [(CHATGPT, CUT["route_path"]), (EXPLABS, "/v1/chat/completions")], ids=["chatgpt", "explabs"])
def test_a_call_the_gateway_cut_is_a_gateway_refusal_at_the_hand_back(provider, path):
    from cohbench.driver.episode import GatewayRefusal

    mp = pytest.MonkeyPatch()
    try:
        ep, _ = _cred_episode(mp, [_log_tar({"requests.jsonl": _rows(OK_ROW, {**CUT, "route_path": path})})])
        ep.upstream = Upstream.scripted(provider=provider)
        with pytest.raises(GatewayRefusal, match="credential_in_response") as e:
            ep._check_credential(_t.monotonic() + 30)
        assert e.value.end_reason == "gateway_refusal"
    finally:
        mp.undo()


def test_designed_refusals_and_an_oversized_event_stay_the_product_s():
    """WebSocket 426, a path off the allow list and an oversized event (which
    can be the model's own output) raise nothing; the episode goes on."""
    mp = pytest.MonkeyPatch()
    try:
        ep, _ = _cred_episode(mp, [_log_tar({"requests.jsonl": _rows(OK_ROW, *DESIGNED)})])
        ep._check_credential(_t.monotonic() + 30)
        ep._check_credential(_t.monotonic() + 30, failed=True, started=datetime.fromisoformat("2026-11-23T10:00:00Z"))
    finally:
        mp.undo()


@pytest.mark.parametrize(("provider", "path"), [(CHATGPT, CALL_503["route_path"]), (EXPLABS, "/v1/chat/completions")], ids=["chatgpt", "explabs"])
def test_a_5xx_in_a_failed_turn_is_a_provider_failure_and_in_a_finished_turn_is_not(provider, path):
    from cohbench.driver.episode import ProviderFailure

    mp = pytest.MonkeyPatch()
    try:
        prev = {**CALL_503, "route_path": path, "id": "earlier", "time": "2026-11-23T10:00:01Z"}
        current = {**CALL_503, "route_path": path}
        ep, _ = _cred_episode(mp, [_log_tar({"requests.jsonl": _rows(OK_ROW, prev)}), _log_tar({"requests.jsonl": _rows(OK_ROW, prev, current)})])
        ep.upstream = Upstream.scripted(provider=provider)
        ep._check_credential(_t.monotonic() + 30)  # the turn did not fail: the product went on
        with pytest.raises(ProviderFailure, match="upstream 503") as e:
            ep._check_credential(_t.monotonic() + 30, failed=True, started=TURN_START)
        assert e.value.end_reason == "provider_failure"
    finally:
        mp.undo()


def test_an_api_key_route_reads_the_records_even_when_a_turn_succeeded():
    from types import SimpleNamespace

    from cohbench.driver.episode import GatewayRefusal

    mp = pytest.MonkeyPatch()
    try:
        ep, seen = _cred_episode(mp, [_log_tar({"requests.jsonl": _rows(OK_ROW, CUT)})])
        ep.upstream = SimpleNamespace(provider=SimpleNamespace(credential="api_key"))
        with pytest.raises(GatewayRefusal):
            ep._check_credential(_t.monotonic() + 30)
        assert len(seen) == 1
    finally:
        mp.undo()


def test_the_stopped_log_and_a_probe_copy_classify_by_the_same_rule():
    from cohbench.driver.episode import GatewayRefusal, SubscriptionLimit, classified

    mp = pytest.MonkeyPatch()
    try:
        limit = {"id": "r9", "time": "2026-11-23T10:00:09Z", "status": 429, "account_problem": "usage_limit_reached"}
        ep, _ = _cred_episode(mp, [_log_tar({"requests.jsonl": _rows(OK_ROW, limit)})])
        msg, reason = ep.check_stopped_gateway("gw-main")
        assert reason == "subscription_limit" and isinstance(classified(msg, reason), SubscriptionLimit)
        ep, _ = _cred_episode(mp, [_log_tar({"requests.jsonl": _rows(OK_ROW, {**CUT, "route_path": "/v1/chat/completions"})})])
        ep.upstream = Upstream.scripted(provider=EXPLABS)
        msg, reason = ep.check_stopped_gateway("gw-copy")
        assert reason == "gateway_refusal" and isinstance(classified(msg, reason), GatewayRefusal)
    finally:
        mp.undo()
    import inspect

    from cohbench.driver import episode, export
    from cohbench.runner import run

    assert 'raise ExportFailed("credential", [stopped[0]], end_reason=stopped[1])' in inspect.getsource(export)
    assert "cred = classified(*found)" in inspect.getsource(episode.Episode)
    assert 's.fail(exc.end_reason or "export_rejected"' in inspect.getsource(run)


def test_the_account_s_state_does_not_count_toward_an_unjudged_instance():
    from cohbench.scoring.measures import exhausted

    assert exhausted(["subscription_limit"] * 3) is None and exhausted(["login_refused"] * 2) is None
    assert exhausted(["gateway_refusal"] * 2) == "gateway_refusal" and exhausted(["provider_failure"] * 2) == "provider_failure"


def test_a_login_the_open_refused_is_login_refused():
    from types import SimpleNamespace

    from cohbench.driver.episode import LoginRefused, check_credential_lifetime

    up = SimpleNamespace(key=SimpleNamespace(kind="chatgpt_auth", info=lambda k: _t.time() + 60))
    with pytest.raises(LoginRefused) as e:
        check_credential_lifetime(up, 1200)
    assert e.value.end_reason == "login_refused"
    import inspect

    from cohbench.runner import adapter, run

    assert "raise LoginRefused(str(exc)) from None" in inspect.getsource(adapter.DriverEpisode.__init__)
    assert 's.fail(getattr(exc, "end_reason", None) or "driver_failure"' in inspect.getsource(run)


def test_only_failed_turn_calls_can_cause_a_provider_failure(monkeypatch):
    from cohbench.driver.episode import ProviderFailure

    success = {**CALL_503, "id": "later", "status": 200, "time": "2026-11-23T10:00:05Z"}
    ep, _ = _cred_episode(monkeypatch, [_log_tar({"requests.jsonl": _rows(CALL_503)})])
    ep._check_credential(started=TURN_START)
    ep._check_credential(failed=True, started=datetime.fromisoformat("2026-11-23T10:00:06Z"))
    ep._check_credential(failed=True, started=TURN_START, ended=TURN_START)

    ep, _ = _cred_episode(monkeypatch, [_log_tar({"requests.jsonl": _rows(CALL_503, success)})])
    with pytest.raises(ProviderFailure, match="503"):
        ep._check_credential(failed=True, started=TURN_START)


@pytest.mark.parametrize(("status", "extra", "reason"), [
    (429, {}, "provider_failure"),
    (200, {"response_error": True}, "provider_failure"),
    (401, {}, "login_refused"),
    (402, {}, "subscription_limit"),
    (403, {}, "login_refused"),
])
def test_api_key_model_failures_have_their_own_rerun_reasons(monkeypatch, status, extra, reason):
    from cohbench.driver.episode import DriverFailure

    row = {**CALL_503, "route_path": "/v1/chat/completions", "status": status, **extra}
    ep, _ = _cred_episode(monkeypatch, [_log_tar({"requests.jsonl": _rows(row)})])
    ep.upstream = Upstream.scripted(provider=EXPLABS)
    with pytest.raises(DriverFailure) as got:
        ep._check_credential(failed=True, started=TURN_START)
    assert got.value.end_reason == reason


def test_anthropic_gateway_refusal_is_checked_at_handback_and_on_stop(monkeypatch):
    from cohbench.driver.episode import GatewayRefusal
    from cohbench.env.site import ANTHROPIC

    row = {**CUT, "route_path": "/v1/messages", "usage_format": "anthropic"}
    ep, _ = _cred_episode(monkeypatch, [_log_tar({"requests.jsonl": _rows(row)})])
    ep.upstream = Upstream.scripted(provider=ANTHROPIC)
    with pytest.raises(GatewayRefusal):
        ep._check_credential()
    assert ep.check_stopped_gateway("gw-copy")[1] == "gateway_refusal"

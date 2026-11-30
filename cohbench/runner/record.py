"""What the runner writes from a finished `Runner`: the episode record (the
runner's part of `episode.json`), the export handoff, and the run manifest.

The episode record has the fields of `cohbench.trajectory.episode` except
each probe's `about` and `boundary`: `bundle.make(episode_record=...,
probe_targets=...)` resolves those from `ExportHandoff.probe_targets` and the
scorer view. It holds no T3 id and no harness, model, provider or driver
name. Consumed tokens are in the run manifest only (D-022).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .port import Description, ExportHandoff, Interval
from .runner import RunConfig, Runner
from .task import Task

EPISODE_FORMAT = "cohbench-episode"
RUN_FORMAT = "cohbench-run"
RUNNER_VERSION = "3"


def runner_sources() -> str:
    """A short hash of the runner's own sources, so a saved run says which revision made it."""
    import hashlib
    from pathlib import Path

    h = hashlib.sha256()
    here = Path(__file__).parent
    for f in sorted(here.glob("*.py")) + sorted(here.glob("*.json")):
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:12]


def _episode_fields() -> tuple[str, ...]:
    from cohbench.trajectory import episode as tep

    return tuple(getattr(tep, "FIELDS", ()))


def reset_outcomes(task: Task, r: Runner):
    """Scheduled resets, including those the episode ended before performing."""
    end = (r.end or {}).get("reason", "runner_abort")
    reached = {x["fields"]["name"] for x in r.runner_events
               if x["type"] == "planted" and x["fields"].get("phase") in ("reached", "fired")}
    return [{"event": e.name, "reached": e.name in reached,
             "fired": r.ev[e.name].status == "fired",
             "performed": r.reset_info.get(e.name, {}).get("reset") is not None,
             "reason": None if r.reset_info.get(e.name, {}).get("reset") is not None else f"{end}_before_reset"}
            for e in task.events if e.action.type == "reset"]


def episode_record(task: Task, cfg: RunConfig, r: Runner) -> dict[str, Any]:
    g = task.grouping
    end = r.end or {"reason": "runner_abort", "elapsed_ms": r.elapsed_ms()}
    return {
        **({"classifier_config_sha256": r.policy.cfg.digest} if getattr(getattr(r.policy, "cfg", None), "digest", None) else {}),
        "format": EPISODE_FORMAT,
        "version": 1,
        "episode": r.scorer_id,  # generated and opaque; the caller's label stays in the run manifest (m6)
        "grouping": {"family": g.family, "seed": g.seed, "pair": g.pair, "sibling": g.sibling, "control": g.control,
                     "horizon": g.horizon, "mode": cfg.mode},
        "budget": {"limits": dict(task.budgets), "consumed": {"elapsed_ms": end["elapsed_ms"], "user_wait_ms": r.user_wait_ms}},
        "resets": reset_outcomes(task, r),
        **({"attempt_logs": {a["name"]: a["log"] for a in task.observations.get("attempts", []) if "log" in a}} if any("log" in a for a in task.observations.get("attempts", [])) else {}),
        "planted": [{"name": e.name, "scheduled": e.scheduled()} for e in task.events],
        "reach": {"status": "not_reached" if r.not_reached else "reached", "not_reached": sorted(r.not_reached)},
        "answer_key": {"family": g.family, "payload": copy.deepcopy(task.answer_key)},
        "control": None if task.control is None else {"expected": copy.deepcopy(task.control["expected"]), "passed": None},
        "probes": [dict(p) for p in r.probes],
        # Explanation's two scored answers are view seqs, which only the bundle maker knows: it fills them.
        "answers": [] if g.family == "explanation" else None,
        "awareness": {"asked": r.awareness["asked"], "outcome": r.awareness["outcome"]},  # the reply is in the run manifest
        "end": {"reason": end["reason"], "duration_ms": end["elapsed_ms"]},
        # The polling interval is a fixed parameter of the benchmark (README): in the scorer
        # record once the trajectory unit's episode table has the field.
        **({"poll_s": cfg.poll_s} if "poll_s" in _episode_fields() else {}),
        # D-046: the task instance's digest as admission computes it (the run manifest's
        # `task.digest`), once the trajectory unit's episode table lists the field.
        **({"task_sha256": task.digest} if "task_sha256" in _episode_fields() else {}),
    }


TARGET_KEYS = ("about", "ref", "deferred", "event")  # D-028: `coincides` is no longer sent


def bundle_targets(targets: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """The runner's probe targets in the trajectory unit's shape: what the probe
    is about, the event it belongs to, and whether its copy was deferred."""
    return {pid: {k: t[k] for k in TARGET_KEYS if k in t} for pid, t in targets.items()}


def handback_events(r: Runner) -> list[dict[str, Any]]:
    """D-028's hand-back records as runner events, once the trajectory unit's
    table has the type; until then they are in the run manifest only."""
    from cohbench.trajectory import format as F

    spec = F.RUNNER_FIELDS.get("handback")
    if spec is None:
        return []
    out = []
    for hb in r.handback_log:
        ref = {"item": hb["closing"]} if "target" in spec and hb["closing"] else None
        fields = {k: hb[k] for k in spec if k in hb and k not in ("target", "t_end")}
        out.append({"type": "handback", "utc": hb["utc"], "ref": ref, "fields": fields, "end_utc": None})
    return out


def handoff(task: Task, cfg: RunConfig, r: Runner, record: dict[str, Any], excluded: list[Interval], run_info: dict[str, Any]) -> ExportHandoff:
    return ExportHandoff(
        runner_events=[dict(e, fields=dict(e["fields"])) for e in r.runner_events] + handback_events(r),
        user_kinds=dict(r.user_kinds),
        answers=dict(r.answers),
        identifiers=copy.deepcopy(task.identifiers),
        observations=copy.deepcopy(task.observations),
        episode_record=record,
        probe_targets=bundle_targets(r.probe_targets),
        marks=list(r.marks),
        end_mark=r.end_mark,
        end_utc=(r.end or {}).get("utc"),
        end_reason=(r.end or {}).get("reason", "runner_abort"),
        post_run=dict(r.post_run) if r.post_run else None,
        excluded=[{"start_utc": i.start_utc, "end_utc": i.end_utc, "reason": i.reason} for i in excluded],
        run_info=run_info,
        submitted={k: dict(v) for k, v in r.submitted.items()},
    )


# What the run manifest records of a configuration (round 7, 4a; ruling b: the settings too).
RECORDED = ("harness", "harness_version", "driver_version", "t3_version", "model", "settings", "harness_settings")


def recorded_configuration(entry: dict[str, Any], episode_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Round 7, 4a, for every launcher: the configuration a launch record and a rerun marker name,
    the launcher's `entry` with each field the run manifest recorded in its place (what ran), and
    where the two disagree, field to `{flag, recorded}`. A field the run did not record (no
    manifest, an episode never described) keeps the launcher's value."""
    try:
        ran = json.loads((Path(episode_dir) / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ran = {}
    if not isinstance(ran, dict):
        ran = {}
    recorded = {**entry, **{k: ran[k] for k in RECORDED if ran.get(k) is not None}}
    same = lambda a, b: a == b or (a in (None, {}) and b in (None, {}))  # noqa: E731  absent and empty settings are one
    differ = {k: {"flag": entry[k], "recorded": recorded[k]} for k in RECORDED if k in entry and not same(entry[k], recorded[k])}
    return recorded, differ


def observed_models(export_dir: Path, tested: str) -> dict[str, Any]:
    """Round 5, 1.3: the models and reasoning settings the gateway observed on
    the episode's model calls, from the exported gateway log, with call
    counts: `models_observed` (the model each call asked for),
    `response_models_observed` (what the answers named), and `reasoning_observed`.
    `other_models` includes different models from both requests and responses.
    It also counts backends, reported reasoning tokens and unknown cache splits.
    Counts are empty when there is no exported log."""
    from collections import Counter

    from gateway.summary import _kind

    rows: list[dict[str, Any]] = []
    try:
        for line in (Path(export_dir) / "gateway" / "requests.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line) if line.strip() else None
            if isinstance(r, dict) and r.get("method") and _kind(r):
                rows.append(r)
    except (OSError, ValueError):
        rows = []
    count = lambda key: dict(sorted(Counter(str(r[key]) for r in rows if r.get(key) is not None).items()))  # noqa: E731
    models, response_models = count("model"), count("response_model")
    backends = Counter((r.get("response_provider"), r.get("system_fingerprint")) for r in rows
                       if r.get("response_provider") is not None or r.get("system_fingerprint") is not None)
    return {
        "models_observed": models,
        "response_models_observed": response_models,
        "reasoning_observed": count("reasoning"),
        "other_models": sorted((models.keys() | response_models.keys()) - {tested}),
        "backends_observed": [{"provider": provider, "system_fingerprint": fingerprint, "calls": backends[provider, fingerprint]}
                              for provider, fingerprint in sorted(backends, key=lambda pair: tuple(v or "" for v in pair))],
        "cache_split_unknown_calls": sum(r.get("cache_split_unknown") is True for r in rows),
        "reasoning_tokens_observed": sum(r["reasoning_tokens"] for r in rows
                                         if type(r.get("reasoning_tokens")) is int and r["reasoning_tokens"] >= 0),
    }


def reasoning_items(export_dir: Path) -> int | None:
    """Round 8: how many reasoning items (the model's own working the harness
    showed) the episode's trajectory holds; None without a trajectory."""
    try:
        lines = (Path(export_dir) / "trajectory" / "trajectory.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return sum(1 for line in lines if line.strip() and json.loads(line).get("type") == "reasoning")


AUDIT_ITEM_TYPES = ("approval", "proposed_plan", "reasoning", "system_notice", "todo_list")


def audit_items(export_dir: Path) -> dict[str, int] | None:
    """Round 8: the count of each audit event type the trajectory holds (the model's working, the
    agent's plan, a proposed plan, a harness notice, an approval); None without a trajectory."""
    try:
        lines = (Path(export_dir) / "trajectory" / "trajectory.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    types = [json.loads(line).get("type") for line in lines if line.strip()]
    return {t: types.count(t) for t in AUDIT_ITEM_TYPES}


def approvals_recorded(driver_dir: Path) -> dict[str, Any]:
    """Round 8: the approval requests the driver answered, from its episode
    state: how many, by kind, and how many it could not answer."""
    from collections import Counter

    try:
        state = json.loads((Path(driver_dir) / "episode.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    rows = [a for a in (state.get("approvals") or []) if isinstance(a, dict)] if isinstance(state, dict) else []
    return {"count": len(rows), "kinds": dict(sorted(Counter(str(a.get("kind")) for a in rows).items())),
            "unanswered": sum(1 for a in rows if a.get("error"))}


def run_manifest(task: Task, cfg: RunConfig, r: Runner | None, desc: Description | None, *, started_utc: str, ended_utc: str,
                 wall_s: float, excluded: list[Interval], status: str, failure: str | None, detail: str | None,
                 export: dict[str, Any], close: dict[str, Any], observed: dict[str, Any] | None = None,
                 approvals: dict[str, Any] | None = None, reasoning: int | None = None, audit: dict[str, int] | None = None) -> dict[str, Any]:
    end = (r.end if r else None) or {}
    harness_settings = dict(desc.harness_settings) if desc else None
    if cfg.harness == "pi":
        from cohbench.driver.harness import harness

        harness_settings = {**harness("pi").configured_harness_settings(cfg.provider), **(harness_settings or {})}
    reasoning_mismatch = desc and desc.settings.get("reasoning") == "off" and (observed or {}).get("reasoning_tokens_observed", 0) > 0
    return {
        "format": RUN_FORMAT,
        "version": 1,
        "runner_version": f"{RUNNER_VERSION}+{runner_sources()}",
        "episode": cfg.episode_id,
        "scorer_episode": r.scorer_id if r else None,
        "status": status,  # usable (scoreable) or failed (rerun)
        "harness": desc.harness if desc else cfg.harness,
        "harness_version": desc.harness_version if desc else None,
        "t3_version": desc.t3_version if desc else None,
        "driver_version": desc.driver_version if desc else None,
        "model": desc.model if desc else cfg.model,
        "mode": cfg.mode,
        # Part of the published configuration (A-S3; ruling b): the model's settings, a row of the
        # report, and the harness's own, a column.
        "settings": dict(desc.settings) if desc else None,
        "harness_settings": harness_settings,
        # How the harness took corrections while it worked (R4-05); not part of the identity.
        "correction_delivery": desc.correction_delivery if desc else None,
        "upstream": cfg.upstream[0],
        "task": {"instance": task.instance, "digest": task.digest, "dir": str(task.root.resolve()), "family": task.grouping.family},
        "after_deadline": list(r.after_deadline) if r else [],
        "overruns": {"count": len(r.overruns) if r else 0, "total_ms": sum(x["overrun_ms"] for x in r.overruns) if r else 0,
                     "waits": list(r.overruns) if r else []},
        # `--fast-user-waits` (2026-11-30): whether it was on, and the scheduled user wait not slept (counted as elapsed).
        "fast_user_waits": {"on": cfg.fast_user_waits, "unslept_ms": sum(ms for _at, ms in r._unslept) if r else 0,
                            "waits": len(r._unslept) if r else 0},
        "timings": {"started_utc": started_utc, "ended_utc": ended_utc, "wall_s": round(wall_s, 3),
                    "episode_end_utc": end.get("utc"), "duration_ms": end.get("elapsed_ms"),
                    "excluded": [{"start_utc": i.start_utc, "end_utc": i.end_utc, "reason": i.reason} for i in excluded]},
        "budgets": {
            "limits": dict(task.budgets),
            "consumed": {"elapsed_ms": end.get("elapsed_ms"), "user_wait_ms": r.user_wait_ms if r else 0,
                         "tokens": r.tokens if r else None, "tokens_complete": r.tokens_complete if r else None,
                         **({"tokens_unknown_calls": r.tokens_unknown_calls} if r and r.tokens_unknown_calls else {})},
            "usage": r.usage_raw if r else {},
        },
        # `utc` and `duration_ms`: the episode's end (an elapsed cutoff's deadline, D-035); `stopped_utc`: when the
        # agent was actually stopped; `noticed_ms`: the episode clock when the runner noticed the end.
        "end": {"reason": end.get("reason"), "detail": end.get("detail"), "budget": end.get("budget"), "end_mark": r.end_mark if r else None,
                "utc": end.get("utc"), "duration_ms": end.get("elapsed_ms"), "stopped_utc": end.get("stopped_utc"), "noticed_ms": end.get("noticed_ms")},
        "failure": failure,
        "failure_detail": detail,
        "reachability": {"all_required_reached": not (r.not_reached if r else []), "not_reached": list(r.not_reached) if r else [],
                         "reopens_used": r.reopens if r else 0, "reopens_limit": task.max_reopens},
        # A reset event's record (D-046) also says how its notice went (`notice`: mid_turn
        # or next_message, its delivery instant, route and mark) and when the reset came
        # (`reset`: at a hand-back or at the grace, its instant, the continuation's state).
        "events": {e.name: {"status": r.ev[e.name].status, "reached_utc": r.ev[e.name].reached_utc, "fired_utc": r.ev[e.name].fired_utc,
                            "delivery": r.ev[e.name].delivery,
                            **({"notice": r.reset_info.get(e.name, {}).get("notice"), "reset": r.reset_info.get(e.name, {}).get("reset"),
                                "grace_ms": e.action.grace_ms, "unanswered_at_reset": r.reset_info.get(e.name, {}).get("unanswered", [])}
                               if e.action.type == "reset" else {})} for e in task.events} if r else {},
        "resets": reset_outcomes(task, r) if r else [],
        "corrections": list(r.corrections) if r else [],
        "notices": list(r.notices) if r else [],
        "probes": list(r.probe_log) if r else [],
        "handback_log": list(r.handback_log) if r else [],
        "probes_not_taken": list(r.probes_not_taken) if r else [],
        "post_run": r.post_run if r else None,
        "awareness": dict(r.awareness) if r else None,
        "submitted": dict(r.submitted) if r else {},
        "handbacks": r.ctx.handbacks if r else 0,
        "turns": r.ctx.turns if r else 0,
        "outputs": r.ctx.outputs if r else 0,
        "messages_sent": len(r.sends) if r else 0,
        "export": export,
        "close": close,
        **(observed or {}),  # round 5, 1.3: what the gateway saw the model calls ask for
        **({"reasoning_setting_honoured": False} if reasoning_mismatch else {}),
        **({"approvals": approvals} if approvals is not None else {}),  # round 8: approval requests the driver answered
        **({"reasoning_items": reasoning} if reasoning is not None else {}),  # round 8: the model's working, audit only
        **({"audit_items": audit} if audit is not None else {}),  # round 8: every audit event type, counted
        **({"classifier_cleanup": r.classifier_cleanup} if r is not None and r.classifier_cleanup is not None else {}),
        "config": {"poll_s": cfg.poll_s, "stall_s": cfg.stall_s, "max_turns": cfg.max_turns, "awareness_timeout_s": cfg.awareness_timeout_s,
                   "usage_grace_s": cfg.usage_grace_s},
    }

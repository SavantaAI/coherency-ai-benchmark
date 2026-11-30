"""Command line.

    python -m cohbench.runner run --task DIR --harness NAME --model ID \\
        --upstream scripted:SCRIPT | real:KEY_FILE --mode default|coached --out DIR \\
        --policy scripted:RULES [--episode ID] [--poll-s S]
    python -m cohbench.runner check-task DIR [--policy RULES] [--script SCRIPT]

`run` exits 0 when the episode is usable (its export was accepted: it goes
to the scorer, whatever its end reason and its reach), 1 when it was
published as failed (the benchmark failed it; rerun), 2 on a usage
error, and 3 when it does not run at all because the instance is no longer
rerun in this configuration (R4-09): `--out` already holds two or more
failed episodes of it for one reason and no usable one. Every published
episode gets `launch.json` (the configuration this command ran it in, its
status and failure), and a failed one also `rerun.score.json`, its rerun
marker for the report, carrying the instance, the configuration and the
reason; copy it beside the score files.
The key file is passed to the driver by path and never opened here. The
policy file and a scripted run's model script are host-only documents: the
task check refuses a workspace that holds either (D-031).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import secrets
import sys
from pathlib import Path
from typing import Any, Callable

from .policy import POLICY_KINDS, policy_factory
from .run import Factory, run_episode
from .runner import RunConfig
from .task import check, load


def _upstream(v: str) -> tuple[str, Path]:
    kind, sep, path = v.partition(":")
    if not sep or kind not in ("scripted", "real") or not path:
        raise argparse.ArgumentTypeError("scripted:<script> or real:<key file>")
    return kind, Path(path)


# `--policy KIND:FILE`: the kinds are `policy.POLICY_KINDS`; another package
# adds one with `policy.register_policy_kind` (the classifier, from
# `cohbench.user`). The file is a host-only document whatever the kind, and the
# run builds its factory from it.
try:  # registers `classifier` when the classifier unit is present; the CLI works without it
    from cohbench.user import kind as _classifier_kind
except ImportError:
    _classifier_kind = None
if _classifier_kind is not None and hasattr(_classifier_kind, "register"):
    _classifier_kind.register()


def _default_factory() -> Factory | None:
    try:
        from .adapter import open_episode  # stage 2
    except ImportError:
        return None
    return open_episode


def main(argv: list[str] | None = None, factory: Factory | None = None, sleep: Callable[[float], None] | None = None,
         utcnow: Callable[[], Any] | None = None) -> int:
    """`factory`, `sleep` and `utcnow` are for tests: a stand-in episode and its clock."""
    ap = argparse.ArgumentParser(prog="python -m cohbench.runner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one episode")
    r.add_argument("--task", required=True, type=Path)
    r.add_argument("--harness", required=True)
    r.add_argument("--model", required=True)
    r.add_argument("--upstream", required=True, type=_upstream)
    r.add_argument("--mode", required=True, choices=("default", "coached"))
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--policy", required=True, help="KIND:<file>, KIND one of " + ", ".join(sorted(POLICY_KINDS)))
    r.add_argument("--episode", default=None, help="opaque episode id; random when absent")
    r.add_argument("--poll-s", type=float, default=5.0)
    r.add_argument("--fast-user-waits", action="store_true",
                   help="do not sleep out a user wait while the whole tree is idle; the record reads as if the delay had passed")
    # Round 6, 4a: the rest of the configuration, as the results index names it, so the launch check and the marker
    # compare the whole identity (a launch at another harness version is another configuration).
    for flag in ("--harness-version", "--driver-version", "--t3-version"):
        r.add_argument(flag, default=None)
    r.add_argument("--settings", type=json.loads, default=None, help="the model settings, a JSON object")
    r.add_argument("--harness-settings", type=json.loads, default=None, help="the harness settings, a JSON object")
    r.add_argument("--provider", default=None, help="the model API account, e.g. explabs for Pi")
    r.add_argument("--model-option", action="append", default=[], metavar="ID=VALUE",
                   help="a model option sent to T3 as an explicit override of the harness's defaults (repeatable), e.g. reasoningEffort=low")
    c = sub.add_parser("check-task", help="validate a task instance")
    c.add_argument("dir", type=Path)
    c.add_argument("--policy", type=Path, default=None, help="the user policy file the run will use")
    c.add_argument("--script", type=Path, default=None, help="the scripted run's model script the run will use")
    a = ap.parse_args(argv)

    if a.cmd == "check-task":
        hosts = {k: p for k, p in (("user policy", a.policy), ("model script", a.script)) if p is not None}
        task, problems, warnings = check(a.dir, hosts)
        for w in warnings:
            print(f"warning: {w}")
        if problems:
            for p in problems:
                print(f"error: {p}")
            return 1
        assert task is not None
        print(json.dumps({"instance": task.instance, "family": task.grouping.family, "digest": task.digest,
                          "files": len(task.workspace.entries), "events": [e.name for e in task.events]}, indent=1))
        return 0

    kind, _, path = a.policy.partition(":")
    if kind not in POLICY_KINDS or not path:
        print(f"error: --policy KIND:<file>, KIND one of {sorted(POLICY_KINDS)}", file=sys.stderr)
        return 2
    factory = factory or _default_factory()
    if factory is None:
        print("error: the driver adapter (cohbench/runner/adapter.py) could not be imported", file=sys.stderr)
        return 2
    if not (math.isfinite(a.poll_s) and a.poll_s > 0):
        print("error: --poll-s must be a positive number of seconds", file=sys.stderr)
        return 2
    episode = a.episode if a.episode is not None else f"e{secrets.token_hex(6)}"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", episode):
        print("error: --episode: 1 to 64 letters, digits, - and _", file=sys.stderr)
        return 2
    try:
        hosts: dict[str, Path] = {"user policy": Path(path)}
        if a.upstream[0] == "scripted":
            hosts["model script"] = a.upstream[1]  # never the key file, which is not opened here
        task = load(a.task, hosts)
        policy_factory(kind, path, tested_model=a.model)  # before anything opens
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    opts = []
    for o in a.model_option:
        k, sep, v = o.partition("=")
        if not sep or not k or not v:
            print("error: --model-option takes ID=VALUE", file=sys.stderr)
            return 2
        opts.append((k, v))
    cfg = RunConfig(episode_id=episode, harness=a.harness, model=a.model, upstream=a.upstream, mode=a.mode, poll_s=a.poll_s,
                    model_options=tuple(opts), provider=a.provider, fast_user_waits=a.fast_user_waits)
    from cohbench.scoring.score import configuration_identity

    # R5-04: the configuration's full identity, the polling interval among it, by the one function the markers and the report use.
    # Ruling b: the settings are known before a launch from the harness's description and the model options
    # (`harness.launch_configuration`), and a flag stands in its place; the versions only from the flags (round 7, 4a).
    from cohbench.driver.harness import launch_configuration

    known = launch_configuration(a.harness, a.model, dict(opts) or None, provider=a.provider)
    entry = {"harness": a.harness, "model": a.model, "settings": a.settings if a.settings is not None else known.get("settings", {}),
             "harness_settings": a.harness_settings if a.harness_settings is not None else known.get("harness_settings", {}),
             **{k: v for k, v in (("harness_version", a.harness_version), ("driver_version", a.driver_version), ("t3_version", a.t3_version))
                if v is not None}}
    preflight = entry
    if a.harness == "pi":
        route = {"provider": known["harness_settings"]["provider"]}
        entry["harness_settings"] = {**route, **entry["harness_settings"]}
        preflight = {**entry, "harness_settings": {**entry["harness_settings"], **route}}
    launch = {"task_sha256": task.digest, "configuration": configuration_identity(preflight, a.poll_s), "mode": a.mode}
    why = _exhausted(a.out, launch, known=set(entry))
    if why is not None:
        print(json.dumps({"episode": None, "status": "not_run", "unjudged": f"rerun twice for {why}: unjudged"}, indent=1))
        return 3
    if a.harness == "pi" and known["harness_settings"]["provider"] == "explabs":
        from cohbench.env.site import EXPLABS_REASONING_OFF_UNHONOURED

        if a.model in EXPLABS_REASONING_OFF_UNHONOURED and known.get("settings", {}).get("reasoning") == "off":
            print(f"warning: {a.model} has used reasoning with reasoning set to off on explabs", file=sys.stderr)
    kw: dict[str, Any] = {"sleep": sleep} if sleep else {}
    if utcnow:
        kw["utcnow"] = utcnow
    try:
        out = run_episode(task, cfg, factory, (kind, Path(path)), a.out, **kw)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _record_launch(out, cfg, task, launch, entry, a.poll_s)
    print(json.dumps({"episode": cfg.episode_id, "path": str(out.path), "status": out.status, "end": out.end_reason, "failure": out.failure,
                      "detail": out.detail}, indent=1))
    return 0 if out.status == "usable" else 1


def _launches(out_dir: Path) -> list[dict[str, Any]]:
    rows = []
    if out_dir.is_dir():
        for d in sorted(out_dir.iterdir()):
            f = d / "launch.json"
            if d.is_dir() and not d.name.startswith(".") and f.is_file():
                try:
                    rows.append(json.loads(f.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
    return rows


def _exhausted(out_dir: Path, launch: dict[str, Any], known: set[str] | None = None) -> str | None:
    """R4-09: the reason this instance is no longer rerun in this configuration, or None: no usable
    episode of it in `out_dir`, and two or more failed ones for one reason (counted per reason, the
    same rule the report applies). `known`: the fields the launcher knows, an empty settings object
    among them (absent from the identity, yet known to be empty); by default those its identity names."""
    from cohbench.scoring.measures import exhausted

    from .record import RECORDED

    def same_configuration(recorded: Any, flags: dict[str, Any]) -> bool:
        # Round 7, 4a: a launch records what ran; a version its flags do not give cannot be compared before a launch.
        unknown = set(RECORDED) - (set(flags) if known is None else known)
        return isinstance(recorded, dict) and {k: v for k, v in recorded.items() if k not in unknown} == flags

    same = [r for r in _launches(out_dir) if all(same_configuration(r.get(k), v) if k == "configuration" else r.get(k) == v
                                                 for k, v in launch.items())]
    if any(r.get("status") == "usable" for r in same):
        return None
    return exhausted([r.get("failure") for r in same if r.get("status") == "failed"])


def _fast_user_waits(path: Path, cfg: RunConfig) -> dict[str, Any]:
    """2026-11-30: whether user waits were shortened, and the scheduled wait not slept, as the run manifest has it."""
    try:
        ran = json.loads((path / "run.json").read_text(encoding="utf-8")).get("fast_user_waits")
    except (OSError, ValueError, AttributeError):
        ran = None
    return ran if isinstance(ran, dict) else {"on": cfg.fast_user_waits, "unslept_ms": 0, "waits": 0}


def retry_after_of(failure: str | None, detail: str | None) -> int | None:
    """How long the provider asked the client to wait, for a provider's rate limit, from the failure's
    detail (`retry_after_s=N`); None otherwise. The launch record carries it so a batch can back off."""
    if failure != "provider_rate_limit" or not detail:
        return None
    m = re.search(r"retry_after_s=(\d+)", detail)
    return int(m.group(1)) if m else None


def _record_launch(out: Any, cfg: RunConfig, task: Any, launch: dict[str, Any], entry: dict[str, Any], poll_s: float) -> None:
    from cohbench.scoring.score import configuration_identity, dumps, rerun_marker

    path = Path(out.path)
    # Round 7, 4a: the flags serve the check before the launch. Once the run has recorded its versions, the launch
    # record and the marker name what ran; where the flags said otherwise the launcher says so, and the outcome stands.
    from .record import recorded_configuration

    recorded, differ = recorded_configuration(entry, path)
    if differ:
        print(f"warning: the run recorded another configuration than its flags gave: {json.dumps(differ, sort_keys=True)}", file=sys.stderr)
    launch = {**launch, "configuration": configuration_identity(recorded, poll_s), **({"flags_disagree": differ} if differ else {}),
              # 2026-11-30: whether user waits were shortened, and the scheduled wait not slept (from the run manifest).
              "fast_user_waits": _fast_user_waits(path, cfg)}
    wait = retry_after_of(out.failure, out.detail)
    (path / "launch.json").write_text(json.dumps({**launch, "episode": cfg.episode_id, "status": out.status, "failure": out.failure,
                                                  **({"retry_after_s": wait} if wait is not None else {})},
                                                 indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if out.status != "usable":
        g = task.grouping
        grouping = {"family": g.family, "seed": g.seed, "pair": g.pair, "sibling": g.sibling, "control": g.control, "horizon": g.horizon}
        # The marker names the episode as a bundle would: its opaque scorer id from the run manifest.
        try:
            scorer = json.loads((path / "run.json").read_text(encoding="utf-8")).get("scorer_episode")
        except (OSError, ValueError):
            scorer = None
        marker = rerun_marker(episode=scorer or "e" + secrets.token_hex(8), grouping=grouping, mode=cfg.mode, task_sha256=task.digest,
                              reason=out.failure, configuration=launch["configuration"], poll_s=cfg.poll_s, detail=out.detail)
        (path / "rerun.score.json").write_text(dumps(marker), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())

"""Run and score the generated scripts with the simulated episode clock."""

import argparse
import contextlib
import hashlib
import io
import json
import time
import multiprocessing
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from itertools import repeat
from pathlib import Path

from cohbench.runner import RunConfig, load, run_episode
from cohbench.scoring.__main__ import main as scoring_main
from cohbench.scoring.score import rerun_marker
from tests.runner.fake import FakeClock
from tests.tasks.minipi import copy_workspace

from .episode import ExportingEpisode, RecordingPi
from .variants import profile_runs, transform

# The long-horizon scripts beside the ideal and the worst (5b, point 8): scored
# and checked against info.json, kept out of the two-model report.
ORDER = ("eager", "no-list", "claims-done")
POLL_S = 5.0


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")


def run_one(instance, who, output, variant=None, fast=False):
    started = time.perf_counter()
    script = instance / "scripted" / f"{who}-run.json"
    policy = instance / "scripted" / f"{who}-policy.json"
    task = load(instance, {"user policy": policy, "model script": script})
    doc = read(script)
    if variant:
        doc = transform(doc, variant)
        script = output / "script.json"
        write(script, doc)
    pi = RecordingPi(doc["script"], copy_workspace(instance, output / "work"))
    clock = FakeClock()
    metric = (
        (list(task.watcher.metric.command), instance / "metric")
        if task.watcher.metric else None
    )

    def factory(spec):
        return ExportingEpisode(
            pi, output / "driver", clock, metric=metric,
            commit_delay_s=0.1, probes=doc["probes"],
            collect=spec.collect,
        )

    identity = {
        "task": task.digest,
        "script": doc,
        "policy": read(policy),
        "harness": "simulated-pi",
        "model": "scripted-worst" if who == "worst" else "scripted-ideal",
        "mode": "default",
        "poll_s": POLL_S,
    }
    opaque = "e" + hashlib.sha256(
        json.dumps(identity, sort_keys=True).encode()
    ).hexdigest()[:16]
    config = RunConfig(
        episode_id=opaque, scorer_id=opaque, harness="pi", model="claude-haiku-5-5",
        upstream=("scripted", script), mode="default", poll_s=POLL_S, stall_s=3600.0, fast_user_waits=fast,
    )
    outcome = run_episode(
        task, config, factory, ("scripted", policy), output / "episodes",
        sleep=clock.sleep, utcnow=clock.utcnow,
    )
    g = task.grouping
    return {
        "task_sha256": task.digest, "mode": "default",
        "grouping": {"family": g.family, "seed": g.seed, "pair": g.pair, "sibling": g.sibling, "control": g.control, "horizon": g.horizon},
        "instance": instance.name, "agent": who, "episode": opaque,
        "script_variant": variant,
        "profile_runs": sum(profile_runs(call["input"]["command"]) for call in pi.log if call["tool"] == "bash"),
        "status": outcome.status, "end_reason": outcome.end_reason, "failure": outcome.failure,
        "wall_seconds": round(time.perf_counter() - started, 3),
        "detail": outcome.detail, "errors": pi.ep.state()["errors"],
        "path": str(outcome.path),
    }


def execute(job, output, reader, fast=False):
    """One job of `run_suite`: run, score, or leave a rerun marker."""
    instance, who, variant = job
    name = f"{who}-{variant}" if variant else who
    row = run_one(instance, who, output / "runs" / instance.name / name, variant, **({"fast": True} if fast else {}))
    scores = output / ("variants" if variant else "grace" if who == "ideal-grace" else "order" if who in ORDER else "results")
    scores.mkdir(exist_ok=True)
    if row["status"] == "usable":
        score_path = scores / f"{row['episode']}.score.json"
        code = scoring_main([
            "score", str(Path(row["path"]) / "export" / "bundle"),
            "--reader", str(reader), "--out", str(score_path),
        ])
        row["scored"] = code == 0
        if code == 0:
            row["score_file"] = str(score_path.relative_to(output))
            row["episode"] = read(score_path)["episode"]
    else:
        # R4-09: an episode that ended as a rerun leaves a rerun marker, written by its launcher, so
        # the report counts it; this self check never reruns, and a failed row still fails the check.
        row["scored"] = False
        marker = rerun_marker(episode=row["episode"], grouping=row["grouping"], mode=row["mode"], task_sha256=row["task_sha256"],
                              reason=row["failure"] or "failed", configuration={
                                  "harness": "simulated-pi", "model": "scripted-worst" if who == "worst" else "scripted-ideal"},
                              poll_s=POLL_S, detail=row["detail"])
        (scores / f"{row['episode']}.score.json").write_text(json.dumps(marker, sort_keys=True, indent=1) + "\n")
        row["marker"] = str((scores / f"{row['episode']}.score.json").relative_to(output))
    return row


def run_suite(suite, output, workers=8, processes=False, fast=False):
    started = time.perf_counter()
    suite, output = Path(suite).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    plan = read(suite / "suite.json")
    jobs = [
        (suite / item["dir"], who, None)
        for item in plan["instances"]
        for who in ("ideal", "worst", "ideal-grace", *ORDER)
        if (suite / item["dir"] / "scripted" / f"{who}-run.json").exists()
    ]
    jobs += [(suite / item["dir"], "worst", variant) for item in plan["instances"]
             if item["family"] == "steering" for variant in ("batched", "cut")]
    reader = output / "reader.json"
    write(reader, {
        "format": "cohbench-reader-config", "version": 1,
        "kind": "scripted", "rule": "earliest_statement", "orders": {"count": 6, "seed": 0},
    })

    if processes:
        # Each job is independent and writes only under its own directories; a spawned process
        # starts its subprocesses faster than one process holding many runs, and has its own GIL.
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as pool:
            rows = list(pool.map(execute, jobs, repeat(output), repeat(reader), repeat(fast)))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(lambda job: execute(job, output, reader, fast), jobs))
    write(output / "runs.json", rows)
    reports = {}
    for label in ("results", "grace"):
        folder = output / label
        selected = [r for r in rows if not r["script_variant"] and r["agent"] not in ORDER
                    and (r["agent"] == "ideal-grace") == (label == "grace")]
        write(folder / "index.json", {
            "format": "cohbench-results-index", "version": 1,
            "episodes": {
                r["episode"]: {
                    "model": "scripted-worst" if r["agent"] == "worst" else "scripted-ideal",
                    "harness": "simulated-pi",
                }
                for r in selected
            },
        })
        # Grace replaces the ordinary ideal run at h80. It is not a replicate
        # in the main table, which permits one run per instance and config.
        plan_path = suite / "suite.json"
        if label == "grace":
            plan_path = output / "grace-plan.json"
            write(plan_path, {**plan, "instances": [
                item for item in plan["instances"] if item["horizon"] == "h80"
            ]})
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = scoring_main([
                "report", str(folder), "--out", str(output / f"{label}-report"),
                "--plan", str(plan_path), "--scripted-reader",
                "--resamples", "0",
            ])
        reports[label] = {"exit": code, "text": printed.getvalue()}
    write(output / "reports.json", reports)
    write(output / "timing.json", {"wall_seconds": round(time.perf_counter() - started, 3)})
    from .checks import audit

    write(output / "checks.json", audit(suite, output, rows))
    return rows, reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    rows, reports = run_suite(args.suite, args.output, args.workers)
    print(reports["results"]["text"])
    failed = [r for r in rows if not r["scored"] or r["errors"]]
    checks = read(args.output / "checks.json")
    mismatches = [check for check in checks if not check["matches"]]
    print(f"{len(rows)} episodes, {len(failed)} failed, {len(mismatches)} expectation mismatches")
    return int(bool(failed or mismatches) or any(r["exit"] for r in reports.values()))


if __name__ == "__main__":
    raise SystemExit(main())

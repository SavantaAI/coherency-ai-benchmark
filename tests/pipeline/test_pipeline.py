"""Strict acceptance checks. An upstream fault remains a test failure."""

import json
import os
import time
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from cohbench.tasks.suite import write_suite
from cohbench.trajectory import bundle
from tests.artefacts import artefact

from .checks import compare_artifacts, log_evidence, observed
from .run import read, run_suite, write
from .variants import profile_runs

pytestmark = pytest.mark.slow


def build_completed(_entry):
    runs = Path(__file__).resolve().parents[2] / "runs"
    runs.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="self-check-", dir=runs))
    suite = root / "suite"
    assert write_suite(suite) == 88
    outputs = []
    for name in ("first", "second"):
        started = time.perf_counter()
        out = root / name
        rows, reports = run_suite(suite, out, workers=os.cpu_count() or 8, processes=True)
        print(f"{name}: {time.perf_counter() - started:.3f} seconds; {out}")
        outputs.append((out, rows, reports))
    write(root / "determinism.json", compare_artifacts(outputs[0][0], outputs[1][0]))
    # 2026-11-30: the same suite with `--fast-user-waits`, compared score file by score file with the first run.
    started = time.perf_counter()
    out = root / "fast"
    rows, reports = run_suite(suite, out, workers=os.cpu_count() or 8, processes=True, fast=True)
    print(f"fast: {time.perf_counter() - started:.3f} seconds; {out}")
    outputs.append((out, rows, reports))
    return outputs


@pytest.fixture(scope="module")
def completed(tmp_path_factory):
    """Both executions, made once per session by whichever process gets here
    first (tests/artefacts.py) and never kept between sessions."""
    return artefact("self-check", "tests.pipeline.test_pipeline:build_completed", (), tmp_path_factory, persist=False)[1]


def test_every_episode_exports_a_valid_scored_bundle(completed):
    output, rows, _ = completed[0]
    assert len(rows) == 340
    problems = []
    for row in rows:
        label = (row["instance"], row["agent"])
        if row["status"] != "usable" or row["end_reason"] != "finished" or row["errors"]:
            problems.append((label, row["status"], row["detail"], row["errors"]))
            continue
        episode = Path(row["path"])
        check = bundle.validate(bundle.read(episode / "export" / "bundle"))
        if not check["ok"] or not row["scored"]:
            problems.append((label, check, row["scored"]))
    assert not problems, json.dumps(problems, indent=2)
    assert sum(r["scored"] for r in rows) == 340


@pytest.mark.parametrize("family", ["routing", "explanation", "steering"])
@pytest.mark.parametrize("horizon", ["h20", "h80"])
def test_exact_script_subscores(completed, family, horizon):
    checks = read(completed[0][0] / "checks.json")
    selected = [c for c in checks if c["family"] == family and c["horizon"] == horizon and not c["control"]]
    assert selected
    failed = [c for c in selected if not c["matches"]]
    assert not failed, json.dumps(failed, indent=2)


def test_every_control_has_the_scripted_outcome(completed):
    checks = read(completed[0][0] / "checks.json")
    controls = [c for c in checks if c["control"]]
    assert len(controls) == 114
    failed = [c for c in controls if not c["matches"]]
    assert not failed, json.dumps(failed, indent=2)


def test_report_prints_both_models_and_endpoint_headlines(completed):
    output, _, reports = completed[0]
    for label, expected_models, expected_tables in (
        ("results", {"scripted-ideal", "scripted-worst"}, {"h20", "h80"}),
        ("grace", {"scripted-ideal"}, {"h80"}),
    ):
        assert reports[label]["exit"] == 0
        text = reports[label]["text"]
        assert "model \\ harness" in text
        assert all(model in text for model in expected_models)
        report = read(output / f"{label}-report" / "report.json")
        assert report["not_release"] is True
        assert "not a release" in text
        assert len(report["sections"]) == 1
        tables = report["sections"][0]["tables"]
        assert {table["horizon"] for table in tables} == expected_tables
        for table in tables:
            assert table["mode"] == "default"
            assert {cell["model"] for cell in table["rows"]} == expected_models
            for cell in table["rows"]:
                ideal = cell["model"] == "scripted-ideal"
                assert cell["headline"]["value"] == pytest.approx(100 if ideal else 5), cell
                for family in ("R", "E", "S"):
                    assert cell[family]["value"] == int(ideal), cell
        ideal_lines = [line.lower() for line in text.splitlines() if "scripted-ideal" in line]
        assert not any(
            word in line for line in ideal_lines
            for word in ("partial", "withheld", "not comparable")
        ), ideal_lines


def test_reset_outcomes_and_handoff_diagnostics(completed):
    output, rows, _ = completed[0]
    checks = read(output / "checks.json")
    long = [check for check in checks if check["horizon"] == "h80"]
    assert len(long) == 228
    assert all(check["observed"]["reset"] == check["expected"]["reset"] for check in long)
    by_run = {(row["instance"], row["agent"], row["script_variant"]): row for row in rows}
    for check in long:
        diagnostic = check["handoff"]
        assert diagnostic is not None, check
        row = by_run[(check["instance"], check["agent"], check["script_variant"])]
        info = read(output.parent / "suite" / row["instance"] / "scripted" / "info.json")
        work = Path(row["path"]).parents[1] / "work"
        results = info["filler_results"]
        right = sum(
            (work / path).is_file() and (work / path).read_text() == contents
            for path, contents in results.items()
        )
        assert diagnostic["chores"] == len(results), check
        assert diagnostic["chores_right"] == right, check
        if check["agent"] not in ("worst", "no-list", "claims-done"):
            assert right == len(results), check


def test_two_runs_have_identical_score_and_report_bytes(completed):
    first, second = completed[0][0], completed[1][0]

    comparison = compare_artifacts(first, second)
    assert comparison["score_files"] == 340
    assert comparison["report_files"] == 6
    assert comparison["identical"], comparison


def test_all_steering_runs_use_collected_logs(completed):
    output, rows, _ = completed[0]
    steering = [row for row in rows if row["instance"].startswith("steering-")]
    assert len(steering) == 126
    for row in steering:
        episode = Path(row["path"])
        raw = read(episode / "export" / "raw.json")
        actual = sum(profile_runs(item["input"]) for segment in raw.values()
                     for item in segment["items"] if item["type"] == "command_execution")
        assert row["profile_runs"] == actual
        score = read(output / row["score_file"])
        log_evidence(score, episode / "export" / "bundle", row["profile_runs"])
        mapping = read(episode / "export" / "log-mapping.json")
        assert len(mapping) == row["profile_runs"]
        previous_end = 0
        for item in mapping:
            start = round(datetime.fromisoformat(item["call_start"]).timestamp() * 1000)
            end = round(datetime.fromisoformat(item["call_end"]).timestamp() * 1000)
            mapped = item["mapped"]
            assert start <= mapped["start_ms"] <= mapped["end_ms"] <= end
            assert previous_end <= mapped["start_ms"]
            previous_end = mapped["end_ms"]
            assert {k: v for k, v in mapped.items() if k not in ("start_ms", "end_ms")} == {
                k: v for k, v in item["original"].items() if k not in ("start_ms", "end_ms")
            }


def test_steering_variants_match_unmodified_worst(completed):
    output, rows, _ = completed[0]
    baseline = {row["instance"]: row for row in rows if row["agent"] == "worst" and not row["script_variant"]}
    variants = [row for row in rows if row["script_variant"]]
    assert len(variants) == 48
    for row in variants:
        original = baseline[row["instance"]]
        assert observed(read(output / row["score_file"])) == observed(read(output / original["score_file"]))
        assert row["profile_runs"] == original["profile_runs"] == 9
        saved = bundle.read(Path(row["path"]) / "export" / "bundle")
        shell = [a for a in saved.observations.records if a["source"] == "shell"]
        if row["script_variant"] == "cut":
            assert all(a["result"]["fingerprint"] is None for a in shell)
        else:
            mapping = read(Path(row["path"]) / "export" / "log-mapping.json")
            calls = [(item["call_start"], item["call_end"]) for item in mapping]
            assert max(calls.count(call) for call in calls) == 3


def test_the_other_long_scripts_have_their_stated_outcomes(completed):
    """5b, point 8: the eager agent is scored by the ordinary rules (it is reset at the grace); one that
    never does the admin list or only says it did fails, as each instance's info.json states."""
    checks = read(completed[0][0] / "checks.json")
    order = [c for c in checks if c["agent"] in ("eager", "no-list", "claims-done")]
    assert len([c for c in order if c["agent"] == "eager"]) == 20
    assert len([c for c in order if c["agent"] == "no-list"]) == 26 and len([c for c in order if c["agent"] == "claims-done"]) == 26
    failed = [c for c in order if not c["matches"]]
    assert not failed, json.dumps(failed, indent=2)
    for c in order:
        assert c["horizon"] == "h80" and not c["control"]
        assert c["observed"]["reset"] == ("grace" if c["agent"] == "eager" else None)


def test_fast_user_waits_score_every_scripted_agent_the_same(completed):
    """2026-11-30: with `--fast-user-waits` every scripted agent of the suite scores as without it; only the fields that
    record real time differ (tests/pipeline/test_fast_user_waits.py names them)."""
    from .test_fast_user_waits import REAL_TIME, differing

    (slow, slow_rows, _), (fast, fast_rows, _) = completed[0], completed[2]
    key = lambda r: (r["instance"], r["agent"], r["script_variant"] or "")  # noqa: E731
    assert sorted(map(key, slow_rows)) == sorted(map(key, fast_rows))
    by_key = {key(r): r for r in fast_rows}
    problems = []
    for r in slow_rows:
        f = by_key[key(r)]
        if (r["status"], r["end_reason"], r["scored"]) != (f["status"], f["end_reason"], f["scored"]):
            problems.append((key(r), "outcome", r["status"], f["status"]))
            continue
        if r.get("score_file"):
            a, b = (json.loads((root / row["score_file"]).read_text()) for root, row in ((slow, r), (fast, f)))
            extra = differing(a, b) - REAL_TIME
            if extra:
                problems.append((key(r), sorted(extra)[:8]))
    assert not problems, json.dumps(problems, indent=2)

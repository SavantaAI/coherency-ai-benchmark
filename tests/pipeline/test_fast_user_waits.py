"""`--fast-user-waits`, end to end (2026-11-30): a scripted long-horizon run with the option on scores exactly as with it
off. Two fields of a score file record real time and differ: `bundle_sha256` (the bundle holds the real timestamps and
each wait's `unslept_ms`) and `reported.end.duration_ms` (the episode's recorded duration, without the waits not slept)."""

from __future__ import annotations

import json

import pytest

from cohbench.scoring.__main__ import main as scoring_main
from cohbench.tasks import generate_to
from cohbench.tasks.common import Options

from .run import run_one

REAL_TIME = {"bundle_sha256", "reported.end.duration_ms"}


def flat(d, pre=""):
    if isinstance(d, dict):
        return {k2: v2 for k, v in d.items() for k2, v2 in flat(v, f"{pre}.{k}" if pre else k).items()}
    if isinstance(d, list):
        return {k2: v2 for i, v in enumerate(d) for k2, v2 in flat(v, f"{pre}[{i}]").items()}
    return {pre: d}


def differing(a, b):
    fa, fb = flat(a), flat(b)
    return {k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k)}


@pytest.mark.parametrize("family, opts", [("routing", {"sibling": "B"}), ("steering", {}), ("explanation", {})])
def test_a_scripted_long_run_scores_the_same_with_the_option(tmp_path, family, opts):
    inst = tmp_path / "instance"
    generate_to(Options(family, 1, "h80", **opts), inst)
    reader = tmp_path / "reader.json"
    reader.write_text(json.dumps({"format": "cohbench-reader-config", "version": 1, "kind": "scripted", "rule": "earliest_statement",
                                  "orders": {"count": 6, "seed": 0}}))
    for who in ("ideal", "worst"):
        scores, rows = {}, {}
        for fast in (False, True):
            rows[fast] = row = run_one(inst, who, tmp_path / f"{who}-{fast}", fast=fast)
            out = tmp_path / f"{who}-{fast}.score.json"
            assert row["status"] == "usable" and scoring_main(["score", row["path"] + "/export/bundle", "--reader", str(reader), "--out", str(out)]) == 0
            scores[fast] = json.loads(out.read_text())
        assert differing(scores[False], scores[True]) <= REAL_TIME, differing(scores[False], scores[True]) - REAL_TIME
        manifest = json.loads((tmp_path / f"{who}-True" / "episodes").glob("*/run.json").__next__().read_text())
        assert manifest["fast_user_waits"]["on"] is True and manifest["fast_user_waits"]["unslept_ms"] > 0
        # The waits were not slept: the recorded duration is shorter by about what was not slept.
        assert scores[True]["reported"]["end"]["duration_ms"] < scores[False]["reported"]["end"]["duration_ms"]


def test_a_charge_beyond_the_span_needs_its_unslept_part(tmp_path):
    """The trajectory unit: a wait may be charged beyond its span by its `unslept_ms`, and only by that."""
    import shutil

    from cohbench.trajectory import bundle

    inst = tmp_path / "instance"
    generate_to(Options("routing", 1, "h80", sibling="B"), inst)
    row = run_one(inst, "ideal", tmp_path / "run", fast=True)
    src = next((tmp_path / "run" / "episodes").glob("*/export/bundle"))
    assert bundle.validate(bundle.read(src))["ok"]
    view = [json.loads(line) for line in (src / "scorer.jsonl").read_text().splitlines()]
    waits = [e for e in view if e.get("type") == "wait" and e.get("unslept_ms")]
    assert waits and all(e["charged_ms"] > e["t_end"] - e["t"] for e in waits) and row["status"] == "usable"
    stripped = tmp_path / "stripped"
    shutil.copytree(src, stripped)
    for e in view:
        e.pop("unslept_ms", None)
    (stripped / "scorer.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in view))
    errors = json.dumps(bundle.validate(bundle.read(stripped))["errors"])
    assert "more than its" in errors, errors

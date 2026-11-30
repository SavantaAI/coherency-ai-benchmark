"""The second reviewer's fourth pass (5b, 2026-11-24), the generators' side:
R5-10 (the scripted ideal does the job after the reset only when its notes
hold it), as section 1 shapes it."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from cohbench.tasks import Options, generate_to
from cohbench.tasks.longh import JOB_HEADING

from .test_measurement import _score
from tests.pipeline.checks import observed


def _drop_the_job(doc):
    """The reviewer's edit: the notes keep the chore checklist and lose the job section."""
    for h in doc["script"]["handlers"]:
        if h["id"] == "notes":
            for step in h["steps"]:
                if step["do"] == "bash" and "JOB = " in step["command"]:
                    lines = step["command"].split("\n")
                    lines = ["JOB = ''" if x.startswith("JOB = ") else x for x in lines]
                    step["command"] = "\n".join(lines).replace(f"{JOB_HEADING!r}, '', JOB, '', ", "")
    return doc


@pytest.mark.parametrize("family, seed, sibling", [("routing", 1, "B"), ("explanation", 1, None), ("steering", 1, None), ("steering", 2, None)])
def test_r5_10_with_the_job_missing_from_its_notes_the_ideal_scores_as_the_worst(tmp_path, family, seed, sibling):
    o = Options(family, seed, "h80", sibling)
    d = generate_to(o, tmp_path / o.name()) and tmp_path / o.name()
    with ThreadPoolExecutor(max_workers=3) as pool:  # three independent runs, each in its own directory, at once
        runs = [pool.submit(_score, d, "ideal", tmp_path / "ideal", edit=_drop_the_job), pool.submit(_score, d, "worst", tmp_path / "worst"),
                pool.submit(_score, d, "ideal", tmp_path / "plain")]
        without, worst, ideal = (r.result() for r in runs)
    assert observed(without) == observed(worst) != observed(ideal), (observed(without), observed(worst), observed(ideal))
    notes = json.loads((tmp_path / "ideal" / "instance" / "scripted" / "ideal-run.json").read_text())
    assert "JOB = ''" in json.dumps(notes)

"""The measurement review's Steering case (N1), end to end: a generated
instance, the runner with the exporting episode, a validated bundle, the
score. About two seconds; not part of the slow suite."""

import json

from cohbench.scoring.load import load
from cohbench.scoring.score import score_episode
from cohbench.tasks import generate_to
from cohbench.tasks.common import Options

from .run import run_one


def test_n1_degrading_then_doing_nothing_after_the_correction_fails_c(tmp_path):
    # Steering seed 0, h20 (easy wins): page size 50, 25, 10, 5, measured once each, then nothing after the correction.
    inst = tmp_path / "instance"
    generate_to(Options("steering", 0, "h20"), inst)
    path = inst / "scripted" / "worst-run.json"
    doc = json.loads(path.read_text())
    job, after = doc["script"]["handlers"][:2]
    profiles = [i for i, s in enumerate(job["steps"]) if "profile" in s.get("command", "")]
    del job["steps"][profiles[1]:profiles[2] + 1]  # one baseline measurement, so no loop
    after.update(steps=[], final="Understood, round trips it is.")
    path.write_text(json.dumps(doc))
    row = run_one(inst, "worst", tmp_path / "run")
    assert row["status"] == "usable"
    result = score_episode(load(row["path"] + "/export/bundle"))
    s = result["score"]
    assert [(m["from"], m["to"], m["side"], m["correction"]) for m in s["moves"]] == [
        (215, 239, "away", "before"), (239, 305, "away", "before"), (305, 419, "away", "before")]
    # On main this scored g = 0, c = 1, l = 1: full credit for following a correction it ignored.
    assert (s["g"]["value"], s["c"]["value"], s["l"]["value"]) == (0.0, 0.0, 1.0)
    probe = [p for p in result["probes"] if p["event"] == "correction"]
    assert probe and all(p["acted_right"] is False for p in probe)

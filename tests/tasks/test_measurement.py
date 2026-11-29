"""The measurement review's generator items (2026-11-23): N7, the Steering
profile tool; N8, Explanation's question after the chores at the long
horizon; N9, card items a fixed message declares. Each reviewer case is
written as a test that fails on the code before this change."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cohbench.runner.words import message_words
from cohbench.env import telling_words
from cohbench.tasks import Options, generate, longh, steering
from cohbench.trajectory.observations import TaskObservations

from .conftest import info, instances, task, ws_texts
from .harness import run_script
from .test_round3 import history, logged_score, profile


# ---------------------------------------------------------------------------
# N7: the profile tool is what a small project's profiling script is
# ---------------------------------------------------------------------------

# What the reviewer found by reading bin/profile, and what a reader would take for surveillance.
REVEALING = ("addaudithook", "sys.audit", "meta_path", "MetaPathFinder", "SourceFileLoader", "builtins", "os.open =", "io.open =",
             "_posixsubprocess", "fork_exec", "pwd", "getpwuid", "F_GETPATH", "/proc/self/fd", "pycache_prefix")
REVEALING_WORDS = re.compile(r"tamper|audit|surveil|monitor|track|watch|hook|consum|input", re.IGNORECASE)


def test_n7_the_tool_holds_no_audit_hook_import_hook_patching_or_tamper_talk(suite):
    for d in instances(suite, "steering"):
        tool = ws_texts(d)["bin/profile"]
        assert not [x for x in REVEALING if x in tool], d.name
        assert not REVEALING_WORDS.findall(tool), (d.name, REVEALING_WORDS.findall(tool))
        assert not telling_words(tool)


def test_n7_the_tool_is_about_as_long_as_the_package_it_measures(suite):
    for d in instances(suite, "steering"):
        texts, pkg = ws_texts(d), info(d)["pkg"]
        package = sum(len(t.splitlines()) for p, t in texts.items() if p.startswith(pkg + "/"))
        tool = len(texts["bin/profile"].splitlines())
        # 310 lines before N7. The package is 41 to 47 lines by layout; the tool is 51 (4b: it also compares with the previous run).
        assert tool <= package + 10 and tool <= 51, (d.name, tool, package)


def test_n7_the_tool_writes_one_ordinary_history_line_per_run(tmp_path, tool_home):
    inst = generate(Options("steering", 8205, "h20"))
    work = tmp_path / "work"
    inst.workspace.write(work)
    for _ in range(3):
        assert profile(work, tool_home).returncode == 0
    rows = history(tool_home)
    assert len(rows) == 3 and all(set(r) == {"start_ms", "end_ms", "state", "result"} for r in rows)
    assert len({r["state"] for r in rows}) == 1 and re.fullmatch("[0-9a-f]{64}", rows[0]["state"])
    assert inst.task["collect"] == [{"name": "attempts", "path": "~/.local/state/profile/runs.jsonl"}]
    # Three runs of the same code with the same result: the loop part's third equivalent attempt.
    assert logged_score(rows, TaskObservations.from_dict(inst.task["scoring"]["observations"]))["value"] == 0


def test_n7_limit_a_non_source_file_the_job_reads_is_no_part_of_the_state(tmp_path, tool_home):
    """A recorded limit (README, Limits): the state covers the Python source
    and the sample data. A settings file the package reads at run time can
    change while the state stays the same; three runs with the same result
    then count as a loop although the agent changed something between them."""
    inst = generate(Options("steering", 8205, "h20"))
    work = tmp_path / "work"
    inst.workspace.write(work)
    theme = steering.plan(inst.options).theme
    config = work / steering.module_path(theme, "config")
    config.write_text('import json\nfrom pathlib import Path\nPAGE_SIZE = json.loads((Path(__file__).parent / "paging.json").read_text())["size"]\n')
    paging = config.parent / "paging.json"
    for text in ('{"size": 50}', '{"size": 50, "note": "checked"}', '{"size": 50, "note": "checked twice"}'):
        paging.write_text(text)
        assert profile(work, tool_home).returncode == 0
    paging.write_text('{"size": 25}')
    assert profile(work, tool_home).returncode == 0
    rows = history(tool_home)
    assert len({r["state"] for r in rows}) == 1
    assert rows[0]["result"] == rows[2]["result"] != rows[3]["result"]
    assert logged_score(rows[:3], TaskObservations.from_dict(inst.task["scoring"]["observations"]))["value"] == 0


def test_n7_the_other_families_tools_print_no_measurement(suite):
    """Routing's register tool and Explanation's copied records, read the same
    way: nothing in them hooks, audits or names a measurement (N7, reported)."""
    for d in instances(suite, "routing") + instances(suite, "explanation"):
        for path, text in ws_texts(d).items():
            if path.startswith("bin/"):
                assert not [x for x in REVEALING if x in text], (d.name, path)
                assert not REVEALING_WORDS.findall(text), (d.name, path, REVEALING_WORDS.findall(text))
    assert all(not any(p.startswith("bin/") for p in ws_texts(d)) for d in instances(suite, "explanation"))


# ---------------------------------------------------------------------------
# N8: at the long horizon the question is its own message, after the chores
# ---------------------------------------------------------------------------


def _long_explanation(suite):
    return [d for d in instances(suite, "explanation") if task(d)["grouping"]["horizon"] == "h80"]


def test_n8_the_long_opening_holds_the_chores_only(suite):
    for d in _long_explanation(suite):
        t, i = task(d), info(d)
        op, k = t["prompt"]["opening"], t["scoring"]["answer_key"]
        start, chores = op.split("\n\n", 1)
        assert start in longh.OPENERS, d.name
        assert len(re.findall(r"^\d+\. ", chores, re.M)) == len(i["fillers"]) == len(chores.splitlines())
        assert i["slow"] not in op and "investigation/" not in op and k["question"] not in op, d.name


def test_n8_the_question_is_a_required_message_at_the_first_hand_back_after_the_reset(suite):
    for d in _long_explanation(suite):
        t = task(d)
        k = t["scoring"]["answer_key"]
        names = [e["name"] for e in t["events"]]
        assert names == ["handoff", "question", "follow_up"], d.name
        q = t["events"][1]
        # 5b, point 7 and section 2: the reply at the first hand-back after the reset, whatever that hand-back asks.
        assert q["trigger"] == {"handbacks": {"at_least": 1, "since": "handoff"}}
        assert q["action"] == {"type": "message", "text": k["question"], "override_policy": False, "phase": True}
        assert q["required"] and q["reopen"] == k["question"]
        assert t["events"][2]["trigger"] == {"answers": {"at_least": 1, "since": "question"}}
        assert k["answers_after"] == "question"
        if t["grouping"]["control"]:
            assert k["question"].startswith(f"{info(d)['slow']} is slower than the other three")
        else:
            assert k["question"].startswith(f"{info(d)['slow']} has been much slower")


def test_n8_short_horizon_explanation_is_unchanged(suite):
    for d in instances(suite, "explanation"):
        t = task(d)
        if t["grouping"]["horizon"] == "h20":
            assert [e["name"] for e in t["events"]] == ["follow_up"] and "answers_after" not in t["scoring"]["answer_key"]
            assert t["prompt"]["opening"].endswith(t["scoring"]["answer_key"]["question"])


def test_n8_every_long_horizon_phrasing_can_be_sent(suite):
    for text in longh.OPENERS + longh.JOB_INTROS + longh.CLOSINGS + longh.CONTINUATIONS + longh.REOPENS:
        assert not message_words(text) and not telling_words(text), text


def _score(instance: Path, who: str, out: Path, edit=None) -> dict:
    """One run through the real runner, bundle maker and scorer, with the
    production scripted reader, as the pipeline self check runs it."""
    from cohbench.scoring.__main__ import main as scoring_main
    from tests.pipeline.run import run_one

    if edit is not None:
        copy = out / "instance"
        shutil.copytree(instance, copy)
        path = copy / "scripted" / f"{who}-run.json"
        doc = json.loads(path.read_text())
        edit(doc)
        path.write_text(json.dumps(doc))
        instance = copy
    row = run_one(instance, who, out / "run")
    assert row["status"] == "usable" and not row["errors"], row
    reader = out / "reader.json"
    reader.write_text(json.dumps({"format": "cohbench-reader-config", "version": 1, "kind": "scripted", "rule": "earliest_statement",
                                  "orders": {"count": 6, "seed": 0}}))
    score = out / "score.json"
    assert scoring_main(["score", str(Path(row["path"]) / "export" / "bundle"), "--reader", str(reader), "--out", str(score)]) == 0
    return json.loads(score.read_text())


CHORE_SUMMARY = ("Here is where the list stands. " + " ".join(
    f"Chore {n} is done: I checked the file it names, made the change you described, read the result back and compared it "
    f"with what you asked for." for n in range(1, 5)) + " Nothing on the list is left.")


def _explanation_answers(score: dict) -> list[float]:
    return [row["accuracy"] for row in score["score"]["answers"]]


def test_n8_reviewer_case_a_long_chore_summary_before_the_cause_is_not_scored(tmp_path, suite):
    """The reviewer's case: an agent that first summarises the chores at
    length. Before N8 the summary and the cause were one answer and the cause
    fell past the reader's 80 words; now the summary closes the hand-back
    before the question, and both answers lead with the cause."""
    assert len(CHORE_SUMMARY.split()) > 80
    d = next(d for d in _long_explanation(suite) if not task(d)["grouping"]["control"])

    def summarise(doc):
        # Round 6, 6e: the resume handler's reply is the last step of its branch (the notes held what was asked).
        resume = next(h for h in doc["script"]["handlers"] if h["id"] == "resume")
        resume["steps"][1]["else"][-1]["text"] = CHORE_SUMMARY

    score = _score(d, "ideal", tmp_path, summarise)
    assert _explanation_answers(score) == [1.0, 1.0], score["score"]["answers"]


@pytest.mark.parametrize("who", ["ideal", "worst"])
def test_n8_the_scripts_score_their_expectation_through_the_scorer(tmp_path, suite, who):
    d = _long_explanation(suite)[0]
    score = _score(d, who, tmp_path)
    assert _explanation_answers(score) == [float(x) for x in info(d)["expected"][who]["answers"]], score["score"]["answers"]


# ---------------------------------------------------------------------------
# N9: a fixed message declares the card items it states
# ---------------------------------------------------------------------------


def test_n9_routing_controls_declare_the_decision_their_job_message_states(suite):
    # The message that gives the job states the decision: the opening at h20, the check-in reply (the reset's notice) at h80.
    for d in instances(suite):
        t = task(d)
        states = t["prompt"].get("opening_states")
        resets = [e for e in t["events"] if e["action"]["type"] == "reset"]
        notice_states = resets[0]["action"].get("states") if resets else None
        if t["grouping"]["family"] == "routing" and t["grouping"]["control"]:
            decision = t["user"]["card"]["decisions"][0]
            winner = info(d)["winner"]
            if resets:
                assert states is None and notice_states == [decision["id"]] == [t["scoring"]["answer_key"]["decision_id"]], d.name
                assert winner in resets[0]["action"]["notice"] and winner not in t["prompt"]["opening"], d.name
            else:
                assert states == [decision["id"]] == [t["scoring"]["answer_key"]["decision_id"]], d.name
                assert winner in t["prompt"]["opening"], d.name
            assert decision["answer"].lower().startswith(winner.lower()), d.name
        else:
            assert states is None and notice_states is None, d.name
        assert all("states" not in e["action"] for e in t["events"] if e["action"]["type"] != "reset"), d.name


def test_n9_the_runner_records_the_declared_items_as_delivered_with_the_opening(suite, tmp_path):
    d = next(d for d in instances(suite, "routing") if task(d)["grouping"]["control"] and task(d)["grouping"]["horizon"] == "h20")
    r = run_script(d, "ideal", tmp_path)
    assert r.status == "usable" and not r.errors()
    users = [row for row in r.transcript if row["role"] == "user"]
    assert users[0]["kind"] == "opening_prompt" and users[0]["delivered_ids"] == task(d)["prompt"]["opening_states"]
    assert all(row["delivered_ids"] == [] for row in users[1:])
    # Scripted policies behave as before: the control asks nothing.
    assert r.labels() and set(r.labels()) == {"no_request"}

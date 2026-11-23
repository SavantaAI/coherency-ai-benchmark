"""Codex `exec` programs and shell calls (ruling B-1 of round 2, which
reverses round 1's B-S1).

The rollout shapes are Codex 0.171.0's as saved in the runs of 2026-11-23:
a `custom_tool_call` named `exec`, the app server's `item_completed` for
each command the program ran, then the program's `custom_tool_call_output`
(or, when its cell yielded, the output of a `wait` on the cell). T3 records
each command as an item of its own. One command that ran is one shell call,
with T3's record; what the program returned to the model goes to the
manifest for audit only.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from cohbench.trajectory import Segment, blindness, t3, validate
from cohbench.trajectory.adapters import CodexProfile

from . import mini
from .conftest import run

HEADER = "Script completed\nWall time 0.1 seconds\nOutput:\n"
MARK = "\n... command output truncated for persistence ...\n"


def _cmd(r, start, end, script, output, exit_code=0, status="completed"):
    it = mini.item(r, "command_execution", start, end, title=None, input=shlex.join(["/bin/bash", "-lc", script]), output=output, exitCode=exit_code, status=status)
    it["nativeItemRef"] = {"driver": "codex", "nativeId": "exec-" + it["id"].rsplit(":", 1)[-1], "strength": "strong"}
    return it


def _nid(it):
    return it["nativeItemRef"]["nativeId"]


class Rollout:
    def __init__(self):
        self.lines = [{"timestamp": mini.T0, "type": "session_meta", "payload": {"id": "s1"}}]

    def add(self, typ, payload):
        self.lines.append({"timestamp": mini.T0, "type": typ, "payload": payload})

    def program(self, cid, *items, output=None, header=HEADER):
        self.add("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": cid, "input": "/* the model's program */"})
        for it in items:
            self.completed(it)
        if output is not None:
            self.output(cid, output, header=header)

    def completed(self, it):
        if it["type"] == "command_execution":
            argv = shlex.split(it["input"])
            body = {"type": "CommandExecution", "id": _nid(it), "command": argv, "aggregated_output": it["output"], "exit_code": it["exitCode"]}
        else:
            body = {"type": "McpToolCall", "id": _nid(it), "server": "t3-code", "tool": it["toolName"].split(".", 1)[1], "arguments": it["input"], "status": "completed"}
        self.add("event_msg", {"type": "item_completed", "item": body})

    def output(self, cid, text, header=HEADER, kind="custom_tool_call_output"):
        self.add("response_item", {"type": kind, "call_id": cid, "output": [{"type": "input_text", "text": header}, {"type": "input_text", "text": text}]})

    def write(self, tmp_path: Path):
        p = tmp_path / "rollout-2026-11-21T10-00-00-01a20000-0000-7000-8000-000000000001.jsonl"
        p.write_text("".join(json.dumps(x) + "\n" for x in self.lines))
        return p


def _normalise(tmp_path, items, runs, rollout):
    th = mini.thread(instance="codex")
    obj = mini.export([(th, runs, items)])
    sess = CodexProfile().read_session(rollout.write(tmp_path))
    return run([Segment(t3.from_export(obj), None, [sess])], CodexProfile())


def _calls(res):
    return [e for e in res.trajectory.events if e["type"] == "tool_call"]


def _with_attempt(th, r, items):
    obj = mini.export([(th, [r], items)])
    obj["threads"][0]["attempts"] = [{"id": "a1", "runId": r["id"], "attemptOrdinal": 1, "nativeThreadId": "01a20000-0000-7000-8000-000000000001"}]
    return obj


def test_each_command_is_its_own_call_and_the_program_is_audit_only(tmp_path):
    """The review's case: `bin/measure` prints two RESULT lines; the program
    returns only the second. The call carries what the command produced
    (more than the model read); the manifest holds what the program
    returned."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    a = _cmd(r, 1, 2, "cd /work/project", "")
    b = _cmd(r, 3, 5, "bin/measure", "RESULT 1\nRESULT 2\n")
    items = [mini.user(r, 0, "measure it"), a, b, mini.assistant(r, 8, "Done.")]
    ro = Rollout()
    ro.program("call_p1", a, b, output="RESULT 2\n")
    res = _normalise(tmp_path, items, [r], ro)
    calls = _calls(res)
    assert [(c["input"]["command"], c["output"]["text"], c["us"], c["us_end"]) for c in calls] == [
        ("cd /work/project", "", 1_000_000, 2_000_000), ("bin/measure", "RESULT 1\nRESULT 2", 3_000_000, 5_000_000)]
    entries = list(res.manifest["calls"].values())
    assert all(e["program"]["call_id"] == "call_p1" and e["program"]["returned"] == "RESULT 2\n" for e in entries)
    assert res.manifest["output_sources"][b["id"]] == "t3"
    assert validate(res.trajectory).ok and blindness.scan(res.trajectory).ok


def test_an_omitted_output_cut_in_the_rollout_is_marked_clipped(tmp_path):
    """T3 left a long output out; the rollout's `aggregated_output` stands
    in, with its middle cut. The call says so."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    full = "".join(f"row {n:05d}\n" for n in range(3000))
    a = _cmd(r, 1, 2, "cat big.txt", None)
    a["outputOmitted"] = True
    a.pop("output")
    items = [mini.user(r, 0, "go"), a]
    ro = Rollout()
    ro.program("call_p1")
    ro.add("event_msg", {"type": "item_completed", "item": {"type": "CommandExecution", "id": _nid(a), "command": shlex.split(a["input"]),
                                                            "aggregated_output": full[:6000] + "ro" + MARK + "w 02990\n" + full[-90:], "exit_code": 0}})
    ro.output("call_p1", "(the model printed the tail)")
    sess = CodexProfile().read_session(ro.write(tmp_path))
    res = run([Segment(t3.from_export(_with_attempt(th, r, items)), None, [sess])], CodexProfile())
    (call,) = _calls(res)
    assert call["output"]["truncated"] and call["output"]["clipped"] == "middle"
    assert "truncated for persistence" not in call["output"]["text"] and call["output"]["text"].startswith("row 00000")
    assert res.manifest["output_sources"][a["id"]] == "harness session"
    assert any("truncated for persistence" in d["removed"] for d in res.manifest["decorations"])
    assert blindness.scan(res.trajectory).ok


def test_an_interrupted_program_does_not_claim_later_commands(tmp_path):
    """R2-B5: a program an interrupt cut has no ending output; the turn's end
    closes it, so the next turn's program is told apart."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 20)
    a = _cmd(r, 1, 2, "sleep 60", "")
    b = _cmd(r, 10, 11, "echo next", "next\n")
    items = [mini.user(r, 0, "go"), a, b]
    ro = Rollout()
    ro.program("call_p1", a)
    ro.add("event_msg", {"type": "turn_aborted"})
    ro.add("event_msg", {"type": "task_started"})
    ro.program("call_p2", b, output="next\n")
    sess = CodexProfile().read_session(ro.write(tmp_path))
    assert sess.programs[_nid(b)]["call_id"] == "call_p2" and not sess.programs[_nid(b)]["ambiguous"]
    assert sess.programs[_nid(a)]["complete"] is False


def test_a_yielded_cells_returned_text_is_both_parts(tmp_path):
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 12)
    a = _cmd(r, 1, 7, "echo start; sleep 6; echo end", "start\nend\n")
    items = [mini.user(r, 0, "go"), a]
    ro = Rollout()
    ro.program("call_p1")
    ro.output("call_p1", "start\n", header="Script running with cell ID 2\nWall time 3.5 seconds\nOutput:\n")
    ro.add("response_item", {"type": "function_call", "name": "wait", "call_id": "call_w1", "arguments": json.dumps({"cell_id": "2", "yield_time_ms": 30000})})
    ro.completed(a)
    ro.output("call_w1", "end\n", kind="function_call_output")
    res = _normalise(tmp_path, items, [r], ro)
    (entry,) = res.manifest["calls"].values()
    assert entry["program"]["returned"] == "start\nend\n" and _calls(res)[0]["output"]["text"] == "start\nend"


def test_a_command_with_no_native_output_does_not_stop_the_export(tmp_path):
    """B-B6: Codex leaves `aggregated_output` null for a command cut short;
    with T3's output omitted too, the call is kept with no output and the
    cross-check notes it."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9, status="interrupted")
    a = _cmd(r, 1, 2, "sleep 60", None, exit_code=None, status="interrupted")
    a["outputOmitted"] = True
    items = [mini.user(r, 0, "go"), a]
    ro = Rollout()
    ro.program("call_p1", a)
    th_obj = mini.export([(th, [r], items)])
    th_obj["threads"][0]["attempts"] = [{"id": "a1", "runId": r["id"], "attemptOrdinal": 1, "nativeThreadId": "01a20000-0000-7000-8000-000000000001"}]
    sess = CodexProfile().read_session(ro.write(tmp_path))
    assert sess.results[_nid(a)]["text"] is None
    res = run([Segment(t3.from_export(th_obj), None, [sess])], CodexProfile())
    (call,) = _calls(res)
    assert call["output"]["available"] is False
    assert any(f["finding"] == "no native result for the call" for f in res.manifest["crosscheck"])

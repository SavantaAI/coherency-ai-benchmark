"""One Codex `exec` program is one neutral call (ruling B-S1).

The rollout shapes are Codex 0.171.0's as saved in the runs of 2026-11-23:
a `custom_tool_call` named `exec`, the app server's `item_completed` for
each command the program ran, then the program's `custom_tool_call_output`
(or, when its cell yielded, the output of a `wait` on the cell). T3 records
each command as an item of its own; the model received the program's
output.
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


def test_a_program_of_two_commands_is_one_call_with_what_the_model_received(tmp_path):
    """The review's case: `bin/measure` prints two RESULT lines; the program
    returns only the second. Pi's `bin/measure | tail -n 1` records one call
    with one line; so does Codex now."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    a = _cmd(r, 1, 2, "cd /work/project", "")
    b = _cmd(r, 3, 5, "bin/measure", "RESULT 1\nRESULT 2\n")
    items = [mini.user(r, 0, "measure it"), a, b, mini.assistant(r, 8, "Done.")]
    ro = Rollout()
    ro.program("call_p1", a, b, output="RESULT 2\n")
    res = _normalise(tmp_path, items, [r], ro)
    (call,) = _calls(res)
    assert call["input"]["command"] == "cd /work/project\nbin/measure"
    assert call["output"]["text"] == "RESULT 2" and call["output"]["clipped"] == "none" and call["status"] == "ok"
    # From the first command's start to the last one's end.
    assert call["us"] == 1_000_000 and call["us_end"] == 5_000_000
    # T3's per-command records are kept for audit, outside the trajectory.
    (entry,) = res.manifest["calls"].values()
    assert [c["output"] for c in entry["program"]["commands"]] == ["", "RESULT 1\nRESULT 2\n"]
    assert "RESULT 1" not in res.trajectory.dumps()
    assert res.manifest["output_sources"][a["id"]] == "harness session (program output)"
    assert validate(res.trajectory).ok and blindness.scan(res.trajectory).ok


def test_a_failed_program_is_an_error(tmp_path):
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    a = _cmd(r, 1, 2, "ls", "a.txt\n")
    items = [mini.user(r, 0, "go"), a]
    ro = Rollout()
    ro.program("call_p1", a, output="TypeError: r.output is undefined", header="Script failed\nWall time 0.0 seconds\nOutput:\n")
    (call,) = _calls(_normalise(tmp_path, items, [r], ro))
    assert call["status"] == "error" and call["output"]["text"] == "TypeError: r.output is undefined"


def test_a_cut_in_the_session_record_is_marked_clipped(tmp_path):
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    full = "".join(f"row {n:05d}\n" for n in range(3000))
    a = _cmd(r, 1, 2, "cat big.txt", full)
    items = [mini.user(r, 0, "go"), a]
    ro = Rollout()
    ro.program("call_p1", a, output=full[:6000] + "ro" + MARK + "w 02990\n" + full[-90:])
    res = _normalise(tmp_path, items, [r], ro)
    (call,) = _calls(res)
    assert call["output"]["truncated"] and call["output"]["clipped"] == "middle"
    assert "truncated for persistence" not in call["output"]["text"] and call["output"]["text"].startswith("row 00000")
    assert any("truncated for persistence" in d["removed"] for d in res.manifest["decorations"])
    assert blindness.scan(res.trajectory).ok


def test_a_yielded_cell_ends_with_its_wait_and_its_output_is_both_parts(tmp_path):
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
    (call,) = _calls(res)
    assert call["output"]["text"] == "start\nend" and list(res.manifest["calls"].values())[0]["program"]["yields"] == 1


def test_a_driver_tool_inside_a_program_stays_its_own_call(tmp_path):
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9)
    a = _cmd(r, 1, 2, "ls", "a.txt\n")
    d = mini.dynamic(r, 3, 4, "t3-code.send_to_user", {"message": "Listed."}, {"sentMessage": "Listed.", "message": "Shown to the user."})
    d["title"] = None
    d["nativeItemRef"] = {"driver": "codex", "nativeId": "exec-mcp1", "strength": "strong"}
    items = [mini.user(r, 0, "go"), a, d]
    ro = Rollout()
    ro.program("call_p1", a, d, output='a.txt\n{"sentMessage":"Listed."}')
    res = _normalise(tmp_path, items, [r], ro)
    calls = _calls(res)
    assert [c["tool"] for c in calls] == ["shell", "send_to_user"]
    assert calls[0]["input"]["command"] == "ls"


def test_programs_whose_commands_cannot_be_told_apart_keep_one_call_per_command(tmp_path):
    """Two cells running at once (a yielded cell and a new program): a
    command completing then belongs to either. T3's calls are kept."""
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 20)
    a = _cmd(r, 1, 9, "sleep 8; echo slow", "slow\n")
    b = _cmd(r, 5, 6, "echo quick", "quick\n")
    items = [mini.user(r, 0, "go"), a, b]
    ro = Rollout()
    ro.program("call_p1")
    ro.output("call_p1", "", header="Script running with cell ID 2\nWall time 3.5 seconds\nOutput:\n")
    ro.program("call_p2", b)
    ro.output("call_p2", "quick\n")
    ro.add("response_item", {"type": "function_call", "name": "wait", "call_id": "call_w1", "arguments": json.dumps({"cell_id": "2"})})
    ro.completed(a)
    ro.output("call_w1", "slow\n", kind="function_call_output")
    sess = CodexProfile().read_session(ro.write(tmp_path))
    assert sess.programs[_nid(a)]["call_id"] == "call_p1" and _nid(b) not in sess.programs
    res = _normalise(tmp_path, items, [r], ro)
    assert [c["input"]["command"] for c in _calls(res)] == ["sleep 8; echo slow", "echo quick"]
    # The first program alone ran `a`: it is still made from its own output.
    assert _calls(res)[0]["output"]["text"] == "slow"


def test_a_program_with_no_ending_output_keeps_t3s_calls(tmp_path):
    th = mini.thread(instance="codex")
    r = mini.run_rec(th["id"], 1, 0, 9, status="interrupted")
    a = _cmd(r, 1, 2, "echo one", "one\n")
    b = _cmd(r, 3, 4, "echo two", "two\n")
    items = [mini.user(r, 0, "go"), a, b]
    ro = Rollout()
    ro.program("call_p1", a, b)  # interrupted: no output
    res = _normalise(tmp_path, items, [r], ro)
    assert [c["output"]["text"] for c in _calls(res)] == ["one", "two"]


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

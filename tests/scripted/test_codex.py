"""The Responses front for Codex: a script written for Pi answered to
Codex-shaped requests (Codex 0.171.0's shapes from the driver proof of
2026-11-23), and the programs it hands Codex doing what Pi's tools do."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from cohbench.scripted import codex

PATH = codex.PATH
DEV = "You are a coding agent. Help the user."
ENV = "<environment_context>\n  <cwd>/work/project</cwd>\n</environment_context>"


def _sse(data: bytes) -> list[dict]:
    text = data.decode()
    assert text.endswith("\n\n")
    out = []
    for block in text[:-2].split("\n\n"):
        name, payload = block.split("\n")
        assert name.startswith("event: ") and payload.startswith("data: ")
        d = json.loads(payload[6:])
        assert d["type"] == name[7:]
        out.append(d)
    return out


class Codex:
    """One Codex conversation: the whole history in every request, as Codex
    sends it over HTTP."""

    def __init__(self, srv):
        self.srv = srv
        self.input: list[dict] = [{"type": "additional_tools", "role": "developer", "tools": []},
                                  {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": DEV}]},
                                  {"type": "message", "role": "user", "content": [{"type": "input_text", "text": ENV}]}]

    def send(self) -> list[dict]:
        body = json.dumps({"model": "gpt-6-luna", "stream": True, "store": False, "input": self.input, "reasoning": {"effort": "low"}}).encode()
        status, headers, data = self.srv.raw("POST", PATH, body, {"x-api-key": None, "authorization": "Bearer placeholder", "accept": "text/event-stream"})
        assert status == 200, data
        assert "Content-Type" not in headers  # untyped, as the ChatGPT backend sends it
        events = _sse(data)
        assert [e["type"] for e in events][0] == "response.created" and events[-1]["type"] == "response.completed"
        assert [e["sequence_number"] for e in events] == list(range(len(events)))
        items = events[-1]["response"]["output"]
        assert items == [e["item"] for e in events if e["type"] == "response.output_item.done"]
        self.input += [{**i, "content": i["content"]} if i["type"] == "message" else i for i in items]
        return items

    def user(self, text: str) -> list[dict]:
        self.input.append({"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]})
        return self.send()

    def output(self, item: dict, text: str) -> list[dict]:
        self.input.append({"type": "custom_tool_call_output", "call_id": item["call_id"],
                           "output": [{"type": "input_text", "text": "Script completed\nWall time 0.1 seconds\nOutput:\n"}, {"type": "input_text", "text": text}]})
        return self.send()


SCRIPT = {
    "version": 1,
    "handlers": [
        {"steps": [{"do": "bash", "command": "echo job-{{n}}", "say": "Starting.", "capture": [{"var": "job", "regex": "(job-\\d+)"}]},
                   {"do": "write", "path": "/work/project/out.txt", "content": "{{job}}\n"}],
         "final": "Done with {{job}}."},
        {"steps": [{"do": "tool", "name": "mcp__t3-code__send_to_user", "input": {"message": "Heads up: {{job}}"}}], "final": "Sent."},
    ],
    "vars": {"n": "7"},
}


def test_a_pi_script_answers_a_codex_conversation(server):
    server.load(SCRIPT)
    c = Codex(server)
    first = c.user("Please run the job.")
    assert [i["type"] for i in first] == ["message", "custom_tool_call"]
    assert first[0]["phase"] == "commentary" and first[0]["content"][0]["text"] == "Starting."
    call = first[1]
    assert call["name"] == "exec" and re.fullmatch(r"call_[0-9a-f]+", call["call_id"]) and "toolu_" not in json.dumps(first)
    assert 'tools.exec_command({cmd: "echo job-7"' in call["input"]
    second = c.output(call, "job-7\n")
    assert second[0]["type"] == "custom_tool_call" and "tools.exec_command" in second[0]["input"]
    third = c.output(second[0], "Successfully wrote 6 bytes to /work/project/out.txt")
    assert [i["type"] for i in third] == ["message"] and third[0]["phase"] == "final_answer"
    assert third[0]["content"][0]["text"] == "Done with job-7."
    # The second user message is handler 1: Codex's context message was not counted.
    nxt = c.user("Anything else?")
    assert "tools.mcp__t3_code__send_to_user" in nxt[0]["input"] and '"message": "Heads up: job-7"' in nxt[0]["input"]
    done = c.output(nxt[0], '{"sentMessage":"Heads up: job-7","message":"Shown to the user."}')
    assert done[0]["content"][0]["text"] == "Sent."
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()]
    assert {r.get("front") for r in log if r.get("path") == PATH} == {"codex"}


def test_usage_is_in_the_responses_shape(server):
    server.load({"version": 1, "handlers": [{"steps": [], "final": "ok"}]})
    c = Codex(server)
    body = json.dumps({"model": "gpt-6-luna", "stream": True, "input": c.input + [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}]}).encode()
    _, _, data = server.raw("POST", PATH, body, {"authorization": "Bearer x"})
    u = _sse(data)[-1]["response"]["usage"]
    assert set(u) == {"input_tokens", "input_tokens_details", "output_tokens", "output_tokens_details", "total_tokens"}
    assert u["input_tokens"] > 0 and u["output_tokens"] > 0 and u["total_tokens"] == u["input_tokens"] + u["output_tokens"]


@pytest.mark.skipif(not __import__("gateway.usage", fromlist=["ZSTD_AVAILABLE"]).ZSTD_AVAILABLE, reason="zstd needs Python 3.14 or later")
def test_a_zstd_body_is_read(server):
    from compression import zstd

    server.load({"version": 1, "handlers": [{"steps": [], "final": "ok"}]})
    c = Codex(server)
    body = json.dumps({"model": "m", "stream": True, "input": c.input + [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}]}).encode()
    status, _, data = server.raw("POST", PATH, zstd.compress(body), {"authorization": "Bearer x", "content-encoding": "zstd"})
    assert status == 200 and _sse(data)[-1]["response"]["output"][0]["content"][0]["text"] == "ok"


def test_the_accounts_and_models_calls(server):
    status, _, data = server.raw("GET", "/backend-api/wham/accounts/check", None, {"authorization": "Bearer x", "chatgpt-account-id": "acct-123"})
    got = json.loads(data)
    assert status == 200 and got["default_account_id"] == "acct-123" and got["accounts"][0]["workspace_backend_origin"] == "NO_CONSTRAINT"
    status, _, _ = server.raw("GET", "/backend-api/codex/models?client_version=0.171.0", None, {"authorization": "Bearer x"})
    assert status == 404


@pytest.mark.parametrize("reply", ["blue", "Red or blue?\nblue"])
def test_an_async_question_and_the_next_user_message_are_one_tool_result(reply):
    """The reply is an ordinary user message (round 3, B-3); a reply in the
    `<question>\n<answer>` shape loses its question line."""
    calls = codex.output_items([{"type": "tool_use", "id": "toolu_01abc", "name": "ask_user", "input": {"question": "Red or blue?", "options": ["red", "blue"]}}])
    (fc,) = calls
    assert fc["type"] == "function_call" and fc["name"] == "request_user_input_async" and json.loads(fc["arguments"]) == {"questions": [{"title": "Red or blue?", "options": ["red", "blue"]}]}
    raw = {"model": "m", "input": [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Pick a color."}]}, fc,
        {"type": "function_call_output", "call_id": fc["call_id"], "output": '{"accepted":true}'},
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": reply}]}]}
    msgs = codex.to_messages(raw)["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[2]["content"] == [{"type": "tool_result", "tool_use_id": "toolu_01abc", "content": "blue", "is_error": False}]
    # Accepted and not yet answered: no answer reaches the engine (B-B2).
    with pytest.raises(codex.AwaitingAnswer):
        codex.to_messages({**raw, "input": raw["input"][:-1]})


def test_an_ask_user_step_completes_only_when_the_answer_arrives(server):
    """Acceptance and answer in separate requests, as T3 sends them: the
    first advances nothing, the second completes the step, and the history
    the engine hashes is one continuous conversation (B-B2)."""
    server.load({"version": 1, "handlers": [
        {"steps": [{"do": "tool", "name": "ask_user", "input": {"question": "Red or blue?", "options": ["red", "blue"]},
                    "capture": [{"var": "color", "regex": "(red|blue)"}]}], "final": "You chose {{color}}."}]})
    c = Codex(server)
    (fc,) = c.user("Pick a color.")
    assert fc["name"] == "request_user_input_async"
    nodes = len(server.app.episode.nodes)
    c.input.append({"type": "function_call_output", "call_id": fc["call_id"], "output": '{"accepted":true}'})
    assert c.send() == []
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()]
    assert log[-1]["kind"] == "front_awaiting" and len(server.app.episode.nodes) == nodes
    items = c.user("blue")  # an ordinary user message (round 3, B-3)
    assert [i["content"][0]["text"] for i in items if i["type"] == "message"] == ["You chose blue."]
    state = server.app.episode.state()
    assert state["errors"] == [] and state["vars"]["color"] == "blue"


@pytest.mark.parametrize("bad", [
    {"input": "x"},
    {"input": [{"type": "custom_tool_call", "name": "exec", "call_id": "call_00", "input": "const r = 1;"}]},
    {"input": [{"type": "custom_tool_call_output", "call_id": "call_6e6f", "output": "x"}]},
    {"input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": ENV}]}]},
])
def test_requests_the_front_did_not_make_are_refused(bad):
    with pytest.raises(codex.FrontError):
        codex.to_messages({"model": "m", **bad})


def _held(*blocks: dict):
    """The engine's lookup, over the calls it wrote."""
    by_id = {b["id"]: {"name": b["name"], "input": b["input"]} for b in blocks}
    return by_id.get


def _bash_result(items: list[str], header: str = "Script completed") -> dict:
    block = {"type": "tool_use", "id": "toolu_01x", "name": "bash", "input": {"command": "false", "timeout": None}}
    (call,) = codex.output_items([block])
    out = [{"type": "input_text", "text": f"{header}\nWall time 0.0 seconds\nOutput:\n"}] + [{"type": "input_text", "text": t} for t in items]
    raw = {"model": "m", "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "go"}]}, call,
                                   {"type": "custom_tool_call_output", "call_id": call["call_id"], "output": out}]}
    return codex.to_messages(raw, lookup=_held(block))["messages"][-1]["content"][0]


def test_the_exit_code_and_header_come_back_as_pi_reports_them():
    res = _bash_result(["oops", "\n\nCommand exited with code 2"])
    assert res == {"type": "tool_result", "tool_use_id": "toolu_01x", "content": "oops\n\nCommand exited with code 2", "is_error": True}


@pytest.mark.parametrize("items, header, err", [
    # A command whose own output ends with the exit line is no failure: only
    # the program's own item of its own is (B-B5).
    (["log line\n\nCommand exited with code 3"], "Script completed", False),
    (["ok\n", "\n\nCommand exited with code 0"], "Script completed", False),
    (["ok\n"], "Script completed", False),
    (["partial", "\n\nCommand timed out after 2 seconds"], "Script completed", True),
    (["TypeError: x is undefined"], "Script failed", True),
])
def test_success_or_failure_is_read_from_the_outputs_structure(items, header, err):
    res = _bash_result(items, header)
    assert res["is_error"] is err and res["content"] == "".join(items)


def test_a_program_names_nothing_of_the_script_and_the_engine_holds_the_call(server):
    """B-V2: the engine holds each call by its id; no reference line."""
    (item,) = codex.output_items([{"type": "tool_use", "id": "toolu_01z", "name": "bash", "input": {"command": "echo secret-step", "timeout": None}}])
    assert "// ref:" not in item["input"] and "6563686f" not in item["input"]
    server.load(SCRIPT)
    c = Codex(server)
    call = c.user("Please run the job.")[1]
    assert "// ref:" not in call["input"]
    held = server.app.episode.tool_call(codex.tool_use_id(call["call_id"], server.app.episode.wire_ids))
    assert held == {"name": "bash", "input": {"command": "echo job-7", "timeout": None}}
    assert server.app.episode.tool_call("toolu_unknown") is None
    # An exec the engine never wrote is refused.
    c.input.append({"type": "custom_tool_call", "name": "exec", "call_id": "call_" + "ab" * 12, "input": "const r = 1;"})
    c.input.append({"type": "custom_tool_call_output", "call_id": "call_" + "ab" * 12, "output": "x"})
    body = json.dumps({"model": "m", "stream": True, "input": c.input}).encode()
    status, _, data = server.raw("POST", PATH, body, {"authorization": "Bearer x"})
    assert status == 400
    # Round 4: a neutral invalid-request error, nothing about a front; the reason is in the server's log.
    err = json.loads(data)["error"]
    assert err["type"] == "invalid_request_error" and err["message"] == "The request is not valid." and "front" not in data.decode().lower()
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()]
    assert "did not" in log[-1]["front_error"]


def _program_output(program: str) -> tuple[str, int]:
    """Run a bash program's shell command as Codex would and give (the
    combined output, exit status)."""
    proc = subprocess.run(["bash", "-c", _shell_of(program)], capture_output=True, text=True)
    return proc.stdout + proc.stderr, proc.returncode


@pytest.mark.parametrize("command, timed_out", [("echo started; sleep 30; echo late", True), ("echo started; exit 124", False), ("echo started; kill -KILL $$", False)])
def test_a_scripted_timeout_leaves_the_commands_output_as_it_was(command, timed_out):
    """B-B4, R2-B9 and round 3: past its timeout the command is stopped and
    reads as Pi's `Command timed out after N seconds`, known by the
    wrapper's exit status and the program's own clock together; nothing is
    added to the output T3 records. A command that exits 124 or is killed by
    itself before its timeout reads as an ordinary failure."""
    import time as _t

    (item,) = codex.output_items([{"type": "tool_use", "id": "toolu_01t", "name": "bash", "input": {"command": command, "timeout": 1}}])
    t0 = _t.monotonic()
    out, rc = _program_output(item["input"])
    took = _t.monotonic() - t0
    assert took < 10 and out == "started\n"
    assert (rc == codex.TIMEOUT_EXIT and took >= 1) is timed_out
    assert "const t0 = Date.now();" in item["input"] and f"r.exit_code === {codex.TIMEOUT_EXIT} && Date.now() - t0 >= 1000" in item["input"]
    assert 'text("\\n\\nCommand timed out after 1 seconds")' in item["input"]


def test_a_descendant_that_ignores_term_is_killed_after_its_shell_exits(tmp_path):
    """Round 3: the shell leading the command dies of TERM; a child that
    ignores TERM is still killed two seconds later, so it neither outlives
    the call nor holds its output open."""
    import os
    import time as _t

    pid = tmp_path / "held.pid"
    command = f"(trap '' TERM; exec sh -c 'echo $$ > {pid}; exec sleep 30') & sleep 30"
    (item,) = codex.output_items([{"type": "tool_use", "id": "toolu_01h", "name": "bash", "input": {"command": command, "timeout": 1}}])
    t0 = _t.monotonic()
    out, rc = _program_output(item["input"])
    assert _t.monotonic() - t0 < 10 and rc == codex.TIMEOUT_EXIT and out == ""
    held = int(pid.read_text())
    _t.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(held, 0)


def _shell_of(program: str) -> str:
    m = re.search(r"tools\.exec_command\(\{cmd: (\"(?:[^\"\\]|\\.)*\")", program)
    assert m, program
    return json.loads(m.group(1))


def test_write_edit_and_read_programs_do_what_pis_tools_do(tmp_path: Path):
    target = tmp_path / "sub" / "f.txt"

    def run(name, value):
        (item,) = codex.output_items([{"type": "tool_use", "id": "toolu_01y", "name": name, "input": value}])
        proc = subprocess.run(["sh", "-c", _shell_of(item["input"])], capture_output=True, text=True)
        return proc.returncode, proc.stdout

    content = "line one\nit's \"quoted\" $HOME `x`\nline three\n"
    assert run("write", {"path": str(target), "content": content}) == (0, f"Successfully wrote {len(content.encode())} bytes to {target}")
    assert target.read_text() == content
    assert run("edit", {"path": str(target), "edits": [{"oldText": "line one", "newText": "LINE 1"}]})[0] == 0
    assert target.read_text().startswith("LINE 1\n")
    code, out = run("edit", {"path": str(target), "edits": [{"oldText": "absent", "newText": "x"}]})
    assert code == 1 and "found 0" in out
    assert run("read", {"path": str(target), "offset": 2, "limit": 1, }) == (0, "it's \"quoted\" $HOME `x`\n")
    assert run("bash", {"command": "printf 'a b'", "timeout": None}) == (0, "a b")


def test_developer_messages_after_the_first_user_message_are_not_the_system_prompt():
    base = [{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": DEV}]},
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hello"}]}]
    later = base + [{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "<per-turn instructions>"}]},
                    {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "again"}]}]
    a, b = codex.to_messages({"model": "m", "input": base}), codex.to_messages({"model": "m", "input": later})
    assert a["system"] == b["system"] == DEV
    assert [m["content"][-1]["text"] for m in b["messages"]] == ["hello", "again"]


def test_a_cell_yielded_by_a_steer_is_waited_on_and_the_steer_follows_its_result(server):
    server.load({"version": 1, "handlers": [
        {"steps": [{"do": "bash", "command": "sleep 6; echo waiting", "capture": [{"var": "w", "regex": "(waiting)"}]}], "final": "first {{w}}", "on_steer": "finish"},
        {"steps": [], "final": "steer seen after {{w}}"}]})
    c = Codex(server)
    (call,) = c.user("go")
    # Codex yields the cell when the steer arrives: the output says only that.
    c.input.append({"type": "custom_tool_call_output", "call_id": call["call_id"], "output": "Script running with cell ID 2\nWall time 3.6 seconds\nOutput:\n"})
    c.input.append({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Change of plan."}]})
    (wait,) = c.send()
    assert wait["type"] == "function_call" and wait["name"] == "wait" and json.loads(wait["arguments"])["cell_id"] == "2"
    c.input.append({"type": "function_call_output", "call_id": wait["call_id"],
                    "output": [{"type": "input_text", "text": "Script completed\nWall time 2.4 seconds\nOutput:\n"}, {"type": "input_text", "text": "waiting\n"}]})
    items = c.send()
    texts = [i["content"][0]["text"] for i in items if i["type"] == "message"]
    # on_steer finish: the handler's final text goes ahead of the next reply.
    assert texts == ["first waiting\n\nsteer seen after waiting"]
    msgs = codex.to_messages({"model": "m", "input": c.input[:-len(items)]}, lookup=server.app.episode.tool_call, ids=server.app.episode.wire_ids)["messages"]
    assert [b["type"] for m in msgs for b in m["content"]] == ["text", "tool_use", "tool_result", "text"]


def test_a_cell_paused_past_its_yield_time_is_waited_on_until_it_ends(server):
    """B-S4: a cell also yields with no steer, when it runs past the
    program's 30 s yield time, and a wait can itself yield again. The front
    waits on the same cell each time, with a fresh call id, and the engine
    sees nothing until the cell ends."""
    server.load({"version": 1, "handlers": [{"steps": [{"do": "bash", "command": "sleep 70; echo late", "timeout": None}], "final": "got {{last_output}}"}]})
    c = Codex(server)
    (call,) = c.user("go")
    paused = "Script running with cell ID 3\nWall time 30.0 seconds\nOutput:\n"
    c.input.append({"type": "custom_tool_call_output", "call_id": call["call_id"], "output": paused})
    (w1,) = c.send()
    c.input.append({"type": "function_call_output", "call_id": w1["call_id"], "output": [{"type": "input_text", "text": paused}]})
    (w2,) = c.send()
    assert [json.loads(w["arguments"])["cell_id"] for w in (w1, w2)] == ["3", "3"] and w1["call_id"] != w2["call_id"]
    assert len(server.app.episode.nodes) == 1
    c.input.append({"type": "function_call_output", "call_id": w2["call_id"],
                    "output": [{"type": "input_text", "text": "Script completed\nWall time 10.0 seconds\nOutput:\n"}, {"type": "input_text", "text": "late\n"}]})
    (done,) = c.send()
    assert done["content"][0]["text"] == "got late\n"


def test_a_turn_t3_starts_with_its_own_notice_gets_an_empty_reply(server):
    server.load({"version": 1, "handlers": [{"steps": [], "final": "ok"}]})
    c = Codex(server)
    c.user("hi")
    c.input.append({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Background command completed (exit 0): /bin/bash -lc 'sleep 6'"}]})
    assert c.send() == []


def test_the_instruction_file_block_is_part_of_the_prompt():
    agents = "# AGENTS.md instructions for /work/project\n\n<INSTRUCTIONS>\nAsk only what the user can answer.\n</INSTRUCTIONS>"
    raw = {"model": "m", "input": [{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": DEV}]},
                                   {"type": "message", "role": "user", "content": [{"type": "input_text", "text": agents}]},
                                   {"type": "message", "role": "user", "content": [{"type": "input_text", "text": ENV}]},
                                   {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}]}
    got = codex.to_messages(raw)
    assert "Ask only what the user can answer." in got["system"] and [m["content"][0]["text"] for m in got["messages"]] == ["hi"]


def test_a_reply_codex_dropped_for_a_steer_is_rolled_back(server):
    server.load({"version": 1, "handlers": [
        {"steps": [{"do": "bash", "command": "echo one", "timeout": None}, {"do": "bash", "command": "echo two"}], "final": "done", "on_steer": "abandon"},
        {"steps": [], "final": "steer taken"}]})
    c = Codex(server)
    (first,) = c.user("go")
    c.input.append({"type": "custom_tool_call_output", "call_id": first["call_id"],
                    "output": [{"type": "input_text", "text": "Script completed\nWall time 0.0 seconds\nOutput:\n"}, {"type": "input_text", "text": "one\n"}]})
    before = list(c.input)
    c.send()  # the engine answers with the second call; Codex drops it
    c.input = before + [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Stop there."}]}]
    items = c.send()
    assert [i["content"][0]["text"] for i in items if i["type"] == "message"] == ["steer taken"]
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()]
    assert log[-1].get("dropped_reply") and log[-1]["identity"]["decision"] == "resume after a dropped reply"


def test_a_dropped_reply_is_undone_whole_so_a_second_cut_goes_as_the_first(server):
    """B-B3: the dropped reply ran a `set`; the variable is restored and the
    reply's node leaves the index. The reply to the steer is cut in turn,
    and that second cut is again a dropped reply, not a stale history."""
    server.load({"version": 1, "vars": {"stage": "one"}, "handlers": [
        {"steps": [{"do": "bash", "command": "echo one", "timeout": None},
                   {"do": "set", "var": "stage", "value": "two"},
                   {"do": "bash", "command": "echo {{stage}}", "timeout": None}], "final": "done", "on_steer": "abandon"},
        {"steps": [{"do": "bash", "command": "echo at-{{stage}}", "timeout": None}], "final": "first steer done", "on_steer": "abandon"},
        {"steps": [], "final": "second steer at {{stage}}"}]})
    c = Codex(server)
    ep = server.app.episode

    def out(item, text):
        return {"type": "custom_tool_call_output", "call_id": item["call_id"],
                "output": [{"type": "input_text", "text": "Script completed\nWall time 0.0 seconds\nOutput:\n"}, {"type": "input_text", "text": text}]}

    def steer(text):
        return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}

    def last_log():
        return [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()][-1]

    (first,) = c.user("go")
    c.input.append(out(first, "one\n"))
    before = list(c.input)
    nodes = set(ep.nodes)
    (dropped,) = c.send()  # after the set; Codex drops it
    assert ep.state()["vars"]["stage"] == "two"
    c.input = before + [steer("Stop there.")]
    (second,) = c.send()
    assert last_log().get("dropped_reply") and last_log()["dropped_reply"] not in ep.nodes and len(ep.nodes) == len(nodes) + 1
    # The set was undone: the steer's step reads the old value.
    assert ep.tool_call(codex.tool_use_id(second["call_id"], ep.wire_ids))["input"]["command"] == "echo at-one"
    assert ep.tool_call(codex.tool_use_id(dropped["call_id"], ep.wire_ids)) is None  # its node left the index
    assert ep.state()["vars"]["stage"] == "one"
    # Codex cuts this reply too, for a second steer.
    c.input = before + [steer("Stop there."), steer("And another thing.")]
    items = c.send()
    log = last_log()
    assert log.get("dropped_reply") and log["identity"]["decision"] == "resume after a dropped reply"
    assert ep.state()["errors"] == [] and ep.state()["vars"]["stage"] == "one"
    # The two steers are two user messages (R3-09): the first abandons the
    # opening handler as after the first cut, the second abandons that one,
    # with the variable as it was.
    assert [i["content"][0]["text"] for i in items if i["type"] == "message"] == ["second steer at one"]


def test_the_first_reply_of_an_episode_dropped_for_a_steer_is_rolled_back(server):
    """R3-09: a steer cuts the episode's first streamed reply. The retry has
    the opening message and the steer and no assistant item; the dropped
    reply's state is undone as a later one's is, so the steer's handler reads
    the variable as it was and the conversation is the first one again."""
    server.load({"version": 1, "vars": {"stage": "one"}, "handlers": [
        {"steps": [{"do": "set", "var": "stage", "value": "two"}, {"do": "bash", "command": "echo {{stage}}", "timeout": None}],
         "final": "done", "on_steer": "abandon"},
        {"steps": [], "final": "steer taken at {{stage}}"}]})
    c = Codex(server)
    ep = server.app.episode
    before = list(c.input)
    (dropped,) = c.user("go")  # Codex drops it
    assert ep.state()["vars"]["stage"] == "two"
    c.input = before + [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "go"}]},
                        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Stop there."}]}]
    items = c.send()
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()][-1]
    assert log.get("dropped_reply") and log["dropped_reply"] not in ep.nodes and log["conversation"] == "c1"
    assert ep.tool_call(codex.tool_use_id(dropped["call_id"], ep.wire_ids)) is None
    assert [i["content"][0]["text"] for i in items if i["type"] == "message"] == ["steer taken at one"]
    assert ep.state()["errors"] == [] and ep.state()["vars"]["stage"] == "one"


def test_call_ids_on_the_wire_are_opaque_and_the_episode_maps_them(server):
    """R2-V1: nothing of the engine's id can be read from Codex's call id;
    the episode holds the map and exports it."""
    server.load(SCRIPT)
    c = Codex(server)
    call = c.user("Please run the job.")[1]
    ep = server.app.episode
    tid = codex.tool_use_id(call["call_id"], ep.wire_ids)
    assert tid.startswith("toolu_") and re.fullmatch(r"call_[0-9a-f]{32}", call["call_id"])
    assert tid.encode().hex() not in call["call_id"] and tid not in json.dumps(c.input)
    assert ep.export_state()["wire_ids"][call["call_id"]] == tid
    with pytest.raises(codex.FrontError):
        codex.tool_use_id("call_" + tid.encode().hex(), ep.wire_ids)


def test_a_yielded_cells_text_is_kept_in_the_result(server):
    """R2-B11: what the cell printed before it yielded is part of the result."""
    server.load({"version": 1, "handlers": [{"steps": [{"do": "bash", "command": "echo a; sleep 40; echo b", "timeout": None}], "final": "got {{last_output}}"}]})
    c = Codex(server)
    (call,) = c.user("go")
    c.input.append({"type": "custom_tool_call_output", "call_id": call["call_id"],
                    "output": [{"type": "input_text", "text": "Script running with cell ID 4\nWall time 30.0 seconds\nOutput:\n"}, {"type": "input_text", "text": "a\n"}]})
    (wait,) = c.send()
    c.input.append({"type": "function_call_output", "call_id": wait["call_id"],
                    "output": [{"type": "input_text", "text": "Script completed\nWall time 10.0 seconds\nOutput:\n"}, {"type": "input_text", "text": "b\n"}]})
    (done,) = c.send()
    assert done["content"][0]["text"] == "got a\nb\n"


def test_a_dropped_final_reply_is_rolled_back_too(server):
    """R2-B8: Codex drops a final reply it was receiving when a steer comes,
    as it does a tool-call reply; the engine rolls back over it."""
    server.load({"version": 1, "vars": {"stage": "one"}, "handlers": [
        {"steps": [{"do": "bash", "command": "echo one", "timeout": None}, {"do": "set", "var": "stage", "value": "two"}], "final": "done at {{stage}}", "on_steer": "abandon"},
        {"steps": [], "final": "steer taken at {{stage}}"}]})
    c = Codex(server)
    (first,) = c.user("go")
    c.input.append({"type": "custom_tool_call_output", "call_id": first["call_id"],
                    "output": [{"type": "input_text", "text": "Script completed\nWall time 0.0 seconds\nOutput:\n"}, {"type": "input_text", "text": "one\n"}]})
    before = list(c.input)
    (final,) = c.send()
    assert final["content"][0]["text"] == "done at two"
    c.input = before + [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Stop there."}]}]
    items = c.send()
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()]
    assert log[-1].get("dropped_reply") and log[-1]["identity"]["decision"] == "resume after a dropped reply"
    assert [i["content"][0]["text"] for i in items if i["type"] == "message"] == ["steer taken at one"]

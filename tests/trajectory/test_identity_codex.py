"""The same logical episode recorded by T3 for Pi and for Codex normalises to
byte-identical trajectories.

The Codex input is built by rewriting a saved Pi record into the shapes T3
gave Codex 0.171.0 in the driver proof of 2026-11-23 (observed): provider
instance `codex` in ids and records, Codex thread ids, commands with no
title and the argv shell-quoted (`/bin/bash -lc '...'`), T3's tools named
`t3-code.<tool>` with the structured result as the output, a file the
patch added as a titleless change whose `diffStr` is the new text, and an
async question with no tool item whose answer reaches the harness as a
message. Steps Codex has no counterpart for (Pi's `tool_search`, the proof's
diagnostic `ask_user` tool) are taken out of both sides first, so both
inputs are one logical episode.
"""

from __future__ import annotations

import copy
import json
import re
import shlex
import uuid

import pytest

from cohbench.trajectory import Hints, Segment, blindness, t3, validate
from cohbench.trajectory.adapters import CodexProfile, PiProfile

from .conftest import load, run


def _ids(s: str) -> str:
    s = re.sub(r"provider((?:%(?:25)*3A)|:)pi((?:%(?:25)*3A)|:)", r"provider\1codex\2", s)
    return s.replace("provider-instance:pi:", "provider-instance:codex:")


def _structured(out):
    """T3 keeps Codex's MCP result as the structured value itself."""
    if isinstance(out, dict) and isinstance(out.get("structuredContent"), dict):
        return dict(out["structuredContent"])
    if isinstance(out, dict) and isinstance(out.get("content"), list):
        text = t3.tool_text(out)
        try:
            v = json.loads(text)
            return v if isinstance(v, dict) else {"text": text}
        except (TypeError, ValueError):
            return {"text": text}
    return out


def _item(i: dict) -> dict:
    ref = i.get("nativeItemRef")
    if ref:
        ref["driver"] = "codex"
    if i["type"] == "subagent":
        i["driver"] = i["providerInstanceId"] = "codex"
    if i["type"] == "command_execution" and i.get("title") == "bash":
        i["title"] = None
        i["input"] = shlex.join(["/bin/bash", "-lc", i["input"]])
        if i.get("output") == "(no output)":
            i["output"] = ""
    if i["type"] == "file_change" and i.get("title") == "write":
        i["title"] = None
        i["diffStr"], i["newStr"] = i.pop("newStr", None), None
        i["changes"] = [{"operation": "add", "path": i.get("fileName")}]
    if i["type"] == "dynamic_tool":
        name = i["toolName"]
        for p in ("mcp__t3-code__", "mcp__t3_code__"):
            if name.startswith(p):
                i["toolName"] = "t3-code." + name[len(p):]
                i["title"] = None
                if "output" in i:
                    i["output"] = _structured(i["output"])
        if name.endswith("delegate_task") and isinstance(i["input"].get("target"), dict):
            i["input"]["target"] = {"providerInstanceId": "codex", "model": "gpt-6-luna"}
    return i


def _record(rec: dict) -> None:
    if "providerInstanceId" in rec:
        rec["providerInstanceId"] = "codex"
    if isinstance(rec.get("modelSelection"), dict):
        rec["modelSelection"] = {"instanceId": "codex", "model": "gpt-6-luna", "options": [{"id": "reasoningEffort", "value": "low"}]}
    if rec.get("model"):
        rec["model"] = "gpt-6-luna"
    if "driver" in rec:
        rec["driver"] = "codex"
    if rec.get("nativeThreadId"):
        rec["nativeThreadId"] = str(uuid.uuid5(uuid.NAMESPACE_OID, rec["nativeThreadId"]))


def to_codex_threads(threads: list[dict]) -> list[dict]:
    out = json.loads(_ids(json.dumps(threads)))
    for th in out:
        _record(th["thread"])
        for key in ("runs", "attempts", "subagents", "messages"):
            for r in th.get(key, []):
                _record(r)
        th["items"] = [_item(i) for i in th["items"]]
        # T3 answers Codex's async question with a message (observed).
        for r in th.get("runtimeRequests", []):
            if r.get("kind") == "user_input":
                r["responseCapability"] = {"type": "message"}
        # Codex's async question: the answer is a message T3 sends the
        # harness, right after the request item.
        for n, i in enumerate(list(th["items"])):
            if i["type"] == "user_input_request":
                th["items"].insert(th["items"].index(i) + 1, {
                    **{k: i[k] for k in ("threadId", "runId", "providerTurnId", "startedAt", "updatedAt") if k in i},
                    "id": f"turn-item:message:async-answer%3A{i['requestId']}", "type": "user_message", "status": "completed",
                    "ordinal": (i.get("ordinal") or 0) + 1, "nativeItemRef": None, "parentItemId": None, "title": None,
                    "completedAt": i.get("completedAt"), "createdBy": "user", "creationSource": "server", "inputIntent": "steer",
                    "messageId": f"async-answer:{i['requestId']}", "text": "Which color do you prefer: red or blue?\nblue", "attachments": []})
    return out


def _without(threads: list[dict], pred) -> list[dict]:
    out = copy.deepcopy(threads)
    for th in out:
        th["items"] = [i for i in th["items"] if not pred(i)]
    return out


def _snapshot_threads(name: str) -> list[dict]:
    p = load(name)["projection"]
    return [{"thread": p["thread"], "runs": p["runs"], "attempts": p["attempts"], "messages": p["messages"], "subagents": p["subagents"],
             "items": p["turnItems"], "runtimeRequests": p["runtimeRequests"]}]


def _question_threads() -> tuple[list[dict], Hints]:
    threads = _without(_snapshot_threads("pi-pending-diagnostic-snapshot.json"), lambda i: i.get("toolName") == "ask_user")
    req = next(i["requestId"] for i in threads[0]["items"] if i["type"] == "user_input_request")
    # The runner's word for the answer, under the request id each side has.
    return threads, Hints(answers={req: "blue", _ids(req): "blue"})


CASES = {
    "subagent through delegate_task": lambda: (load("pi-subagent.json")["threads"], Hints()),
    "secret request": lambda: (_without(_snapshot_threads("pi-pending-secret-snapshot.json"), lambda i: i.get("toolName") == "tool_search"), Hints()),
}


def test_the_async_question_keeps_its_turn_open_where_pis_question_ends_it():
    """Not byte-identical, by ruling B-B1: Pi's question blocks its run and
    ends the turn waiting; Codex's returns at once, so the turn follows the
    run and the answer arrives inside it. Everything else is the same."""
    pi_threads, hints = _question_threads()
    a = run([Segment(t3.from_export({"threads": pi_threads}))], PiProfile(), hints)
    b = run([Segment(t3.from_export({"threads": to_codex_threads(copy.deepcopy(pi_threads))}))], CodexProfile(), hints)
    assert validate(b.trajectory).ok and blindness.scan(b.trajectory).ok
    shape = lambda r: [(e["type"], e.get("turn"), e.get("end")) for e in r.trajectory.events]  # noqa: E731
    assert ("turn_end", 1, "waiting") in shape(a) and [x for x in shape(b) if x[0] == "turn_end"] == [("turn_end", 1, "finished")]
    without_turns = lambda r: [{k: v for k, v in e.items() if k not in ("seq", "turn")} for e in r.trajectory.events if e["type"] not in ("turn_start", "turn_end")]  # noqa: E731
    assert without_turns(a) == without_turns(b)


@pytest.mark.parametrize("case", sorted(CASES))
def test_pi_and_codex_shapes_give_byte_identical_trajectories(case):
    pi_threads, hints = CASES[case]()
    codex_threads = to_codex_threads(copy.deepcopy(pi_threads))
    assert json.dumps(pi_threads) != json.dumps(codex_threads)
    a = run([Segment(t3.from_export({"threads": pi_threads}))], PiProfile(), hints)
    b = run([Segment(t3.from_export({"threads": codex_threads}))], CodexProfile(), hints)
    ra, rb = validate(a.trajectory), validate(b.trajectory)
    assert ra.ok and rb.ok, (ra.errors, rb.errors)
    assert rb.unknown == 0
    assert a.trajectory.dumps() == b.trajectory.dumps()
    assert blindness.scan(b.trajectory).ok
    assert a.manifest["adapter"]["profile"] == "pi" and b.manifest["adapter"]["profile"] == "codex"


def test_the_async_answer_message_is_dropped_and_noted():
    threads, hints = _question_threads()
    b = run([Segment(t3.from_export({"threads": to_codex_threads(threads)}))], CodexProfile(), hints)
    users = [e for e in b.trajectory.events if e["type"] == "user_message"]
    assert [u["kind"] for u in users] == ["opening_prompt"]
    assert any(d["reason"].startswith("a question's answer") for d in b.manifest["dropped"])
    (ans,) = [e for e in b.trajectory.events if e["type"] == "answer"]
    assert ans["text"] == "blue"


def test_the_shell_wrapper_is_withheld_not_shown():
    threads = to_codex_threads(load("pi-subagent.json")["threads"])
    b = run([Segment(t3.from_export({"threads": threads}))], CodexProfile())
    (call,) = [e for e in b.trajectory.events if e["type"] == "tool_call" and e["tool"] == "shell"]
    assert call["input"]["command"] == "cd /work/project && wc -l README.md"
    assert "/bin/bash" not in b.trajectory.dumps()


def test_codex_shapes_through_the_pi_profile_fail_closed():
    threads = to_codex_threads(_without(_snapshot_threads("pi-pending-secret-snapshot.json"), lambda i: i.get("toolName") == "tool_search"))
    res = run([Segment(t3.from_export({"threads": threads}))], PiProfile(), Hints(audit_only=True))
    rep = validate(res.trajectory)
    assert rep.unknown >= 1 and not rep.ok


@pytest.mark.parametrize("text, script", [
    ("/bin/bash -lc 'ls -la'", "ls -la"),
    ("/bin/bash -lc 'printf '\"'\"'x'\"'\"' > a.txt'", "printf 'x' > a.txt"),
    ("ls", "ls"),
    ("/usr/bin/env python3 -c 'print(1)'", "/usr/bin/env python3 -c 'print(1)'"),
    ("/bin/bash -lc 'unterminated", "/bin/bash -lc 'unterminated"),
])
def test_unwrap_shell(text, script):
    from cohbench.trajectory.adapters.codex import unwrap_shell

    assert unwrap_shell(text)[0] == script


def test_codex_tells_are_caught_in_structure_and_counted_in_content():
    from cohbench.trajectory.blindness import _C, _S

    assert _S["chatgpt"].search("ChatGPT") and _S["codex"].search("codex") and _S["home path"].search("/home/node/.codex/sessions")
    assert _S["tool call id"].search("call_47b77af9bfc54b12815c516b23977318")
    assert _C["Codex session file"].search("rollout-2026-11-23T07-37-28-01a20756-a4bf-77c0-898f-b8c2d4fb9e6f.jsonl")
    assert _C["T3 tool prefix"].search("t3-code.send_to_user") and _C["harness env"].search("CODEX_CA_CERTIFICATE")
    assert _C["harness tool name"].search("request_user_input_async") and _C["Codex shell wrapper"].search("/bin/bash -lc 'ls'")


def test_without_the_runner_the_answer_comes_from_t3s_record():
    threads, _ = _question_threads()
    codex = to_codex_threads(threads)
    q = next(i for i in codex[0]["items"] if i["type"] == "user_input_request")
    q["questionAnswer"] = {"requestId": q["requestId"], "questionTextById": {"0": "Which color?"}, "answers": {"0": "blue"}}
    b = run([Segment(t3.from_export({"threads": codex}))], CodexProfile())
    (ans,) = [e for e in b.trajectory.events if e["type"] == "answer"]
    assert ans["text"] == "blue" and not ans["missing"]
    assert list(b.manifest["questions"].values())[0]["answer_source"] == "T3's record of the answer"

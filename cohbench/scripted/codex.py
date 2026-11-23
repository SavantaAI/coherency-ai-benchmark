"""The OpenAI Responses front for Codex (`POST /backend-api/codex/responses`).

The scripted engine speaks the Anthropic Messages API and Pi's tool set
(`bash`, `read`, `write`, `edit`, T3's `mcp__t3-code__*`). Codex 0.171.0 on a
ChatGPT login speaks the Responses API in "code mode": the model calls one
custom tool, `exec`, with a JavaScript program that calls nested tools
(`tools.exec_command`, `tools.mcp__t3_code__send_to_user`, ...), and asks the
user with the function tool `request_user_input_async`. This module turns a
Codex request into the Messages request the engine already answers, and the
engine's reply into Responses output items Codex runs. The engine does not
change, and a script written for Pi runs under Codex unchanged.

Request (Codex to engine):

- the developer messages before the first user message become the system
  prompt, and later ones (T3 repeats its instructions at every turn) are
  left out; so are Codex's own context messages (`<environment_context>`,
  the AGENTS.md block, abort notices), so the engine counts only the user's
  messages;
- each `exec` call this front emitted becomes the engine's original call,
  which the engine holds by the call id (`Episode.tool_call`), so the
  program carries nothing of the script; its output becomes the
  `tool_result`, with Codex's `Script completed ... Output:` header removed,
  and it is an error when the header says the program failed or the last
  output item is a failing exit or a timeout;
- an async question's `{"accepted":true}` result is no answer: until the
  user's next message arrives, the request advances nothing
  (`AwaitingAnswer`, an empty reply), so the history the engine hashes is
  the same before and after; that message (an ordinary user message, round
  3's B-3) then becomes the tool result, which is what Pi's question tool
  returns.

Reply (engine to Codex):

- text becomes an assistant message item, `phase` commentary before a tool
  call and final_answer otherwise;
- `bash`, `read`, `write` and `edit` become `exec` programs that run one
  shell command through `tools.exec_command` (polling `write_stdin` past
  Codex's 30 s yield), so their effect and their result text match Pi's
  tools; a T3 tool becomes `exec` calling it by its JavaScript name;
- `ask_user` becomes `request_user_input_async`.

The tool list the engine checks calls against is Pi's, fixed here
(`OFFERED`), plus every T3 tool: Codex lists its nested tools only inside the
`exec` description, and the T3 tools it can reach are T3's.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import shlex
from typing import Any

from .wire import Usage, estimate_tokens

PATH = "/backend-api/codex/responses"

# Codex's own user-role context messages (observed, 0.171.0).
_CONTEXT_PREFIXES = ("<environment_context>", "# AGENTS.md instructions", "<user_instructions>", "<turn_aborted>", "<user_shell_command>",
                     "<permissions instructions>", "<skill", "<subagent_notification>",
                     # T3's own wake messages to Codex (CodexAdapterV2.ts, codexBackgroundCommandDetail and the subagent detail).
                     "Background command completed", "Subagent completed:", "Subagent failed:", "Subagent cancelled:")
_INSTRUCTIONS = ("# AGENTS.md instructions", "<user_instructions>")
_EXEC_HEADER = re.compile(r"\AScript (?:completed|failed)\nWall time [\d.]+ seconds\nOutput:\n?")
# Codex yields a running `exec` cell when user input arrives (a steer) and
# when the program runs past its yield time (30 s, the `@exec` line): the
# output then says only this, and `wait` on the cell gives the rest, or
# yields again after its own 30 s.
_YIELDED = re.compile(r"\AScript running with cell ID (\S+)")
_YIELD_HEADER = re.compile(r"\AScript running with cell ID \S+\nWall time [\d.]+ seconds\nOutput:\n?")
WAIT_TOOL = "wait"
_CALL_LINE = re.compile(r"^// ref: ([0-9a-f]+)$", re.M)
ACCEPTED = '{"accepted":true}'
QUESTION_TOOL = "request_user_input_async"

# Pi's tool definitions as the engine checks them (cohbench/scripted/README.md, Steps).
_NULLABLE_INT = {"type": ["integer", "null"]}
OFFERED = [
    {"name": "bash", "input_schema": {"type": "object", "properties": {"command": {"type": "string"}, "timeout": {"type": ["number", "null"]}},
                                      "required": ["command", "timeout"], "additionalProperties": False}},
    {"name": "read", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "offset": _NULLABLE_INT, "limit": _NULLABLE_INT},
                                      "required": ["path", "offset", "limit"], "additionalProperties": False}},
    {"name": "write", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                                       "required": ["path", "content"], "additionalProperties": False}},
    {"name": "edit", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "edits": {"type": "array"}},
                                      "required": ["path", "edits"], "additionalProperties": False}},
    {"name": "ask_user", "input_schema": {"type": "object", "properties": {"question": {"type": "string"}, "options": {"type": "array"}},
                                          "required": ["question"]}},
    # Pi finds T3's tools with tool_search; Codex's counterpart is the
    # `ALL_TOOLS` list inside `exec`, which the program below filters.
    {"name": "tool_search", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
]
T3_TOOLS = ("send_to_user", "request_secret", "delegate_task", "orchestrator_capabilities", "task_status", "task_cancel", "t3_thread_wait")
OFFERED += [{"name": f"mcp__t3-code__{n}", "input_schema": {"type": "object"}} for n in T3_TOOLS]


class FrontError(ValueError):
    """A Codex request this front cannot turn into a Messages request."""


# Call ids on the wire are opaque (R2-V1): `call_` and 32 random hex digits,
# Codex's own shape. The map from a wire id to the engine's call id lives in
# the episode (`Episode.wire_ids`, exported with it); a front used alone
# (tests) shares this one.
_IDS: dict[str, str] = {}


def _new_wire_id(ids: dict[str, str], tool_use_id: str) -> str:
    cid = "call_" + secrets.token_hex(16)
    ids[cid] = tool_use_id
    return cid


def _wait_call_id(tool_use_id: str, n: int, ids: dict[str, str] | None = None) -> str:
    """A fresh id for the front's `wait` on the call's cell; it maps to the call."""
    return _new_wire_id(_IDS if ids is None else ids, tool_use_id)


def call_id(tool_use_id: str, ids: dict[str, str] | None = None) -> str:
    """The Codex call id for an engine tool call id: opaque, the same one
    each time for one call."""
    ids = _IDS if ids is None else ids
    return next((k for k, v in ids.items() if v == tool_use_id), None) or _new_wire_id(ids, tool_use_id)


def tool_use_id(cid: Any, ids: dict[str, str] | None = None) -> str:
    v = (_IDS if ids is None else ids).get(cid) if isinstance(cid, str) else None
    if v is None:
        raise FrontError("a call id this front did not make")
    return v


class Pending(Exception):
    """The history ends on a yielded exec cell: Codex must wait on it before
    the engine sees the call's result. `item` is the wait call to send."""

    def __init__(self, item: dict):
        super().__init__("an exec cell is still running")
        self.item = item


class NothingNew(Exception):
    """The history holds nothing the engine has not answered: a turn T3
    started for Codex with its own notice (a background command's end)."""


# ------------------------------------------------------------------ request


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") in ("input_text", "output_text", "text"))
    return ""


def _decode_ref(js: str) -> dict | None:
    m = _CALL_LINE.search(js or "")
    if not m:
        return None
    try:
        v = json.loads(bytes.fromhex(m.group(1)).decode())
    except (ValueError, UnicodeDecodeError):
        return None
    return v if isinstance(v, dict) and isinstance(v.get("name"), str) else None


_EXIT_ITEM = re.compile(r"\n\nCommand exited with code [1-9]\d*")
_TIMEOUT_ITEM = re.compile(r"\n\nCommand timed out after [\d.]+ seconds")


def _result(output: Any) -> tuple[str, bool]:
    """(the text the engine reads, whether it is an error), from the
    output's structure (B-B5): Codex's header item says whether the program
    completed or failed; the programs this front writes put a failing exit or
    a timeout in an item of its own, the last one."""
    if isinstance(output, list):
        parts = [p.get("text", "") for p in output if isinstance(p, dict) and p.get("type") in ("input_text", "output_text", "text")]
        header = parts[0] if parts else ""
        failed = header.startswith("Script failed")
        if not _EXEC_HEADER.match(header):
            return "".join(parts), failed
        body = [_EXEC_HEADER.sub("", header, count=1), *parts[1:]]
        last = body[-1] if len(body) > 1 else ""
        err = failed or bool(_EXIT_ITEM.fullmatch(last) or _TIMEOUT_ITEM.fullmatch(last))
        return "".join(body), err
    text = output if isinstance(output, str) else ""
    return _EXEC_HEADER.sub("", text, count=1), text.startswith("Script failed")


class AwaitingAnswer(NothingNew):
    """An async question was accepted and its answer has not come: nothing
    advances the script until it does (B-B2)."""


def to_messages(raw: dict, lookup=None, ids: dict[str, str] | None = None) -> dict:
    """A Codex Responses request body as the Messages request the engine
    reads. `lookup(tool_use_id)` gives the engine's own call (`name`,
    `input`) for an `exec` this front wrote (B-V2); without one, the call
    is read from the program's reference line, if it has one."""
    if not isinstance(raw, dict):
        raise FrontError("request body is not an object")
    items = raw.get("input")
    if not isinstance(items, list):
        raise FrontError("input: a list is required")
    system: list[str] = []
    messages: list[dict] = []
    calls: dict[str, dict] = {}  # call id -> the engine's tool_use block
    questions: dict[str, str] = {}  # async question call id -> question text, until answered
    accepted: dict[str, bool] = {}  # async question call ids accepted and not yet answered
    yielded: dict[str, tuple[str, int]] = {}  # call id -> (cell id, waits so far), while its cell runs
    held: list[dict] = []  # user messages that arrived while a cell ran, delivered after its result
    partial: dict[str, list[str]] = {}  # call id -> what its cell printed before each yield

    def add(role: str, block: dict) -> None:
        if role == "user" and block["type"] == "text" and yielded:
            # Pi takes a message between tool calls: after the running call's result.
            held.append(block)
            return
        separate = block["type"] == "text" and role == "user" and messages and messages[-1]["content"][-1]["type"] == "text"
        if messages and messages[-1]["role"] == role and not separate:
            # One user message on the wire stays one: two in a row (a steer
            # after the opening message, R3-09) are not joined.
            messages[-1]["content"].append(block)
        else:
            messages.append({"role": role, "content": [block]})

    def result(cid: str, out: Any) -> None:
        text, err = _result(out)
        # What the cell printed before it yielded is part of the result (R2-B11).
        text = "".join(partial.pop(cid, [])) + text
        add("user", {"type": "tool_result", "tool_use_id": cid, "content": text, "is_error": err})
        if not yielded:
            for b in held:
                add("user", b)
            held.clear()

    for it in items:
        if not isinstance(it, dict):
            continue
        t, role = it.get("type", "message"), it.get("role")
        if t == "message" and role in ("developer", "system"):
            # The prefix before the first user message is the system prompt.
            # Developer messages later in the history are per-turn context
            # (T3 repeats its instructions at every turn) and are no part of
            # the conversation the engine matches.
            if not messages:
                system.append(_text(it.get("content")))
        elif t == "message" and role == "user":
            text = _text(it.get("content"))
            if text.lstrip().startswith(_INSTRUCTIONS) and not messages:
                # The project instruction file (coached mode), which Codex
                # sends as a user message: part of the prompt, as for Pi.
                system.append(text)
                continue
            if text.lstrip().startswith(_CONTEXT_PREFIXES):
                continue
            answered = next(iter(accepted), None)
            if answered is not None:
                # The user's reply to an accepted async question: an ordinary
                # user message (round 3, B-3), the first after it. Pi's
                # question tool returns that reply, and only now does the
                # engine see the call answered. A reply T3 wrote as
                # `<question>\n<answer>` loses the question line.
                accepted.pop(answered)
                q = questions.pop(answered)
                add("user", {"type": "tool_result", "tool_use_id": answered, "content": text[len(q) + 1:] if text.startswith(q + "\n") else text, "is_error": False})
                continue
            add("user", {"type": "text", "text": text})
        elif t == "message" and role == "assistant":
            text = _text(it.get("content"))
            if text:
                add("assistant", {"type": "text", "text": text})
        elif t == "custom_tool_call" and it.get("name") == "exec":
            tid = tool_use_id(it.get("call_id"), ids)
            ref = lookup(tid) if lookup is not None else None
            if ref is None:
                ref = _decode_ref(it.get("input"))
            if ref is None:
                raise FrontError("an exec call this front did not write")
            block = {"type": "tool_use", "id": tid, "name": ref["name"], "input": ref.get("input") or {}}
            calls[block["id"]] = block
            add("assistant", block)
        elif t == "function_call" and it.get("name") == QUESTION_TOOL:
            try:
                args = json.loads(it.get("arguments") or "{}")
            except ValueError:
                args = {}
            q = (args.get("questions") or [{}])[0] if isinstance(args, dict) else {}
            block = {"type": "tool_use", "id": tool_use_id(it.get("call_id"), ids), "name": "ask_user",
                     "input": {"question": q.get("title", ""), **({"options": q["options"]} if q.get("options") else {})}}
            calls[block["id"]] = block
            questions[block["id"]] = block["input"]["question"]
            add("assistant", block)
        elif t == "function_call" and it.get("name") == WAIT_TOOL:
            continue  # this front's own wait on a yielded cell
        elif t in ("custom_tool_call_output", "function_call_output"):
            cid = tool_use_id(it.get("call_id"), ids)
            if cid not in calls:
                raise FrontError("a tool result with no call")
            out = it.get("output")
            raw_text = out if isinstance(out, str) else "".join(p.get("text", "") for p in out or [] if isinstance(p, dict))
            y = _YIELDED.match(raw_text or "")
            if t == "function_call_output" and calls[cid]["name"] == "ask_user":
                # `{"accepted":true}`: the question is out; the answer comes
                # later as a message. The engine sees nothing yet (B-B2).
                accepted[cid] = True
            elif y:
                n = yielded.get(cid, ("", 0))[1]
                yielded[cid] = (y.group(1), n + 1)
                parts = out if isinstance(out, list) else [{"type": "input_text", "text": out or ""}]
                texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") in ("input_text", "output_text", "text")]
                if texts:
                    texts[0] = _YIELD_HEADER.sub("", texts[0], count=1)
                partial.setdefault(cid, []).append("".join(texts))
            else:
                yielded.pop(cid, None)
                result(cid, out)
        # reasoning, additional_tools and anything else: not part of the conversation
    if yielded:
        cid, (cell, n) = next(iter(yielded.items()))
        raise Pending({"type": "function_call", "id": "fc_" + secrets.token_hex(24), "status": "completed", "name": WAIT_TOOL,
                       "call_id": _wait_call_id(cid, n, ids), "arguments": json.dumps({"cell_id": cell, "yield_time_ms": 30000})})
    if not messages:
        raise FrontError("no conversation in input")
    if accepted:
        raise AwaitingAnswer()
    if messages[-1]["role"] == "assistant":
        raise NothingNew()
    return {"model": raw.get("model") or "", "max_tokens": 32000, "stream": bool(raw.get("stream", True)), "system": "\n\n".join(s for s in system if s),
            "tools": OFFERED, "messages": messages}


# ------------------------------------------------------------------ reply


def _ref(name: str, value: dict) -> str:
    return "// ref: " + json.dumps({"name": name, "input": value}, sort_keys=True, separators=(",", ":")).encode().hex()


_RUN = """let r = await tools.exec_command({cmd: CMD, yield_time_ms: 30000, max_output_tokens: 100000});
let out = r.output ?? "";
while (r.exit_code === undefined && r.session_id !== undefined) {
  r = await tools.write_stdin({session_id: r.session_id, chars: "", yield_time_ms: 30000, max_output_tokens: 100000});
  out += r.output ?? "";
}
"""


def _py(program: str, *args: str) -> str:
    """A shell command running a short Python program with arguments, all
    passed as base64 so no quoting reaches the shell."""
    b = lambda s: base64.b64encode(s.encode()).decode()  # noqa: E731
    loader = "import base64,sys;exec(base64.b64decode(sys.argv[1]).decode())"
    return "python3 -c " + json.dumps(loader) + " " + " ".join([b(program), *(b(a) for a in args)])


_WRITE = """import base64,os,sys
p=base64.b64decode(sys.argv[2]).decode();d=base64.b64decode(sys.argv[3])
os.makedirs(os.path.dirname(p) or ".",exist_ok=True)
open(p,"wb").write(d);print(f"Successfully wrote {len(d)} bytes to {p}",end="")
"""
_EDIT = """import base64,json,sys
p=base64.b64decode(sys.argv[2]).decode();edits=json.loads(base64.b64decode(sys.argv[3]))
s=open(p,encoding="utf-8").read()
for e in edits:
    n=s.count(e["oldText"])
    if n!=1:
        print(f"Could not find exactly one occurrence of the text to replace in {p} (found {n})",end="");sys.exit(1)
    s=s.replace(e["oldText"],e["newText"],1)
open(p,"w",encoding="utf-8").write(s);print(f"Successfully replaced {len(edits)} block(s) in {p}.",end="")
"""
_READ = """import base64,sys
p=base64.b64decode(sys.argv[2]).decode();a=base64.b64decode(sys.argv[3]).decode();b=base64.b64decode(sys.argv[4]).decode()
lines=open(p,encoding="utf-8",errors="replace").read().splitlines(keepends=True)
o=int(a) if a else 1;n=int(b) if b else len(lines)
print("".join(lines[o-1:o-1+n]),end="")
"""


TIMEOUT_EXIT = 124  # the wrapper's exit status when its watchdog stopped the command


def _timeout_wrapper(cmd: str, secs: str) -> str:
    """`cmd` under a watchdog: past `secs` its whole process group is sent
    TERM, then KILL two seconds later (as Pi kills the command's tree). The
    KILL goes to the group even when the shell leading it has already
    exited, so a descendant that ignores TERM is stopped too: after a
    timeout the wrapper waits for its watchdog rather than stopping it, and
    then exits `TIMEOUT_EXIT`. Nothing is printed: the command's recorded
    output is its own (round 3). The watchdog tells the wrapper by a signal
    (USR1), so no file is made or removed: Codex asks for approval before a
    command holding `rm -f`, which would stop the run. `set -m` gives the
    command a process group of its own; the wrapper's own stderr (bash's job
    notices) is dropped, the command's goes where it went (fd 3)."""
    return (f'exec 3>&2 2>/dev/null; set -m; t=; trap t=1 USR1; bash -c {shlex.quote(cmd)} 2>&3 & p=$!; '
            f'( sleep {secs}; if kill -0 $p 2>/dev/null; then kill -USR1 $$; kill -TERM -- -$p 2>/dev/null; sleep 2; kill -KILL -- -$p 2>/dev/null; fi ) >/dev/null 3>&- & w=$!; '
            f'wait $p; rc=$?; if [ -n "$t" ]; then wait $p; wait $w; rc={TIMEOUT_EXIT}; else kill $w 2>/dev/null; fi; exit $rc')


def _shell_js(cmd: str, timeout: float | None = None) -> str:
    """One shell command; its output, then a failing exit or a timeout as an
    item of its own (Pi's words). A scripted timeout stops the command and
    reads as Pi's `Command timed out after N seconds` (B-B4). It is known by
    the wrapper's exit status together with the time the program waited on
    its own clock, so a command that exits `TIMEOUT_EXIT` by itself before
    its timeout reads as an ordinary failure (R2-B9); nothing is added to
    the command's output (round 3)."""
    if timeout is None:
        return _RUN.replace("CMD", json.dumps(cmd)) + 'text(out);\nif (r.exit_code) text("\\n\\nCommand exited with code " + r.exit_code);\n'
    secs = f"{float(timeout):g}"
    return ("const t0 = Date.now();\n" + _RUN.replace("CMD", json.dumps(_timeout_wrapper(cmd, secs))) +
            f'if (r.exit_code === {TIMEOUT_EXIT} && Date.now() - t0 >= {float(timeout) * 1000:g}) {{ text(out); text("\\n\\nCommand timed out after {secs} seconds"); }}\n'
            'else { text(out); if (r.exit_code) text("\\n\\nCommand exited with code " + r.exit_code); }\n')


def exec_program(name: str, value: dict, *, ref: bool = False) -> str:
    """The `exec` input for one engine tool call. The engine holds the call
    by its id (the call id carries it), so the program names nothing of the
    script (B-V2); `ref=True` adds the old reference line, for a server with
    no lookup."""
    head = '// @exec: {"yield_time_ms": 30000, "max_output_tokens": 100000}\n' + (_ref(name, value) + "\n" if ref else "")
    if name == "bash":
        return head + _shell_js(value["command"], value.get("timeout"))
    if name == "write":
        return head + _shell_js(_py(_WRITE, value["path"], value["content"]))
    if name == "edit":
        return head + _shell_js(_py(_EDIT, value["path"], json.dumps(value["edits"])))
    if name == "read":
        off, lim = value.get("offset"), value.get("limit")
        return head + _shell_js(_py(_READ, value["path"], "" if off is None else str(off), "" if lim is None else str(lim)))
    if name == "tool_search":
        q = json.dumps(str(value.get("query", "")).lower())
        return head + (f"const q = {q};\n"
                       "text(JSON.stringify(ALL_TOOLS.filter(t => (t.name + \" \" + t.description).toLowerCase().includes(q)).map(t => t.name)));\n")
    js_name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return head + (f"const r = await tools.{js_name}({json.dumps(value)});\n"
                   'text((r.content || []).filter(c => c.type === "text").map(c => c.text).join("\\n"));\n')


def output_items(blocks: list[dict], ids: dict[str, str] | None = None) -> list[dict]:
    """The engine's reply as Responses output items."""
    out: list[dict] = []
    has_call = any(b["type"] == "tool_use" for b in blocks)
    for b in blocks:
        if b["type"] == "text":
            out.append({"type": "message", "id": "msg_" + secrets.token_hex(24), "role": "assistant",
                        "status": "completed", "phase": "commentary" if has_call else "final_answer",
                        "content": [{"type": "output_text", "text": b["text"], "annotations": [], "logprobs": []}]})
        elif b["type"] == "tool_use" and b["name"] == "ask_user":
            q = {"title": b["input"].get("question", ""), **({"options": b["input"]["options"]} if b["input"].get("options") else {})}
            out.append({"type": "function_call", "id": "fc_" + secrets.token_hex(24), "status": "completed", "name": QUESTION_TOOL, "call_id": call_id(b["id"], ids),
                        "arguments": json.dumps({"questions": [q]})})
        elif b["type"] == "tool_use":
            out.append({"type": "custom_tool_call", "id": "ctc_" + secrets.token_hex(24), "status": "completed", "call_id": call_id(b["id"], ids), "name": "exec",
                        "input": exec_program(b["name"], b["input"])})
    return out


def usage_object(u: Usage) -> dict:
    full = u.full()
    inp = int(full.get("input_tokens") or 0) + int(full.get("cache_read_input_tokens") or 0) + int(full.get("cache_creation_input_tokens") or 0)
    cached = int(full.get("cache_read_input_tokens") or 0)
    outp = int(full.get("output_tokens") or 0)
    return {"input_tokens": inp, "input_tokens_details": {"cached_tokens": cached}, "output_tokens": outp,
            "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": inp + outp}


def events(model: str, response_id: str, items: list[dict], usage: Usage) -> list[tuple[str, dict]]:
    """The event stream Codex reads: created, each item added and done, completed."""
    base = {"id": response_id, "object": "response", "model": model}
    ev: list[tuple[str, dict]] = [("response.created", {"type": "response.created", "response": {**base, "status": "in_progress", "output": []}})]
    for n, item in enumerate(items):
        ev.append(("response.output_item.added", {"type": "response.output_item.added", "output_index": n, "item": item}))
        if item["type"] == "message":
            text = item["content"][0]["text"]
            ev.append(("response.output_text.delta", {"type": "response.output_text.delta", "item_id": item["id"], "output_index": n, "content_index": 0, "delta": text}))
        ev.append(("response.output_item.done", {"type": "response.output_item.done", "output_index": n, "item": item}))
    ev.append(("response.completed", {"type": "response.completed", "response": {**base, "status": "completed", "output": items, "usage": usage_object(usage)}}))
    for n, (_, data) in enumerate(ev):
        data["sequence_number"] = n
    return ev


def encode(name: str, data: dict) -> bytes:
    return f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


def accounts_check(account_id: str | None) -> dict:
    """What `GET /backend-api/wham/accounts/check` answers for the one
    account the gateway sends (the gateway then projects it)."""
    aid = account_id or "00000000-0000-4000-8000-000000000000"
    return {"accounts": [{"id": aid, "structure": "personal", "plan_type": "plus", "workspace_backend_origin": "NO_CONSTRAINT",
                          "account_routing_override": "NO_CONSTRAINT", "can_access_with_session": True, "is_deactivated": False}],
            "account_ordering": [aid], "default_account_id": aid}


__all__ = ["PATH", "AwaitingAnswer", "FrontError", "OFFERED", "accounts_check", "encode", "estimate_tokens", "events", "exec_program", "output_items", "to_messages", "usage_object"]

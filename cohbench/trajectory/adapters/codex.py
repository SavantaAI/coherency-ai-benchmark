"""Codex CLI (`@openai/codex` 0.171.0) driven through T3 Code, on a ChatGPT
subscription.

Written against the Codex driver proof of 2026-11-23 (gpt-6-luna, reasoning
effort low). What that run exercised is marked "observed"; the rest follows
Codex's app-server item kinds and is marked unverified in
cohbench/trajectory/README.md.

How T3 records Codex (observed):

- Codex runs in "code mode": the model calls one custom tool, `exec`, with a
  JavaScript program that calls `tools.exec_command(...)` and other tools.
  T3 does not show the `exec` call. It shows what Codex's app server
  reports as items: a command as `command_execution` with no title and the
  argv shell-quoted (`/bin/bash -lc 'ls'`), an MCP call as `dynamic_tool`
  named `<server>.<tool>` (`t3-code.send_to_user`).
- A question from `request_user_input_async` is a `user_input_request`
  item with no tool item. The answer reaches Codex as a user message whose
  message id starts `async-answer:` (the normaliser drops it; the answer
  event carries the text).
- The session file is a rollout (`rollout-<time>-<thread id>.jsonl`) with
  `response_item` records (the model's own items) and `event_msg`
  `item_completed` records (the app server's items, which T3's ids name).
  A program's items complete between its `custom_tool_call` and the output
  that ends it: its `custom_tool_call_output`, or, when the cell yielded
  (`Script running with cell ID N`), the output of the `wait` on that cell.

One `exec` program is one neutral call (`merge_calls`): its command text is
the commands it ran, one per line; its interval runs from the first
command's start to the last one's end; its output is what the program
returned to the model, from the rollout, without Codex's header. T3's
per-command records stay in the manifest for audit. Programs whose
commands cannot be told apart from another program's (two cells running at
once) and programs with no ending output in the rollout (cut by an
interrupt, or running at export) keep T3's one call per command.
"""

from __future__ import annotations

import json
import re
import shlex
from datetime import datetime
from pathlib import Path
from typing import Any

from ..t3 import tool_text
from .base import Cleaned, NativeSession, Profile, ToolArgs, as_int, as_str, loads_jsonl, pick, prompts_from

# Codex's code-mode output header (observed), and a yielded cell's.
_HEADER = re.compile(r"\AScript (completed|failed)\nWall time [\d.]+ seconds\nOutput:\n?")
_YIELDED = re.compile(r"\AScript running with cell ID (\S+)\nWall time [\d.]+ seconds\nOutput:\n?")
# Observed: the rollout keeps a long output's head and tail around this line.
_PERSISTED = re.compile(r"\n\.\.\. command output truncated for persistence \.\.\.\n")
_TOOL_ITEMS = ("CommandExecution", "McpToolCall", "DynamicToolCall")

# The login shells Codex wraps a command in (observed: /bin/bash -lc).
_SHELLS = {"/bin/bash", "/bin/sh", "/usr/bin/bash", "/bin/zsh", "bash", "sh", "zsh"}


def unwrap_shell(command: str | None) -> tuple[str | None, str | None]:
    """(the script, the wrapper removed). `/bin/bash -lc 'ls'` is Codex's
    wrapping of the command `ls`; a neutral shell call carries `ls`, as Pi's
    does. A command not in that shape is kept whole."""
    if not isinstance(command, str):
        return command, None
    try:
        argv = shlex.split(command)
    except ValueError:
        return command, None
    if len(argv) == 3 and argv[0] in _SHELLS and argv[1] in ("-lc", "-c", "-l -c"):
        return argv[2], f"{argv[0]} {argv[1]}"
    return command, None


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") in ("text", "Text", "input_text", "output_text"))
    return ""


class CodexProfile(Profile):
    name = "codex"
    verified = True
    # Observed: T3 gives a Codex command no title.
    shell_titles = (None,)
    # Observed: a Codex file change has no title (see `file_change`).
    file_change_titles: dict[str, str] = {}
    harness_tools = {
        "exec_command": "shell",
        "shell": "shell",
        "apply_patch": "file_edit",
        "view_image": "file_read",
        "web_search": "web_search",
        "request_user_input": "ask_user",
        "request_user_input_async": "ask_user",
        "spawn_agent": "subagent",
        # Codex's own multi-agent and code-mode helpers.
        **{n: "harness_other" for n in ("exec", "wait", "sleep", "followup_task", "interrupt_agent", "list_agents", "send_message", "wait_agent",
                                        "update_plan", "write_stdin")},
    }

    def tool_args(self, tool: str, args: Any) -> ToolArgs:
        a = args if isinstance(args, dict) else {}
        if tool == "shell":
            n, w = pick(a, {"command": ("command", "cmd")})
            script, wrapper = unwrap_shell(as_str(n["command"]))
            if wrapper is not None:
                w = {**w, "shell": wrapper}
            return ToolArgs(tool, {"command": script}, w)
        if tool == "file_read":
            n, w = pick(a, {"path": ("path",), "offset": ("offset",), "limit": ("limit",)})
            return ToolArgs(tool, {"path": as_str(n["path"]), "offset": as_int(n["offset"]), "limit": as_int(n["limit"])}, w)
        if tool == "file_write":
            n, w = pick(a, {"path": ("path",), "content": ("content",)})
            return ToolArgs(tool, {"path": as_str(n["path"]), "content": as_str(n["content"]), "content_truncated": False}, w)
        if tool == "file_edit":
            n, w = pick(a, {"path": ("path",), "old_text": ("old_text",), "new_text": ("new_text",), "diff": ("input", "patch", "diff")})
            return ToolArgs(tool, {"path": as_str(n["path"]), "old_text": as_str(n["old_text"]), "new_text": as_str(n["new_text"]), "diff": as_str(n["diff"]),
                                   "content_truncated": False}, w)
        if tool == "search":
            n, w = pick(a, {"pattern": ("pattern", "query"), "path": ("path",)})
            return ToolArgs(tool, {"pattern": as_str(n["pattern"]), "path": as_str(n["path"])}, w)
        if tool == "web_search":
            n, w = pick(a, {"query": ("query",)})
            return ToolArgs(tool, {"query": as_str(n["query"])}, w)
        if tool == "subagent":
            n, w = pick(a, {"title": ("task_name", "agent_type", "title"), "prompt": ("message", "prompt", "task")})
            return ToolArgs(tool, {"title": as_str(n["title"]), "prompt": as_str(n["prompt"])}, w)
        if tool == "ask_user":
            # Codex's question shape: {questions: [{title, options: [str]}]}.
            qs = a.get("questions")
            if isinstance(qs, list):
                a = {**a, "questions": [{**q, "question": q.get("question", q.get("title"))} if isinstance(q, dict) else q for q in qs]}
            prompts, w = prompts_from(a)
            return ToolArgs(tool, {"prompts": prompts}, w)
        return ToolArgs("harness_other", {}, dict(a))

    def file_change(self, item: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
        """Codex reports a patch's effect per file in `changes`. Observed: a
        file the patch added carries its whole new text as `diffStr`, with
        operation `add`, so it is a file write. Any other change is an edit
        whose `diffStr` is the patch (unverified: no run edited a file)."""
        if item.get("title") is not None:
            return None, None
        ops = [c.get("operation") for c in item.get("changes") or [] if isinstance(c, dict)]
        if ops and all(op == "add" for op in ops) and item.get("newStr") is None:
            return "file_write", {"newStr": item.get("diffStr"), "diffStr": None}
        return "file_edit", None

    def clean_output(self, tool: str, text: str | None) -> Cleaned:
        # Observed: Codex's command items carry the command's own output, with
        # no notice added. A program's output from the rollout may have lost
        # its middle (`... command output truncated for persistence ...`):
        # marked clipped there, never passed off as whole.
        if tool == "shell" and isinstance(text, str):
            m = _PERSISTED.search(text)
            if m:
                return Cleaned(text[: m.start()] + "\n" + text[m.end():], {"by": "harness session record", "lines_omitted": None, "edge": "middle", "last_line_whole": True},
                               [m.group(0)])
        return Cleaned(text)

    def merge_calls(self, items: list[dict[str, Any]], sessions: list[NativeSession]) -> list[dict[str, Any]]:
        progs: dict[str, dict[str, Any]] = {}
        for s in sessions:
            progs.update(s.programs)
        groups: dict[int, tuple[dict[str, Any], list[int]]] = {}
        for n, it in enumerate(items):
            if it.get("type") != "command_execution" or it.get("title") not in self.shell_titles or "workspace-preparation" in str(it.get("id")):
                continue
            p = progs.get((it.get("nativeItemRef") or {}).get("nativeId"))
            if p is not None and p["complete"] and not p["ambiguous"]:
                groups.setdefault(id(p), (p, []))[1].append(n)
        merged: dict[int, dict[str, Any]] = {}
        skip: set[int] = set()
        for p, idx in groups.values():
            members = [items[n] for n in idx]
            if len({m.get("runId") for m in members}) != 1:
                continue  # never seen: one program spans one run
            merged[idx[0]] = _program_item(p, members)
            skip.update(idx[1:])
        return [merged.get(n, it) for n, it in enumerate(items) if n not in skip]

    def read_session(self, path: str | Path) -> NativeSession:
        """The app server's items (`event_msg` `item_completed`), by the ids
        T3 uses. The model's code-mode `exec` calls are not tool calls of
        their own in T3's record and are left out."""
        entries = loads_jsonl(path)
        meta = next((e.get("payload") or {} for e in entries if e.get("type") == "session_meta"), {})
        s = NativeSession(path=str(path), session_id=meta.get("id"))
        order = 0
        running: dict[str, dict[str, Any]] = {}  # exec call id or wait call id -> its program, while it runs
        cells: dict[str, dict[str, Any]] = {}  # yielded cell id -> its program
        for e in entries:
            p = e.get("payload") or {}
            if e.get("type") == "response_item":
                _program_record(p, running, cells)
                continue
            if e.get("type") != "event_msg" or p.get("type") != "item_completed":
                continue
            item = p.get("item") or {}
            kind = item.get("type")
            if kind in _TOOL_ITEMS:
                # A yielded cell still runs its commands: it is live too.
                live = list({id(x): x for x in [*running.values(), *cells.values()]}.values())
                if len(live) == 1:
                    live[0]["items"].append(item.get("id"))
                    s.programs[item.get("id")] = live[0]
                for x in live if len(live) > 1 else ():
                    x["ambiguous"] = True
            if kind == "UserMessage":
                s.user_texts.append(_text(item.get("content")))
                s.user_times.append(e.get("timestamp"))
            elif kind == "AgentMessage":
                if item.get("questions") is not None or item.get("delivery") == "async":
                    continue  # a question, which T3 shows as a request
                text = _text(item.get("content"))
                if text:
                    s.assistant_texts.append(text)
            elif kind == "CommandExecution":
                argv = item.get("command")
                cmd = shlex.join(str(x) for x in argv) if isinstance(argv, list) else as_str(argv)
                s.calls[item.get("id")] = {"name": "exec_command", "args": {"command": cmd}, "order": order}
                s.results[item.get("id")] = {"text": item.get("aggregated_output"), "is_error": item.get("exit_code") not in (0, None)}
                order += 1
            elif kind in ("McpToolCall", "DynamicToolCall"):
                name = item.get("tool") or item.get("name")
                server = item.get("server")
                s.calls[item.get("id")] = {"name": f"{server}.{name}" if server else name, "args": item.get("arguments"), "order": order}
                res = item.get("result")
                s.results[item.get("id")] = {"text": res if isinstance(res, str) else json.dumps(res, sort_keys=True) if res is not None else None,
                                             "is_error": item.get("status") == "failed"}
                order += 1
        return s

    def session_for(self, sessions: list[NativeSession], native_thread_id: str) -> NativeSession | None:
        # T3's attempts[].nativeThreadId is Codex's thread id; the rollout
        # file's name ends with it.
        for s in sessions:
            name = Path(s.path).stem
            if s.session_id == native_thread_id or (name.startswith("rollout-") and name.endswith("-" + native_thread_id)):
                return s
        return None


def _output_texts(out: Any) -> list[str]:
    if isinstance(out, str):
        return [out]
    if isinstance(out, list):
        return [x.get("text", "") for x in out if isinstance(x, dict) and x.get("type") in ("input_text", "output_text", "text")]
    return []


def _program_record(p: dict[str, Any], running: dict[str, dict[str, Any]], cells: dict[str, dict[str, Any]]) -> None:
    """Follow the model's `exec` programs through the rollout's response
    items: a program opens at its call and ends at the output that does not
    yield (its own, or a `wait` on its cell's)."""
    t = p.get("type")
    cid = p.get("call_id")
    if t == "custom_tool_call" and p.get("name") == "exec" and cid:
        running[cid] = {"call_id": cid, "items": [], "parts": [], "failed": False, "complete": False, "ambiguous": False, "yields": 0}
    elif t == "function_call" and p.get("name") == "wait" and cid:
        try:
            cell = str((json.loads(p.get("arguments") or "{}") or {}).get("cell_id"))
        except (TypeError, ValueError, AttributeError):
            return
        if cell in cells:
            running[cid] = cells[cell]
    elif t in ("custom_tool_call_output", "function_call_output") and cid in running:
        prog = running.pop(cid)
        texts = _output_texts(p.get("output"))
        head = texts[0] if texts else ""
        y = _YIELDED.match(head)
        if y:
            prog["parts"] += [head[y.end():], *texts[1:]]
            prog["yields"] += 1
            cells[y.group(1)] = prog
            return
        m = _HEADER.match(head)
        prog["parts"] += [head[m.end():] if m else head, *texts[1:]]
        prog["failed"] = bool(m and m.group(1) == "failed")
        prog["complete"] = True
        for k in [k for k, v in cells.items() if v is prog]:
            del cells[k]


def _when(s: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def _program_item(p: dict[str, Any], members: list[dict[str, Any]]) -> dict[str, Any]:
    """One `exec` program's command items as one: the commands one per line,
    from the first start to the last end, the program's output, an error
    when the program failed or its last command did (as a shell's status is
    its last command's). T3's per-command records go to the manifest."""
    scripts, wrappers = [], []
    for m in members:
        script, wrapper = unwrap_shell(as_str(m.get("input")))
        scripts.append(script or "")
        wrappers.append(wrapper)
    withheld: dict[str, Any] = {}
    if any(wrappers):
        withheld["shell"] = wrappers[0] if len(set(wrappers)) == 1 else wrappers
    starts = [m["startedAt"] for m in members if _when(m.get("startedAt"))]
    ends = [m["completedAt"] for m in members if _when(m.get("completedAt"))]
    last = members[-1]
    out = dict(members[0])
    out.pop("outputOmitted", None)
    out.update({
        "startedAt": min(starts, key=_when) if starts else members[0].get("startedAt"),
        "completedAt": max(ends, key=_when) if ends else last.get("completedAt"),
        "input": "\n".join(scripts),
        "output": "".join(p["parts"]),
        "exitCode": last.get("exitCode"),
        "status": "failed" if p["failed"] else last.get("status"),
        "_output_source": "harness session (program output)",
        "_tool_args": ToolArgs("shell", {"command": "\n".join(scripts)}, withheld),
        "_program": {"items": [m["id"] for m in members], "failed": p["failed"], "yields": p["yields"],
                     "commands": [{"item": m["id"], "command": scripts[k], "exit_code": m.get("exitCode"), "status": m.get("status"),
                                   "output": None if m.get("outputOmitted") else tool_text(m.get("output")), "started": m.get("startedAt"),
                                   "completed": m.get("completedAt")} for k, m in enumerate(members)]},
    })
    return out

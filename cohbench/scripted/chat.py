"""The OpenAI chat-completions front (`POST /v1/chat/completions`), for Pi
on an OpenAI-compatible API (its `openai-completions` provider kind).

The scripted engine speaks the Anthropic Messages API. Pi on this route
sends the same conversation in the chat-completions shape, written against
Pi 1.6.0's own converter (pi-ai `api/openai-completions.js`): the system
prompt as `system` messages, user messages, assistant messages with
`content` and `tool_calls`, and `tool` messages with `tool_call_id`; its
tools as `function` tools. This module turns such a request into the
Messages request the engine answers, and the engine's reply into the
chat-completions chunk stream Pi reads (deltas, a finish reason, a final
usage chunk, `[DONE]`). A script written for Pi on the Messages API runs
here as it is.

Call ids on the wire are opaque (`call_` and 32 hex digits), mapped to the
engine's own by the episode (`Episode.wire_ids`), as the Codex front does.
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

from .codex import FrontError, call_id, tool_use_id

PATH = "/v1/chat/completions"


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if any(not isinstance(p, dict) or p.get("type") != "text" or not isinstance(p.get("text"), str) for p in content):
            raise FrontError("a content part is not text")
        return "".join(p["text"] for p in content)
    if content is None:
        return ""
    raise FrontError("message content is not text")


def _list(value: Any, field: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise FrontError(f"{field} is not a list")
    return value


def _args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw or "{}")
    except (TypeError, ValueError):
        raise FrontError("tool call arguments are not JSON") from None
    if not isinstance(v, dict):
        raise FrontError("tool call arguments are not an object")
    return v


def to_messages(raw: dict, ids: dict[str, str] | None = None) -> dict:
    """A chat-completions request body as the Messages request the engine reads."""
    if not isinstance(raw, dict):
        raise FrontError("request body is not an object")
    items = raw.get("messages")
    if not isinstance(items, list) or not items:
        raise FrontError("messages: a non-empty list is required")
    system: list[str] = []
    messages: list[dict] = []

    def add(role: str, block: dict) -> None:
        if messages and messages[-1]["role"] == role and (
            role == "assistant" or messages[-1]["content"][-1]["type"] == "tool_result"
        ):
            messages[-1]["content"].append(block)
        else:
            messages.append({"role": role, "content": [block]})

    for m in items:
        if not isinstance(m, dict):
            raise FrontError("a message is not an object")
        role = m.get("role")
        if role in ("system", "developer"):
            text = _text(m.get("content"))
            if not messages:
                if text:
                    system.append(text)
            elif text:
                # A later instruction message (Pi sends none on this route,
                # whose provider has no mid-conversation system messages).
                raise FrontError("a system message after the conversation began")
        elif role == "user":
            text = _text(m.get("content"))
            messages.append({"role": "user", "content": [{"type": "text", "text": text}]})
        elif role == "assistant":
            text = _text(m.get("content"))
            if text:
                add("assistant", {"type": "text", "text": text})
            for tc in _list(m.get("tool_calls"), "tool_calls"):
                fn = tc.get("function") if isinstance(tc, dict) else None
                if not isinstance(fn, dict) or tc.get("type", "function") != "function" or not isinstance(fn.get("name"), str):
                    raise FrontError("a tool call this front did not make")
                add("assistant", {"type": "tool_use", "id": tool_use_id(tc.get("id"), ids), "name": fn["name"], "input": _args(fn.get("arguments"))})
        elif role == "tool":
            add("user", {"type": "tool_result", "tool_use_id": tool_use_id(m.get("tool_call_id"), ids), "content": _text(m.get("content")), "is_error": False})
        else:
            raise FrontError(f"unknown message role {role!r}")
    if not messages:
        raise FrontError("no conversation in messages")
    tools = []
    for t in _list(raw.get("tools"), "tools"):
        fn = t.get("function") if isinstance(t, dict) else None
        if not isinstance(fn, dict) or t.get("type") != "function" or not isinstance(fn.get("name"), str):
            raise FrontError("a tool that is not a function")
        tools.append({"name": fn["name"], "description": fn.get("description") or "", "input_schema": fn.get("parameters") or {"type": "object", "properties": {}}})
    max_tokens = raw.get("max_completion_tokens", raw.get("max_tokens", 32000))
    stream = raw.get("stream", False)
    if type(max_tokens) is not int or max_tokens <= 0:
        raise FrontError("the token limit is not a positive integer")
    if not isinstance(stream, bool):
        raise FrontError("stream is not a boolean")
    return {"model": raw.get("model"), "max_tokens": max_tokens, "stream": stream,
            "system": "\n\n".join(system), "tools": tools, "messages": messages}


def _usage(u: Any) -> dict:
    prompt = u.input_tokens + u.cache_creation_input_tokens + u.cache_read_input_tokens
    return {"prompt_tokens": prompt, "completion_tokens": u.output_tokens, "total_tokens": prompt + u.output_tokens,
            "prompt_tokens_details": {"cached_tokens": u.cache_read_input_tokens}, "completion_tokens_details": {"reasoning_tokens": 0}}


def chunks(model: str, blocks: list[dict], stop_reason: str, usage: Any, ids: dict[str, str] | None = None) -> list[dict]:
    """The engine's reply as chat-completions stream chunks, the usage chunk last."""
    cid, created = "chatcmpl-" + secrets.token_hex(12), int(time.time())

    def chunk(delta: dict | None, finish: str | None = None) -> dict:
        choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
        return {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model, "choices": choices}

    out = [chunk({"role": "assistant", "content": ""})]
    calls = 0
    for b in blocks:
        if b["type"] == "text" and b.get("text"):
            out.append(chunk({"content": b["text"]}))
        elif b["type"] == "tool_use":
            out.append(chunk({"tool_calls": [{"index": calls, "id": call_id(b["id"], ids), "type": "function",
                                              "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}]}))
            calls += 1
    finish = "tool_calls" if calls else ("length" if stop_reason == "max_tokens" else "stop")
    out.append(chunk({}, finish))
    last = chunk(None)
    last["usage"] = _usage(usage)
    out.append(last)
    return out


def body(model: str, blocks: list[dict], stop_reason: str, usage: Any, ids: dict[str, str] | None = None) -> dict:
    """The same reply as one non-streamed chat completion."""
    calls = [{"id": call_id(b["id"], ids), "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
             for b in blocks if b["type"] == "tool_use"]
    text = "".join(b.get("text", "") for b in blocks if b["type"] == "text")
    msg: dict = {"role": "assistant", "content": text or None}
    if calls:
        msg["tool_calls"] = calls
    finish = "tool_calls" if calls else ("length" if stop_reason == "max_tokens" else "stop")
    return {"id": "chatcmpl-" + secrets.token_hex(12), "object": "chat.completion", "created": int(time.time()), "model": model,
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}], "usage": _usage(usage)}


def encode(data: dict | None) -> bytes:
    """One server-sent event; None is the stream's `[DONE]`."""
    return b"data: [DONE]\n\n" if data is None else ("data: " + json.dumps(data, ensure_ascii=False) + "\n\n").encode()


__all__ = ["PATH", "body", "chunks", "encode", "to_messages"]

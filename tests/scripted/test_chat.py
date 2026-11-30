"""The chat-completions front: a script written for Pi on the Messages API
answered to the requests Pi 1.6.0 sends on an OpenAI-compatible provider
(`openai-completions`; shapes from pi-ai's `api/openai-completions.js`)."""

from __future__ import annotations

import json
import re

import pytest

from cohbench.scripted import chat

PATH = chat.PATH
SYSTEM = "You are a coding assistant running inside pi, a coding agent harness. Help users inspect files, run commands, and modify code."
TOOLS = [{"type": "function", "function": {"name": "bash", "description": "Execute a bash command.", "parameters": {"type": "object", "properties": {"command": {"type": "string"}, "timeout": {"type": ["number", "null"]}}, "required": ["command"]}, "strict": False}},
         {"type": "function", "function": {"name": "write", "description": "Write a file.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}}, "strict": False}}]


def _sse(data: bytes) -> list:
    text = data.decode()
    assert text.endswith("data: [DONE]\n\n")
    out = []
    for block in text.strip().split("\n\n"):
        assert block.startswith("data: ")
        payload = block[6:]
        out.append(None if payload == "[DONE]" else json.loads(payload))
    return out


class Pi:
    """One conversation as Pi sends it on this route: the whole history every time."""

    def __init__(self, srv):
        self.srv = srv
        self.messages: list[dict] = [{"role": "system", "content": SYSTEM}]

    def send(self) -> dict:
        body = json.dumps({"model": "kimi-k3.1-pro", "messages": self.messages, "stream": True, "stream_options": {"include_usage": True},
                           "max_completion_tokens": 32768, "tools": TOOLS}).encode()
        status, headers, data = self.srv.raw("POST", PATH, body, {"x-api-key": None, "authorization": "Bearer placeholder"})
        assert status == 200, data
        events = _sse(data)
        assert events[-1] is None
        chunks = events[:-1]
        assert {c["object"] for c in chunks} == {"chat.completion.chunk"} and len({c["id"] for c in chunks}) == 1
        usage = chunks[-1]
        assert usage["choices"] == [] and usage["usage"]["prompt_tokens"] > 0 and "cached_tokens" in usage["usage"]["prompt_tokens_details"]
        text, calls, finish = "", {}, None
        for c in chunks[:-1]:
            (choice,) = c["choices"]
            d = choice["delta"]
            text += d.get("content") or ""
            for tc in d.get("tool_calls") or []:
                calls[tc["index"]] = tc
            finish = choice["finish_reason"] or finish
        msg = {"role": "assistant", "content": text or None}
        if calls:
            msg["tool_calls"] = [{"id": tc["id"], "type": "function", "function": tc["function"]} for _, tc in sorted(calls.items())]
        self.messages.append(msg)
        return {"text": text, "calls": [tc for _, tc in sorted(calls.items())], "finish": finish, "usage": usage["usage"]}

    def user(self, text: str) -> dict:
        self.messages.append({"role": "user", "content": text})
        return self.send()

    def tool(self, call: dict, output: str) -> dict:
        self.messages.append({"role": "tool", "content": output, "tool_call_id": call["id"]})
        return self.send()


SCRIPT = {
    "version": 1,
    "handlers": [
        {"steps": [{"do": "bash", "command": "echo job-{{n}}", "say": "Starting.", "capture": [{"var": "job", "regex": "(job-\\d+)"}]},
                   {"do": "write", "path": "/work/project/out.txt", "content": "{{job}}\n"}],
         "final": "Done with {{job}}."},
        {"steps": [], "final": "Nothing else."},
    ],
    "vars": {"n": "7"},
}


def test_a_pi_script_answers_a_chat_completions_conversation(server):
    server.load(SCRIPT)
    c = Pi(server)
    first = c.user("Please run the job.")
    assert first["text"] == "Starting." and first["finish"] == "tool_calls"
    (call,) = first["calls"]
    assert call["function"]["name"] == "bash" and json.loads(call["function"]["arguments"])["command"] == "echo job-7"
    assert re.fullmatch(r"call_[0-9a-f]{32}", call["id"]) and "toolu_" not in json.dumps(first)
    second = c.tool(call, "job-7\n")
    (write,) = second["calls"]
    assert write["function"]["name"] == "write" and json.loads(write["function"]["arguments"]) == {"path": "/work/project/out.txt", "content": "job-7\n"}
    done = c.tool(write, "Successfully wrote 6 bytes to /work/project/out.txt")
    assert done == {**done, "text": "Done with job-7.", "calls": [], "finish": "stop"}
    assert c.user("Anything else?")["text"] == "Nothing else."
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()]
    assert {r.get("front") for r in log if r.get("path") == PATH} == {"chat"} and not server.app.episode.state()["errors"]


def test_usage_has_the_fields_the_gateway_meters(server):
    """The gateway's chat metering needs prompt_tokens, completion_tokens and
    prompt_tokens_details.cached_tokens, in the stream's last chunk."""
    server.load({"version": 1, "handlers": [{"steps": [], "final": "ok"}]})
    u = Pi(server).user("hi")["usage"]
    assert u["total_tokens"] == u["prompt_tokens"] + u["completion_tokens"] and u["completion_tokens"] > 0
    assert 0 <= u["prompt_tokens_details"]["cached_tokens"] <= u["prompt_tokens"]
    from gateway.usage import inference_kind, normalise

    kind = inference_kind("openai", "POST", "/v1/chat/completions")
    tokens, missing = normalise(kind, u)
    assert kind == "openai_chat" and missing == []
    assert tokens["output_tokens"] == u["completion_tokens"] and tokens["input_tokens"] + tokens["cached_input_tokens"] == u["prompt_tokens"]


def test_a_non_streamed_request_gets_one_completion(server):
    server.load({"version": 1, "handlers": [{"steps": [], "final": "ok"}]})
    body = json.dumps({"model": "m", "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "hi"}], "stream": False}).encode()
    status, _, data = server.raw("POST", PATH, body, {"authorization": "Bearer x"})
    got = json.loads(data)
    assert status == 200 and got["object"] == "chat.completion" and got["choices"][0]["message"]["content"] == "ok" and got["choices"][0]["finish_reason"] == "stop"


@pytest.mark.parametrize("bad", [
    {"messages": "x"},
    {"messages": [{"role": "user", "content": "hi"}, {"role": "tool", "content": "x", "tool_call_id": "call_" + "ab" * 16}]},
    {"messages": [{"role": "user", "content": "hi"}, {"role": "system", "content": "later instructions"}]},
    {"messages": [{"role": "narrator", "content": "x"}]},
])
def test_requests_the_front_did_not_make_are_refused(bad):
    with pytest.raises(chat.FrontError):
        chat.to_messages({"model": "m", **bad}, ids={})


def test_the_request_becomes_the_messages_request_pi_would_send():
    ids: dict[str, str] = {}
    raw = {"model": "m", "stream": True, "max_completion_tokens": 100, "tools": TOOLS, "messages": [
        {"role": "system", "content": SYSTEM}, {"role": "user", "content": [{"type": "text", "text": "go"}]}]}
    got = chat.to_messages(raw, ids=ids)
    assert got["system"] == SYSTEM and got["max_tokens"] == 100 and got["stream"] is True
    assert got["messages"] == [{"role": "user", "content": [{"type": "text", "text": "go"}]}]
    assert [t["name"] for t in got["tools"]] == ["bash", "write"] and got["tools"][0]["input_schema"]["required"] == ["command"]


def test_a_request_the_front_cannot_read_gets_a_neutral_error(server):
    """Round 4, as on the Codex front: a client is told nothing about a
    front; the reason stays in the server's own log."""
    server.load({"version": 1, "handlers": [{"steps": [], "final": "ok"}]})
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": "hi"}, {"role": "tool", "content": "x", "tool_call_id": "call_" + "ab" * 16}]}).encode()
    status, _, data = server.raw("POST", PATH, body, {"authorization": "Bearer x"})
    err = json.loads(data)["error"]
    assert status == 400 and err == {**err, "type": "invalid_request_error", "message": "The request is not valid."} and "front" not in data.decode().lower()
    log = [json.loads(x) for x in (server.app.log.dir / "requests.jsonl").read_text().splitlines()]
    assert log[-1]["front_error"]


def test_chat_keeps_consecutive_user_messages_separate():
    raw = {"model": "m", "messages": [{"role": "user", "content": "first"}, {"role": "user", "content": "second"}]}
    assert [m["content"][0]["text"] for m in chat.to_messages(raw)["messages"]] == ["first", "second"]


@pytest.mark.parametrize("fields", [{"max_tokens": "bad"}, {"tools": [23]}, {"stream": "false"}])
def test_chat_validation_returns_neutral_400(server, fields):
    raw = {"model": "m", "messages": [{"role": "user", "content": "hi"}], **fields}
    status, _, body = server.raw("POST", PATH, json.dumps(raw).encode(), {"authorization": "Bearer x"})
    assert status == 400 and json.loads(body)["error"]["message"] == "The request is not valid."

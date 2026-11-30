"""Replies in the shape of Anthropic's Messages API, for `wire.Recorder`.

`message(choice)` is a finished answer: a thinking block with empty text and
a signature, then one text block holding `{"choice": ...}`, `stop_reason`
`end_turn` and the usage fields the API reports, thinking tokens included.
Keyword arguments replace any top-level field.
"""

from __future__ import annotations

import json
from typing import Any

MODEL = "claude-haiku-5-5"


def message(choice: str | None = "B", **changes: Any) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"}]
    if choice is not None:
        content.append({"type": "text", "text": json.dumps({"choice": choice})})
    doc: dict[str, Any] = {
        "model": MODEL, "id": "msg_test", "type": "message", "role": "assistant", "content": content,
        "stop_reason": "end_turn", "stop_sequence": None, "stop_details": None,
        "usage": {"input_tokens": 120, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 30,
                  "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0},
                  "output_tokens": 57, "output_tokens_details": {"thinking_tokens": 46},
                  "service_tier": "standard", "inference_geo": "global", "speed": "standard"},
    }
    doc.update(changes)
    return doc


def error(kind: str, text: str = "boom") -> dict[str, Any]:
    return {"type": "error", "error": {"type": kind, "message": text}, "request_id": "req_test"}


def replies(*items):
    """A `Recorder` reply that answers the n-th request with the n-th item
    (`(status, headers, doc)`, or a doc for a 200), repeating the last one."""

    def reply(n, head, body):
        item = items[min(n, len(items) - 1)]
        if isinstance(item, tuple):
            status, headers, doc = item
        else:
            status, headers, doc = 200, {}, item
        if callable(doc):
            doc = doc(head, body)
        return status, headers, doc if isinstance(doc, bytes) else json.dumps(doc).encode()

    return reply

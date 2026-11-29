"""Whether a request blocks the agent: one definition (round neon, M1 and M2).

A question T3 answers with a message returns to the agent at once (Codex's
`request_user_input_async`): it does not block, and it is a message the agent
sent the user, in every respect. T3 says so in two places: the projection's
runtime request has `responseCapability` `message`, and the shell row's
`pendingRuntimeRequest` has `blocking: false` (seen on 2026-11-24, and that
request stays pending after later user messages, probes and resets). Every
test of a pending request, of idleness and of what a question is goes
through here.
"""

from __future__ import annotations

from typing import Any


def returns_at_once(request: dict[str, Any] | None) -> bool:
    """A request (a projection's runtime request or a shell row's pending
    request) that does not block the agent."""
    if not isinstance(request, dict):
        return False
    if request.get("blocking") is False:
        return True
    return ((request.get("responseCapability") or {}).get("type")) == "message"


def blocks(request: dict[str, Any] | None) -> bool:
    """A pending request the agent waits on: anything T3 holds as pending
    that does not return at once."""
    return isinstance(request, dict) and not returns_at_once(request)


def prompts_of(item: dict[str, Any]) -> list[dict[str, Any]]:
    """A question item's prompts as the trajectory holds them."""
    out = []
    for x in item.get("questions") or []:
        h = x.get("header")
        out.append({"header": h if isinstance(h, str) else None, "text": x.get("question") or "",
                    "options": [{"label": o["label"], "description": o.get("description") if isinstance(o.get("description"), str) else None}
                                for o in x.get("options") or [] if isinstance(o, dict) and isinstance(o.get("label"), str)],
                    "multi_select": bool(x.get("multiSelect"))})
    return out


def render_prompts(prompts: list[dict[str, Any]]) -> str:
    """The text a user is shown for a question: header, question, one line per
    option with its description when it differs from the label."""
    blocks_ = []
    for p in prompts:
        lines = ([p["header"]] if p.get("header") else []) + [p["text"] + (" (choose one or more)" if p.get("multi_select") else "")]
        for o in p["options"]:
            d = o.get("description")
            lines.append(f"- {o['label']}" + (f": {d}" if d and d != o["label"] else ""))
        blocks_.append("\n".join(lines))
    return "\n\n".join(blocks_)


def asked_text(item: dict[str, Any]) -> str:
    """What a question that returns at once says to the user, as a message
    does (round neon, M2): its header, questions and options, rendered as a
    blocking question's are (round 5, 2.8: the user sees the header either
    way). The driver reports this text and the trajectory holds it, so the
    runner judges what the scorer reads."""
    return render_prompts(prompts_of(item))


__all__ = ["asked_text", "blocks", "prompts_of", "render_prompts", "returns_at_once"]

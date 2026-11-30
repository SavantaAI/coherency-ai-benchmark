"""The one rule for a run's closing output (round 3).

The driver applies it at a hand-back to say which item the user reads when
the agent stops, and the normaliser applies it to mark the turn's final
message, so the two never pick different items.

A run's closing output is its last assistant message, only when the run
completed and no tool call, question, secret request or subagent start
follows it in the run. "Follows" is the order the trajectory gives the
run's events: by the item's start time (`startedAt`, else `updatedAt`), then
T3's position (`ordinal`, an absent one last), so the final message the
driver names is the one the trajectory's own order makes final.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

# T3 item types that are a tool call of the agent's (a subagent start among them).
TOOL_TYPES = ("command_execution", "dynamic_tool", "mcp_tool_call", "file_change", "file_read", "file_search", "web_search", "subagent")
# What, after an assistant message, keeps it from closing the run.
FOLLOWING = frozenset(TOOL_TYPES) | {"user_input_request", "secret_request"}


def _order(item: dict[str, Any]) -> tuple:
    t = item.get("startedAt") or item.get("updatedAt")
    when = datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() if isinstance(t, str) and t else float("inf")
    return (when, item.get("ordinal") is None, item.get("ordinal") or 0)


def closing_item(items: list[dict[str, Any]], run: dict[str, Any] | None) -> dict[str, Any] | None:
    """The item of `run`'s closing output among `items` (any thread's items;
    only the run's own count), or None."""
    if run is None or run.get("status") != "completed":
        return None
    own = [i for i in items if i.get("runId") == run["id"] and (i["type"] == "assistant_message" or i["type"] in FOLLOWING)]
    own.sort(key=_order)
    return own[-1] if own and own[-1]["type"] == "assistant_message" else None


__all__ = ["FOLLOWING", "TOOL_TYPES", "closing_item"]

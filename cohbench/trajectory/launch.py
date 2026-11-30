"""What launched a run (round 4): the one test the driver and the
normaliser use for a run T3 started on its own.

A run is launched by the client when its launching message (`userMessageId`)
is one the client sent: one of `sent_ids` (the driver passes the messages it
sent) or a message T3 records as the user's (`createdBy` user). It is
launched by a delegated child's completion when that message is T3's
completion notice (`delegatedCompletion`). Any other run T3 started on its
own, such as its wake when a background command ends. The test reads the
launching message only, never the items the run holds since, so a steer
that arrives later in the run does not hide it.
"""

from __future__ import annotations

from typing import Any, Iterable


def started_on_its_own(run: dict[str, Any], messages: dict[str, dict[str, Any]], sent_ids: Iterable[str] = ()) -> bool:
    mid = run.get("userMessageId")
    if mid is not None and mid in set(sent_ids):
        return False
    msg = messages.get(mid) if mid else None
    if msg is None:
        return True
    return not (msg.get("createdBy") in (None, "user") or msg.get("delegatedCompletion"))


__all__ = ["started_on_its_own"]

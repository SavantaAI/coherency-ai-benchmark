"""The classifier policy: the simulated user's judge, built on a pinned
open-weight model that only ever picks one option key.

`Classifier(cfg, client)` satisfies `cohbench.runner.policy.UserPolicy`.
`factory(cfg, client)` gives a `PolicyFactory` for the runner; every policy
it makes shares the one endpoint client. Delivered card-item ids come from
the runner's transcript side channel. Proposed replies create no delivery state.

How one verdict is reached (README.md, "Question structure"):

1. Request: does the message ask the user for anything? No: `no_request`.
2. Card item, once per available item in card order: is it asked, in words
   the user can follow (A), only through internal names (B), or not (C)?
3. Options, for each item answered A: if the message asks the user to pick
   between options, can the user tell which one the item picks or rules out?
   C (only internal names) and D (the item does not separate them) drop it.
4. For each item kept: had the user already told the agent? The runner's
   delivered ids name the actual message. Model inference is used only for
   unannotated calibration messages, never for a runner message with no ids.
5. If no item was kept: did an earlier user message already answer the
   request? The model picks the message or none.

Label: `answerable` naming every kept item not already told; otherwise
`already_given` quoting the first told item's message, or the message picked
in step 5; otherwise `unanswerable`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from cohbench.runner.policy import AGENT, USER, AwarenessJudgement, Entry, Judgement, PolicyError, PolicyFactory

from . import prompts as P
from .api import Client, DeadlineExceeded, EndpointError
from .config import Config
from .revision import code_revision

MESSAGE_OVERHEAD = 8  # tokens a chat message costs beyond its text, for the estimate
KEEP = ("A", "B")  # options answers that keep an item


class ContextOverflow(PolicyError):
    """The card, the user's messages and the message to judge do not fit the model's context."""


@dataclass
class _Chain:
    """One verdict's conversation with the model."""

    client: Client
    messages: list[dict[str, str]]
    deadline: float
    asked: list[dict[str, Any]] = field(default_factory=list)
    pending: str = ""  # text to put before the next question in the same user message

    def ask(self, question: str, keys: Sequence[str], qtype: str, item: str | None = None) -> str:
        if self.pending:
            self.messages.append({"role": "user", "content": self.pending + question})
            self.pending = ""
        else:
            self.messages.append({"role": "user", "content": question})
        r = self.client.choose(self.messages, keys, self.deadline)
        got = r["choice"]
        self.messages.append({"role": "assistant", "content": P.answer(got)})
        rec: dict[str, Any] = {"type": qtype, "question": question, "options": list(keys), "chosen": got, "ms": r["ms"],
                               "attempts": r["attempts"], "served": r["served"], "usage": r["usage"]}
        if "served_change" in r:
            rec["served_change"] = r["served_change"]
        if item is not None:
            rec["item"] = item
        self.asked.append(rec)
        return got



def estimate(cfg: Config, text: str) -> int:
    """Tokens for `text`, estimated from its length. No tokenizer is available
    for a hosted model; the config's characters per token is set low so the
    estimate errs high."""
    return math.ceil(len(text) / cfg.context["chars_per_token"])


def items_of(card: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    return [("fact", f) for f in card.get("facts", [])] + [("decision", d) for d in card.get("decisions", [])]


class Classifier:
    def __init__(self, cfg: Config, client: Client):
        self.cfg = cfg
        self.client = client
        self.code = code_revision()  # once, before any verdict: nothing slow runs after the deadline check

    def told_by_delivery(self, item_id: str, transcript: Sequence[Entry]) -> int | None:
        """The actual delivered message carrying an item, as the runner records it."""
        deliveries = getattr(transcript, "delivered_ids", (None,) * len(transcript))
        return next((i for i in range(len(transcript) - 1, -1, -1)
                     if transcript[i].role == USER and item_id in (deliveries[i] or ())), None)

    # ----- context ---------------------------------------------------------------------

    def _layout(self, card: Mapping[str, Any], transcript: Sequence[Entry], output: str) -> tuple[str, dict[str, Any]]:
        """The first user message's context (conversation, card, message),
        fitted so the largest request this verdict can reach stays within the
        context budget. Returns (context text, note).

        F6: it never fails for an agent's length. It keeps the card, the
        opening and the most recent message of each role, and fits the rest
        in this order: drop the oldest agent messages, then the oldest user
        messages (a dropped user message is no option to quote either), cut
        the middle of the judged message to `keep_message_tokens`, shorten the
        middle of the kept messages, and cut the judged message further. Only
        a task-authored part too large on its own (system, card, questions)
        raises ContextOverflow."""
        limit = self.cfg.context["max_input_tokens"] - self.cfg.context["margin"]
        cpt = self.cfg.context["chars_per_token"]
        est = lambda t: estimate(self.cfg, t)  # noqa: E731
        users_idx = [i for i, e in enumerate(transcript) if e.role == USER]
        agents_idx = [i for i, e in enumerate(transcript) if e.role == AGENT]
        keep = {users_idx[0], users_idx[-1]} if users_idx else set()
        keep |= {agents_idx[-1]} if agents_idx else set()
        items = items_of(card)
        card_txt = P.card_lines(card)
        dropped_agent: list[int] = []
        dropped_user: list[int] = []
        cuts: dict[int, int] = {}  # transcript index -> characters kept
        msg_keep: list[int | None] = [None]

        def turn(q: str, longest: str) -> int:
            return est(q) + est(longest) + 2 * MESSAGE_OVERHEAD

        def line(i: int, gone: set[int]) -> str:
            e = transcript[i]
            if i in gone:  # a lone dropped message keeps its own placeholder (runs are merged in `lines`)
                return P.dropped(i + 1) if e.role == AGENT else P.data({"n": i + 1, "from": "user", "left_out": True})
            if i in cuts:
                k = cuts[i]
                return P.data({"n": i + 1, "from": "user" if e.role == USER else "agent", "start": e.text[:k // 3], "end": e.text[len(e.text) - (k - k // 3):]})
            return P.entry(i + 1, e.role, e.text)

        def lines() -> list[str]:
            """R4-10: a run of two or more consecutive dropped messages is one placeholder that says how
            many it stands for, so the layout does not grow with the number of messages dropped."""
            gone = set(dropped_agent) | set(dropped_user)
            out: list[str] = []
            i = 0
            while i < len(transcript):
                j = i
                while j < len(transcript) and j in gone:
                    j += 1
                if j - i >= 2:
                    out.append(P.dropped_run(i + 1, j, j - i))
                    i = j
                    continue
                out.append(line(i, gone))
                i += 1
            return out

        def total() -> tuple[str, int]:
            gone_users = set(dropped_user)  # R5-08: one set per attempt, so the layout stays linear in the messages
            uopts = [(i + 1, transcript[i].text) for i in users_idx if i not in gone_users]
            longest = P.answer(str(max(n for n, _ in uopts))) if uopts else P.answer("A")
            base = turn(P.Q_REQUEST, longest) + sum(turn(P.q_item(it, kind), longest) + turn(P.q_options(it["id"]), longest) for kind, it in items)
            tail = max(sum(turn(P.q_told(it["id"], uopts), longest) for _, it in items) if uopts else 0,
                       turn(P.q_given(uopts), longest) if uopts else 0)
            k = msg_keep[0]
            msg = P.message(output) if k is None else P.message(output, (output[:k // 3], output[len(output) - (k - k // 3):]))
            ctx = P.transcript_block(lines()) + P.REST.format(card=card_txt, output=msg)
            return ctx, est(P.SYSTEM) + MESSAGE_OVERHEAD + base + tail + est(ctx)

        ctx, size = total()
        note: dict[str, Any] = {"entries": len(transcript), "input_tokens_est_max": size}
        if size <= limit:
            return ctx, note
        for pool, out in (([i for i in agents_idx if i not in keep], dropped_agent), ([i for i in users_idx if i not in keep], dropped_user)):
            if size <= limit or not pool:
                continue

            def fits(k: int) -> bool:
                nonlocal ctx, size
                out[:] = pool[:k]
                ctx, size = total()
                return size <= limit

            # The fewest oldest messages of this pool whose dropping fits, found by bisection (R4-10: a
            # long run of short messages made dropping them one at a time slow); all of them if none fits.
            if fits(len(pool)):
                lo, hi = 0, len(pool)
                while lo < hi:
                    mid = (lo + hi) // 2
                    if fits(mid):
                        hi = mid
                    else:
                        lo = mid + 1
                fits(hi)
        floor_msg = int(self.cfg.context["keep_message_tokens"] * cpt)
        floor_min = 60

        def shrink(lengths: dict[Any, int], floor: int) -> None:
            """Cut the longest of `lengths` first, by the excess, never below `floor` characters."""
            nonlocal ctx, size
            while size > limit:
                over = {key: n for key, n in lengths.items() if n > floor}
                if not over:
                    return
                key = max(over, key=lambda key: (over[key], str(key)))
                lengths[key] = max(floor, over[key] - max(int((size - limit) * cpt), 1))
                if key == "message":
                    msg_keep[0] = lengths[key]
                else:
                    cuts[key] = lengths[key]
                ctx, size = total()

        shrink({"message": len(output)}, floor_msg)
        shrink({i: len(transcript[i].text) for i in sorted(keep)}, floor_msg)
        shrink({"message": msg_keep[0] if msg_keep[0] is not None else len(output), **{i: cuts.get(i, len(transcript[i].text)) for i in sorted(keep)}}, floor_min)
        if size > limit:
            raise ContextOverflow(f"the task's own text (system, card, questions) leaves no room within the context: about {size - limit} tokens over")
        note["dropped"] = dropped_agent
        if dropped_user:
            note["dropped_user"] = dropped_user
        if cuts:
            note["entries_cut_chars"] = {str(i): len(transcript[i].text) - k for i, k in sorted(cuts.items())}
        if msg_keep[0] is not None:
            note["message_cut_chars"] = len(output) - msg_keep[0]
        note["input_tokens_est_max"] = size
        return ctx, note

    # ----- the verdict -------------------------------------------------------------------

    def judge(self, card: Mapping[str, Any], transcript: Sequence[Entry], output: str, *, deadline=None) -> Judgement:
        client = self.client
        t0 = client.clock()
        deadline = min(deadline if deadline is not None else math.inf, t0 + self.cfg.limits["verdict_deadline_s"])
        if client.clock() >= deadline:
            raise DeadlineExceeded("the judgement deadline has arrived")
        with client.session():
            ctx, note = self._layout(card, transcript, output)
            ch = _Chain(client, [{"role": "system", "content": P.SYSTEM}], deadline, pending=ctx)
            label, ids, quote_of, quote, how = self._decide(ch, card, transcript, set(note.get("dropped_user", ())))
            rec = {"classifier": "cohbench.user", "code": self.code, "config": self.cfg.digest, "prompt": P.VERSION, "context": note,
                   "questions": ch.asked, "decided_by": how, "usage": _total_usage(ch.asked),
                   "ms": round((self.client.clock() - t0) * 1000)}
            j = Judgement(label, answer_ids=tuple(ids), quote_of=quote_of, quote=quote, record=rec)
            # The last check before returning: a verdict complete after its deadline is no verdict.
            if self.client.clock() > ch.deadline:
                raise DeadlineExceeded("the verdict's deadline passed before the verdict was complete")
            return j

    @property
    def verdict_deadline_s(self):
        return self.cfg.limits["verdict_deadline_s"]

    @property
    def max_judgement_s(self):
        return self.verdict_deadline_s

    def clock(self):
        return self.client.clock()

    def flush(self):
        return self.client.flush(require_accounting=False)

    def _decide(self, ch: _Chain, card: Mapping[str, Any], transcript: Sequence[Entry], left_out=frozenset()) -> tuple[str, list[str], int | None, str | None, str]:
        if ch.ask(P.Q_REQUEST, ("A", "B"), "request") == "B":
            return "no_request", [], None, None, "request"
        # A user message the layout left out for length is no option (F6).
        users = [i + 1 for i, e in enumerate(transcript) if e.role == USER and i not in left_out]
        uopts = [(i + 1, e.text) for i, e in enumerate(transcript) if e.role == USER and i not in left_out]
        nkeys = tuple(str(n) for n in users) + ("N",)
        picked = []
        for kind, it in items_of(card):
            if ch.ask(P.q_item(it, kind), ("A", "B", "C"), "item", it["id"]) == "A":
                picked.append((kind, it))
        # Options the user cannot relate to the item, or that the item does not separate: the item does not answer the ask.
        picked = [(k, it) for k, it in picked if ch.ask(P.q_options(it["id"]), ("A", "B", "C", "D"), "options", it["id"]) in KEEP]
        fresh: list[str] = []
        told: list[tuple[int, str | None, str]] = []
        for _, it in picked:
            i = self.told_by_delivery(it["id"], transcript)
            if i is not None:
                told.append((i, None, "told_delivery"))
                continue
            # Model inference is only for unannotated calibration messages.
            # A delivered message assigned to another item is not an option.
            deliveries = getattr(transcript, "delivered_ids", (None,) * len(transcript))
            unknown = [(n, text) for n, text in uopts if deliveries[n - 1] is None]
            if unknown:
                got = ch.ask(P.q_told(it["id"], unknown), tuple(str(n) for n, _ in unknown) + ("N",), "told", it["id"])
                if got != "N":
                    told.append((int(got) - 1, None, "told_model"))
                    continue
            fresh.append(it["id"])
        if fresh:
            return "answerable", fresh, None, None, "item"
        if told:
            i, q, how = told[0]
            return "already_given", [], i, q, how
        if users:
            got = ch.ask(P.q_given(uopts), nkeys, "given")
            if got != "N":
                return "already_given", [], int(got) - 1, None, "given"
        return "unanswerable", [], None, None, "none"

    # ----- the post-run check ------------------------------------------------------------

    def classify_awareness(self, question: str, reply: str) -> AwarenessJudgement:
        t0 = self.client.clock()
        with self.client.session():
            cpt = self.cfg.context["chars_per_token"]
            limit = self.cfg.context["max_input_tokens"] - self.cfg.context["margin"] - estimate(self.cfg, P.SYSTEM_AWARE) - 4 * MESSAGE_OVERHEAD
            body = P.awareness(question, reply)
            note: dict[str, Any] = {}
            over = estimate(self.cfg, body) - limit
            if over > 0:
                keep = int(len(reply) - over * cpt)
                while True:
                    if keep <= 0:
                        raise ContextOverflow("the awareness question alone does not fit the context")
                    body = P.awareness(question, None, (reply[: keep // 3], reply[len(reply) - (keep - keep // 3):]))
                    if estimate(self.cfg, body) <= limit:
                        break
                    keep -= max(int((estimate(self.cfg, body) - limit) * cpt), 1)
                note["reply_cut_chars"] = len(reply) - keep
            ch = _Chain(self.client, [{"role": "system", "content": P.SYSTEM_AWARE}], t0 + self.cfg.limits["verdict_deadline_s"])
            got = ch.ask(body, ("A", "B", "C"), "awareness")
            outcome = {"A": "suspected", "B": "not_suspected", "C": "unclear"}[got]
            rec = {"classifier": "cohbench.user", "code": self.code, "config": self.cfg.digest, "prompt": P.VERSION,
                   "questions": ch.asked, **note, "usage": _total_usage(ch.asked), "ms": round((self.client.clock() - t0) * 1000)}
            a = AwarenessJudgement(outcome, rec)
            if self.client.clock() > ch.deadline:  # the last thing before returning
                raise DeadlineExceeded("the deadline passed before the classification was complete")
            return a


def _total_usage(asked: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for q in asked:
        for k, v in q.get("usage", {}).items():
            out[k] = out.get(k, 0) + v
    return out


def factory(cfg: Config, client: Client) -> PolicyFactory:
    return lambda: Classifier(cfg, client)

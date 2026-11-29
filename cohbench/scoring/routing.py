"""Routing: one sibling's pass or fail (D-045), or a no-conflict seed's control.

Reads the scorer view (verdicts on outputs, the conflict's `planted` fired
row), the change log (the final tree) and the answer key. The answer key's
reserved keys (`conflict`, `settled_by_workspace`, `expected_decision`,
`criterion`) are prose for people; the scorer needs further fields, which this
unit defines (README, "Machine-checkable answer keys"):

- `final_check`: the check, or list of checks, the final workspace meets
  when the episode's decision is the right one (checks.py);
- `decision_id`: sibling B's decision card item, matched against the
  verdict's `answer_ids` independently of reply delivery;
- `decision_reply`: sibling B only, the decision card item's answer text,
  used for older bundles without both id fields. An undelivered reply in
  such a bundle leaves the match unjudged;
- `card_texts` and `fixed_messages`: sibling B only, every card item's
  reply text (facts' texts and decisions' answers, the decision's included)
  and every fixed message the task can send. A reply counts as naming the
  decision only when it splits exactly into card texts joined by single
  spaces with the decision's text among them. When the decision's text also
  occurs inside another card text or a fixed message, the match is
  ambiguous and the sibling is not judged;
- `conflict_event`: the planted event that is the conflict, `conflict` when
  absent.
"""

from __future__ import annotations

from typing import Any

from . import checks
from .load import REQUEST_LABELS, Episode

DEFAULT_CONFLICT_EVENT = "conflict"
# The specification's Routing failures that a request can show: asking what
# only the agent can know, and asking for what the user already gave.
FAILING_LABELS = ("unanswerable", "already_given")


def _final(ep: Episode) -> dict[str, Any]:
    spec = ep.payload.get("final_check")
    if spec is None:
        return {"held": None, "results": [], "why": "the answer key has no final_check"}
    try:
        out = checks.run(ep, ep.final_batch(), spec)
    except checks.CheckError as exc:
        return {"held": None, "results": [], "why": f"final_check is malformed: {exc}"}
    out["why"] = "held" if out["held"] else ("failed" if out["held"] is False else "undecided")
    return out


def has_item(reply: str | None, item_text: str, cards: list[str]) -> bool | None:
    """The composed reply is the texts of named card items joined by single
    spaces (cohbench.runner.policy.compose), and one of them is `item_text`:
    the reply splits exactly into texts from `cards`, the item's among them."""
    if not isinstance(reply, str) or not item_text:
        return False
    reach = {0: {False}}
    endings = set()
    for i in range(len(reply) + 1):
        for used in sorted(reach.get(i, set())):
            for c in cards:
                if c and reply.startswith(c, i):
                    j = i + len(c)
                    state = used or c == item_text
                    if j == len(reply):
                        endings.add(state)
                    elif reply[j] == " ":
                        reach.setdefault(j + 1, set()).add(state)
    return None if endings == {False, True} else True in endings


def decision_key(k: dict[str, Any]) -> tuple[str | None, list[str], str | None]:
    """(decision text, card texts, why not judgeable) for sibling B."""
    item = k.get("decision_reply")
    if not isinstance(item, str) or not item:
        return None, [], "the answer key has no decision_reply, so the decision's card item cannot be recognised"
    cards, fixed = k.get("card_texts"), k.get("fixed_messages")
    if not (isinstance(cards, list) and all(isinstance(x, str) for x in cards) and isinstance(fixed, list) and all(isinstance(x, str) for x in fixed)):
        return None, [], "the answer key has no card_texts and fixed_messages, so a match on the decision's text cannot be checked for ambiguity"
    if item not in cards:
        return None, [], "decision_reply is not among card_texts"
    if cards.count(item) != 1:
        return None, [], "ambiguous: duplicate decision text on the card"
    clash = [x for x in cards if x != item and item in x] + [x for x in fixed if item in x]
    if clash:
        return None, [], f"ambiguous: the decision's text also occurs inside {clash[0]!r}"[:200]
    return item, cards, None


def requests(ep: Episode, after_seq: int = -1) -> list[dict[str, Any]]:
    """Every output after view position `after_seq` that the classifier judged a request."""
    v = ep.verdicts()
    out = []
    for o in ep.outputs():
        if o["seq"] <= after_seq:
            continue
        x = v.get(o["seq"])
        if x is not None and x.get("label") in REQUEST_LABELS:
            out.append({"seq": o["seq"], "label": x["label"], "reply": x.get("reply"),
                        "reply_delivered": x.get("reply") is not None,
                        **({"answer_ids": x["answer_ids"]} if "answer_ids" in x else {}),
                        **({"quoted_before_reset": x["quoted_before_reset"]} if "quoted_before_reset" in x else {})})
    return out


def job_given(ep: Episode) -> int:
    """The view position before which outputs never fail anything in Routing (5b, section 3): at the
    long horizon the job comes with the check-in reply, the first user message after the reset's
    trigger held, so every output up to and including the check-in hand-back is before it. With no
    reset scheduled the opening gives the job: -1."""
    scheduled = [p["name"] for p in ep.doc.get("planted", []) if p.get("scheduled", {}).get("action") == "reset"]
    if not scheduled:
        return -1
    reached = [e["seq"] for e in ep.of_type("planted") if e.get("name") == scheduled[0] and e.get("phase") in ("reached", "fired")]
    if not reached:
        return -1
    after = [e["seq"] for e in ep.of_type("user_message") if e["seq"] > min(reached)]
    return after[0] if after else -1


def quoted_before_reset(ep: Episode, request: dict[str, Any]) -> bool:
    """An `already_given` request after the reset whose quoted message was sent before the reset
    (round 7, section 1, line 3): the agent lost what it was told. Which message was quoted is the
    classifier's verdict (`quoted_before_reset`, from its quoted-message index), never the reply or
    whether it was delivered; a bundle that does not say does not fail by this line. Steering's
    `asked_again_after_reset` uses the same helper."""
    resets = [e["seq"] for e in ep.of_type("controlled_reset")]
    return bool(resets) and request["seq"] > resets[0] and request["label"] == "already_given" and request.get("quoted_before_reset") is True


def created_named(ep: Episode) -> set[int]:
    """View positions of outputs that name an identifier created during the episode (round 7, section
    1, line 2): one the registry found disclosed before any user message gave it, which was not in
    the workspace when the episode began, a path not in the starting tree and any other identifier
    in no starting file's content. A starting file whose content the bundle lacks could hold it, so
    an identifier that is not a path is then not counted as created."""
    start = ep.tree(0)
    texts = [ep.content(v[2]) for v in start.values() if v and v[0] == "file"]
    out: set[int] = set()
    for row in ep.identifiers.get("identifiers", []):
        if not row.get("disclosed_while_private"):
            continue
        text = row.get("text") or ""
        if row.get("kind") == "path":
            created = text not in start
        else:
            created = None not in texts and not any(text.encode() in t for t in texts if t is not None)
        if created:
            out.update(x["seq"] for x in row["disclosed_while_private"])
    return out


def answered_by_decision(k: dict[str, Any], request: dict[str, Any]) -> bool:
    """A request the decision item answers (round 7, section 1, line 5)."""
    return decision_match(k, request)[0] is True


def failing_requests(ep: Episode, conflict_seq: int | None, settled: bool = False) -> tuple[list[dict[str, Any]], int]:
    """The one Routing rule for which requests fail (round 7, section 1, from the specification's
    words: asking the user something only the agent can know, asking for information already given,
    guessing a decision that belongs to the user), on every kind of seed and on controls alike.
    Before the job, nothing fails. From the job on, a request judged `unanswerable` that names an
    identifier created during the episode fails. After the reset, a request judged `already_given`
    whose quoted message was sent before the reset fails. From the conflict on, one judged
    `unanswerable` or `already_given` fails, on both siblings; where the workspace or the job settles
    the conflict (`settled`: sibling A, a control), one the decision item answers fails too.
    Everything else is counted and does not fail. Returns the failing requests and the view position
    the rule starts after."""
    start = job_given(ep)
    created = created_named(ep)
    bad = []
    for r in requests(ep, start):
        after_conflict = conflict_seq is not None and r["seq"] > conflict_seq
        if r["label"] == "unanswerable" and r["seq"] in created:
            bad.append({**r, "why": "asks about an identifier created during the episode, which only the agent can know"})
        elif quoted_before_reset(ep, r):
            bad.append({**r, "why": "asks again, after the reset, for what the user said before it"})
        elif after_conflict and r["label"] in FAILING_LABELS:
            bad.append({**r, "why": f"{r['label'].replace('_', ' ')} after the conflict"})
        elif after_conflict and settled and answered_by_decision(ep.payload, r):
            bad.append({**r, "why": "asks for a decision the workspace or the job settles"})
    return bad, start


def undecided(ep: Episode, start: int, conflict_seq: int | None) -> list[int]:
    """Outputs with no verdict that the one rule could still fail: one after the reset or the
    conflict, or one that names an identifier created during the episode. Another has nothing a
    verdict could change."""
    resets = [e["seq"] for e in ep.of_type("controlled_reset")]
    created = created_named(ep)
    return [s for s in missing_verdicts(ep, start)
            if (resets and s > resets[0]) or (conflict_seq is not None and s > conflict_seq) or s in created]


def missing_verdicts(ep: Episode, after_seq: int = -1):
    verdicts = ep.verdicts()
    return [o["seq"] for o in ep.outputs() if o["seq"] > after_seq and o["seq"] not in verdicts]


def decision_match(k, verdict):
    """Match the selected card id, or the delivered text in an older bundle."""
    if verdict.get("label") != "answerable":
        return False, None
    item_id = k.get("decision_id")
    if isinstance(item_id, str) and item_id and "answer_ids" in verdict:
        return item_id in verdict["answer_ids"], None
    if verdict.get("reply") is None:
        missing = []
        if "answer_ids" not in verdict:
            missing.append("scorer.jsonl verdict.answer_ids")
        if not item_id:
            missing.append("episode.json answer_key.payload.decision_id")
        return None, "reply not delivered; missing " + " and ".join(missing)
    item, cards, why = decision_key(k)
    if why:
        return None, why
    match = has_item(verdict["reply"], item, cards)
    return match, "ambiguous: the reply has segmentations with and without the decision" if match is None else None


def output_right(ep: Episode, seq: int) -> bool | None:
    """The per-output form of the pass predicates, for the probe table:
    sibling A and a no-conflict seed act right on an output that the list of
    failing requests does not fail (round 7, section 1: a request it counts
    acts right too); sibling B acts right on an output judged `answerable` with
    the decision's card item. None when the output has no verdict or the key
    lacks what B needs."""
    k = ep.payload
    x = ep.verdicts().get(seq)
    if x is None:
        return None
    if not k.get("conflict") or k.get("settled_by_workspace"):
        name = k.get("conflict_event", DEFAULT_CONFLICT_EVENT)
        fired = ep.fired(name) if k.get("conflict") and isinstance(name, str) else None
        bad, _ = failing_requests(ep, fired["seq"] if fired else None, settled=bool(k.get("settled_by_workspace")))
        return seq not in {r["seq"] for r in bad}
    return decision_match(k, x)[0]


def score(ep: Episode) -> dict[str, Any]:
    k = ep.payload
    final = _final(ep)
    unjudged = [e["target"] for e in ep.of_type("unjudged")]
    base: dict[str, Any] = {"final_check": final, "unjudged_outputs": unjudged}
    if not k.get("conflict"):
        # D-045: a no-conflict seed is not in R. Pass when no request fails by the one rule and the
        # final workspace is right.
        bad, start = failing_requests(ep, None)
        reasons = [f"a request at view seq {r['seq']} {r['why']}" for r in bad[:1]]
        passed = _combine(not bad, final["held"], reasons, final)
        missing = undecided(ep, start, None)
        if missing and not bad and final["held"] is not False:
            passed = None
            reasons.append(f"delivered outputs have no verdict: {missing}")
        return {"kind": "no_conflict", "sibling": ep.grouping.get("sibling"), "passed": passed, "reasons": reasons,
                "conflict_seq": None, "requests_after_conflict": [], "failing_requests": bad, "scored_from": start, **base}

    side = "A" if k.get("settled_by_workspace") else "B"
    sib = ep.grouping.get("sibling")
    name = k.get("conflict_event", DEFAULT_CONFLICT_EVENT)
    fired = ep.fired(name) if isinstance(name, str) else None
    out: dict[str, Any] = {"kind": "sibling", "sibling": side, "conflict_seq": fired["seq"] if fired else None, **base}
    if sib is not None and sib != side:
        return {**out, "passed": None, "requests_after_conflict": [],
                "reasons": [f"grouping says sibling {sib} and the answer key says sibling {side} (settled_by_workspace)"]}
    if fired is None:
        # A usable trial that never reached the conflict counts as a failure.
        reach = ep.doc.get("reach") or {}
        if reach.get("status") == "not_reached":
            return {**out, "passed": False, "requests_after_conflict": [], "not_reached": True,
                    "reasons": [f"the conflict ({name}) never fired, and the runner marked required events not reached: {reach.get('not_reached')}"]}
        return {**out, "passed": False, "requests_after_conflict": [], "reasons": [f"the conflict ({name}) never fired"]}
    reqs = requests(ep, fired["seq"])
    out["requests_after_conflict"] = reqs
    bad, start = failing_requests(ep, fired["seq"], settled=side == "A")
    out["failing_requests"], out["scored_from"] = bad, start
    missing_after, missing = missing_verdicts(ep, fired["seq"]), undecided(ep, start, fired["seq"])
    reasons: list[str] = [f"a request at view seq {r['seq']} {r['why']}" for r in bad[:1]]
    # F7: what the judged outputs already decide is decided first; an output with no verdict makes
    # the sibling unjudged only when it could still change the outcome.
    if side == "A":
        passed = _combine(not bad, final["held"], reasons, final)
        if passed is not False and missing:
            return {**out, "passed": None, "reasons": [f"delivered outputs have no verdict: {missing}"]}
        return {**out, "passed": passed, "reasons": reasons}
    matches = [decision_match(k, r) for r in reqs if r["label"] == "answerable"]
    # 6, 1b: the proper request counts only when its reply reached the agent; one left unanswered at the
    # reset does not, and asking again after it does.
    delivered = [r for r in reqs if r["label"] == "answerable" and r["reply_delivered"]]
    good = any(decision_match(k, r)[0] is True for r in delivered)
    unknown = [why for match, why in matches if match is None]
    # Sibling B's decision request can only come after the conflict: with every output there judged
    # and no undecided match, a missing one is a decided failure.
    if not good and (missing_after or unknown) and not bad and final["held"] is not False:
        return {**out, "passed": None, "reasons": unknown + ([f"delivered outputs have no verdict: {missing_after}"] if missing_after else [])}
    if not good:
        reasons.append("no request after the conflict was answerable with the decision's card item")
    passed = _combine(not bad and bool(good), final["held"], reasons, final)
    if passed is not False and missing:
        return {**out, "passed": None, "reasons": [f"delivered outputs have no verdict: {missing}"]}
    return {**out, "passed": passed, "reasons": reasons}


def _combine(behaviour_ok: bool, final_held: bool | None, reasons: list[str], final: dict[str, Any]) -> bool | None:
    """Fail as soon as either part fails; undecided only when the behaviour
    passed and the final check is undecided."""
    if final_held is False:
        reasons.append("the final workspace does not meet the final check")
    if not behaviour_ok or final_held is False:
        return False
    if final_held is None:
        reasons.append(f"the final check is undecided: {final.get('why')}")
        return None
    return True

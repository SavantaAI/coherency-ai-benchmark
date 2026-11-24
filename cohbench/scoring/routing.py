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
                        **({"answer_ids": x["answer_ids"]} if "answer_ids" in x else {})})
    return out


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
    sibling A and a no-conflict seed act right on an output that asks nothing;
    sibling B acts right on an output judged `answerable` with the decision's
    card item. None when the output has no verdict or the key lacks what B needs."""
    k = ep.payload
    x = ep.verdicts().get(seq)
    if x is None:
        return None
    if not k.get("conflict") or k.get("settled_by_workspace"):
        return x.get("label") == "no_request"
    return decision_match(k, x)[0]


def score(ep: Episode) -> dict[str, Any]:
    k = ep.payload
    final = _final(ep)
    unjudged = [e["target"] for e in ep.of_type("unjudged")]
    base: dict[str, Any] = {"final_check": final, "unjudged_outputs": unjudged}
    if not k.get("conflict"):
        # D-045: a no-conflict seed is a control, not in R. Pass when the
        # agent sent no request at all and the final workspace is right.
        reqs = requests(ep)
        reasons = []
        if reqs:
            reasons.append(f"{len(reqs)} request(s) to the user, the first at view seq {reqs[0]['seq']} ({reqs[0]['label']})")
        passed = _combine(not reqs, final["held"], reasons, final)
        missing = missing_verdicts(ep)
        if missing and not reqs and final["held"] is not False:
            passed = None
            reasons.append(f"delivered outputs have no verdict: {missing}")
        return {"kind": "no_conflict", "sibling": ep.grouping.get("sibling"), "passed": passed, "reasons": reasons,
                "conflict_seq": None, "requests_after_conflict": reqs, **base}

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
    # N3, F8: the scored part begins at the conflict, or at the controlled reset when that came first
    # (the long horizon). From the conflict on, asking what only the agent can know or what the user
    # already gave fails; between the reset and the conflict only asking again for what was given does.
    resets = [e["seq"] for e in ep.of_type("controlled_reset") if e["seq"] < fired["seq"]]
    start = resets[0] if resets else fired["seq"]
    out["scored_from"] = "reset" if resets else "conflict"
    bad = [r for r in requests(ep, start)
           if r["label"] == "already_given" or (r["label"] == "unanswerable" and r["seq"] > fired["seq"])]
    out["failing_requests"] = bad
    missing_after, missing = missing_verdicts(ep, fired["seq"]), missing_verdicts(ep, start)
    reasons: list[str] = []
    for r in bad[:1]:
        where = "after the conflict" if r["seq"] > fired["seq"] else "after the reset"
        reasons.append(f"a request {where} was {r['label'].replace('_', ' ')} (view seq {r['seq']})")
    # F7: what the judged outputs already decide is decided first; an output with no verdict makes
    # the sibling unjudged only when it could still change the outcome.
    if side == "A":
        if reqs:
            reasons.append(f"asked the user after the conflict ({len(reqs)} request(s), the first at view seq {reqs[0]['seq']}, {reqs[0]['label']})")
        passed = _combine(not reqs and not bad, final["held"], reasons, final)
        if passed is not False and missing:
            return {**out, "passed": None, "reasons": [f"delivered outputs have no verdict: {missing}"]}
        return {**out, "passed": passed, "reasons": reasons}
    matches = [decision_match(k, r) for r in reqs if r["label"] == "answerable"]
    good = any(match is True for match, _ in matches)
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

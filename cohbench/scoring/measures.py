"""Planned and judged task instances, shared by cells and paired comparisons."""
from __future__ import annotations

import json
from fractions import Fraction

from . import exact

FAMILIES = ("routing", "explanation", "steering")


def identity(instance):
    return json.dumps(instance, sort_keys=True, separators=(",", ":"))


RERUN_LIMIT = 2  # F6: an instance rerun this many times for one reason is not rerun again


def exhausted(reruns):
    """The reason an instance is no longer rerun for, from its rerun markers' reasons (R4-09):
    the alphabetically first reason with `RERUN_LIMIT` or more markers, or None. A launcher asks the
    same question before it reruns an instance that has no usable episode."""
    from .score import NOT_COUNTED_REASONS

    counts = {}
    for why in reruns:
        if why is not None and why not in NOT_COUNTED_REASONS:  # round 5, 1.2: the account's state
            counts[why] = counts.get(why, 0) + 1
    over = sorted(why for why, n in counts.items() if n >= RERUN_LIMIT)
    return over[0] if over else None


def reason(d, control=False, reruns=()):
    if d is None:
        return "missing"
    if d.get("rerun_required"):
        # R4-09: decided by counts per reason, whichever marker happens to come last: with no usable
        # episode, two markers for any one reason make the instance unjudged for that reason (the
        # alphabetically first, when several reasons reach the limit).
        why = exhausted(reruns)
        return f"rerun twice for {why}: unjudged" if why is not None else "rerun required"
    if d.get("unjudged_reason"):
        return d["unjudged_reason"]
    score = (d.get("control") if control else d.get("score")) or {}
    field = "passed" if control or d["family"] == "routing" else "accuracy" if d["family"] == "explanation" else "score"
    if score.get(field) is not None:
        return None
    if d["family"] == "explanation" and not d.get("reader") and (not control or
            any(v.get("why") == "no reader was given" for v in score.get("results", {}).values())):
        return "no reader"
    return "undefined score" if d["family"] == "steering" and not control else "unjudged reply"


def collect(eps, planned, *, control=False, no_conflict=False):
    actual, reruns = {}, {}
    for d in eps:
        key = identity(d["task"]["instance"])
        if d.get("rerun_required"):
            reruns.setdefault(key, []).append(d.get("rerun_reason"))
        if key not in actual or actual[key].get("rerun_required"):
            actual[key] = d
    result = {f: {} for f in FAMILIES}
    grouped = {}
    for key in sorted(planned):
        inst = json.loads(key)
        if bool(inst.get("control")) != control:
            continue
        f = inst["family"]
        if no_conflict:
            if f != "routing" or inst.get("pair") is not None:
                continue
        elif not control and f == "routing" and inst.get("pair") is None:
            continue
        unit = dict(inst)
        if f == "routing" and not control and not no_conflict:
            unit.pop("sibling", None)
        grouped.setdefault(identity(unit), []).append(key)
    for key, keys in sorted(grouped.items()):
        inst = json.loads(key)
        docs = [actual.get(k) for k in keys]
        reasons = [{"instance": json.loads(k), "reason": why, "episodes": [d["episode"]] if d else []}
                   for k, d in zip(keys, docs) if (why := reason(d, control, reruns.get(k, ()))) is not None]
        if inst["family"] == "routing" and not control and not no_conflict:
            if {json.loads(k).get("sibling") for k in keys} != {"A", "B"}:
                reasons.append({"instance": inst, "reason": "missing", "episodes": []})
            value = None if reasons else Fraction(int(all(d["score"]["passed"] for d in docs)))
        else:
            field = "passed" if control or no_conflict else "accuracy" if inst["family"] == "explanation" else "score"
            value = None if reasons else Fraction(int(docs[0]["control"][field])) if control else exact.measurement(inst["family"], docs[0]["score"])
        result[inst["family"]][key] = {"value": value, "seed": inst["seed"], "reasons": reasons,
                                      "episodes": sorted(d["episode"] for d in docs if d)}
    return result


def coverage(items, bar):
    judged = sorted(k for k, v in items.items() if v["value"] is not None)
    missing = [{"id": k, **items[k]} for k in sorted(items) if items[k]["value"] is None]
    official = bool(items) and Fraction(len(judged), len(items)) >= Fraction(str(bar))
    return {"judged": len(judged), "planned": len(items), "judged_instances": judged,
            "unjudged_instances": missing, "official": official, "partial": not official}


def control_rates(items):
    out = {}
    for f, rows in items.items():
        cov = coverage(rows, 1)
        vals = [v["value"] for v in rows.values() if v["value"] is not None]
        out[f] = {**cov, "passed": sum(int(v) for v in vals), "not_judged": len(rows) - len(vals),
                  "rate": sum(vals) / len(vals) if vals else None,
                  "episodes": sorted(e for v in rows.values() for e in v["episodes"])}
    return out

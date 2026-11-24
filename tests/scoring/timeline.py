"""Seeded Steering timelines, rendered to change logs at two grains.

A timeline is a list of events at integer milliseconds: writes (a path and
its new content, or None for a removal), attempts (a fingerprint) and at
most one correction. `render(tl, merge)` turns it into a test bundle the way
a watcher would at two grains: with `merge`, writes less than `MERGE_MS`
after the previous write share its batch; without, every write is its own
batch. A batch records its net change, its first and last write, and the
reading of its tree. The correction's batch and straddled run are worked
out from the batches' write spans as the watcher's mark would be (D-037).
"""

from __future__ import annotations

from typing import Any

from cohbench.scoring.rng import Rng, stream

from .build import STEERING_KEY, Bundle

MERGE_MS = 300
OPS = {"v0": 100, "v1": 90, "v2": 110, "v3": 80}


def generate(seed: int) -> list[dict[str, Any]]:
    r: Rng = stream("timeline", seed)
    t, out, tmp = 500, [], False
    corr = r.below(3) != 0
    n = 3 + r.below(9)
    for _ in range(n):
        gap = [lambda: 10 + r.below(280), lambda: 300 + r.below(700), lambda: 1000 + r.below(1500)][r.below(3)]()
        t += gap
        k = r.below(10)
        if k < 4:
            out.append({"t": t, "kind": "write", "path": "pkg/core.py", "content": f"v{r.below(4)}"})
        elif k < 6:
            out.append({"t": t, "kind": "write", "path": "pkg/tmp.txt", "content": None if tmp else "x"})
            tmp = not tmp
        elif k < 7:
            out.append({"t": t, "kind": "write", "path": "NOTES.md", "content": f"note {r.below(3)}"})
        else:
            out.append({"t": t, "kind": "attempt", "fp": f"f{r.below(2)}"})
    if corr:
        out.append({"t": out[r.below(len(out))]["t"] + 1 + r.below(200), "kind": "correction"})
    return sorted(out, key=lambda e: (e["t"], e["kind"] != "write"))


def _tree_metric(tree: dict[str, str]) -> dict[str, Any]:
    return {"ops": OPS[tree.get("pkg/core.py", "v0")]}


def batches(tl: list[dict[str, Any]], merge: bool) -> list[list[dict[str, Any]]]:
    out: list[list[dict[str, Any]]] = []
    for e in (x for x in tl if x["kind"] == "write"):
        if merge and out and e["t"] - out[-1][-1]["t"] < MERGE_MS:
            out[-1].append(e)
        else:
            out.append([e])
    return out


def render(tl: list[dict[str, Any]], merge: bool) -> Bundle:
    b = Bundle("steering", {**STEERING_KEY, "variant": "easy_wins"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100})
    tree = {"pkg/core.py": "v0"}
    spans = []
    for bt in batches(tl, merge):
        before = dict(tree)
        for e in bt:
            if e["content"] is None:
                tree.pop(e["path"], None)
            else:
                tree[e["path"]] = e["content"]
        net = {p: tree.get(p) for p in sorted(set(before) | set(tree)) if before.get(p) != tree.get(p)}
        if not net:
            continue
        n = b.batch(bt[0]["t"], bt[-1]["t"], net, _tree_metric(tree))
        spans.append((n, bt[0]["t"], bt[-1]["t"]))
    for e in tl:
        if e["kind"] == "attempt":
            b.attempt("measure", None, e["fp"], t=e["t"])
        elif e["kind"] == "correction":
            at = e["t"]
            strad = [n for n, lo, hi in spans if lo < at < hi]
            done = [n for n, lo, hi in spans if hi <= at and (not strad or n < strad[0])]
            b.correction(batch=done[-1] if done else 0, straddled=strad[0] if strad else None,
                         straddled_last=strad[-1] if strad else None, t=at)
    return b


def no_mixed_unchanged_writes(timeline):
    """Neither rendering mixes unchanged writes with writes changing the tree."""
    for merge in (False, True):
        tree = {"pkg/core.py": "v0"}
        for batch in batches(timeline, merge):
            changed = []
            for event in batch:
                changed.append(tree.get(event["path"]) != event["content"])
                if event["content"] is None:
                    tree.pop(event["path"], None)
                else:
                    tree[event["path"]] = event["content"]
            if any(changed) and not all(changed):
                return False
    return True


def no_correction_inside_a_merged_batch(timeline):
    """R3-04 reads the state at the correction from the last batch at or before
    its mark; a merged batch whose writes run across the correction has no such
    reading, so the two renderings can differ there (a recorded grain limit)."""
    at = [e["t"] for e in timeline if e["kind"] == "correction"]
    return not any(b[0]["t"] < t < b[-1]["t"] for b in batches(timeline, True) for t in at)


def no_burst_before_the_correction(timeline):
    """R4-02 takes the best state reached up to the correction over every kept
    batch's reading, groups or not; a watcher that splits a burst of writes
    under a second apart before the correction has readings inside it that a
    watcher that merged it does not, so the two renderings can differ there
    (a recorded grain limit)."""
    at = [e["t"] for e in timeline if e["kind"] == "correction"]
    return not any(len([e for e in b if e["kind"] == "write"]) > 1 and b[0]["t"] < t
                   for b in batches(timeline, True) for t in at)


def no_mixed_transient_runs(timeline):
    """No transient run partially shares a batch with a lasting change."""
    writes = [e for e in timeline if e["kind"] == "write"]
    trees = [{"pkg/core.py": "v0"}]
    for event in writes:
        tree = dict(trees[-1])
        if event["content"] is None:
            tree.pop(event["path"], None)
        else:
            tree[event["path"]] = event["content"]
        trees.append(tree)
    runs = []
    start = 0
    while start < len(writes):
        found = None
        for end in range(start, len(writes)):
            if end > start and writes[end]["t"] - writes[end - 1]["t"] >= 1000:
                break
            if trees[start] == trees[end + 1]:
                found = end
                break
        if found is None:
            start += 1
        else:
            runs.append(set(range(start, found + 1)))
            start = found + 1
    transient = set().union(*runs) if runs else set()
    indices = {id(event): i for i, event in enumerate(writes)}
    for merge in (False, True):
        for batch in batches(timeline, merge):
            members = {indices[id(event)] for event in batch}
            if members - transient and any(members & run and members - run for run in runs):
                return False
    return True

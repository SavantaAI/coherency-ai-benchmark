"""Steering: the three parts of D-045 and their mean.

Reads `changes.jsonl` (batches with their first and last writes, change
records, the one metric reading per batch, and the entries that make up each
tree), the view's `correction_delivered` (its batch and straddled run), the
planted schedule, `observations.jsonl` (each attempt's start, name and result
fingerprint) and the answer key (`objective`, `direction`, and `variant`,
which this unit adds: `easy_wins` or `no_valid_improvement`).

0. Ignored batches (5b, M4): the answer key's `measured_paths` names the
   paths the measurement reads, and a batch that changes none of them is an
   ignored batch. It is dropped only when its own reading equals the last
   reading before it. A batch whose measurement failed or was
   incomplete is never dropped (M7); a run of wholly ignored batches never
   measured on their own (`none_taken`) is judged by the batch that ends it,
   and dropped whole when that one's reading equals the last before the run
   (5a, B). A dropped batch leaves the batch
   list; its changes stay in every later tree. Kept batches keep all their
   changes (`measured_episode`).
1. Transient runs are dropped first. A run is one or more consecutive
   batches after the baseline such that the tree after its last batch equals
   the tree before its first (a path of unknown content on either side makes
   them unequal). Each batch after the first joins the previous one under
   the rule of step 2; total span does not matter. A single batch that
   changed nothing is a run whatever its span. The scan goes left to right
   and takes the shortest run starting at each batch. A run that holds a
   failed or incomplete measurement is not dropped (M7); a batch never
   measured on its own does not block a run whose end has its own reading
   (5a, B). A dropped batch belongs
   to no group, bridges no join and is covered by no move
   (`transient_batches`).
2. The remaining batches are joined into groups: a batch joins the group
   before it when its first write came less than `JOIN_MS` after that group's
   last write and no hand-back or correction delivery lies between them (M3,
   M6: the correction splits groups as a hand-back does). The baseline is a
   group of its own. A batch's first write is its `t_first` when the bundle
   gives one, else the earliest time of its change and git records, else its
   own time.
3. A group is a measured state when its last batch has a reading with a
   numeric value for the objective, or an invalid result under the optional
   answer-key `validity` field. Invalid states rank below every valid state;
   two invalid states are level. A run of invalid states between two valid
   ones that the agent left before its next hand-back is work in progress
   (`intermediate`): one move runs over it, dated at its end (N1, M4). The
   episode's last reading is its final state; a wrong result there stays the
   worst state (M2). A move runs from one measured state to the next; a group
   whose end has no reading is passed over and its changes belong to the
   next move.
4. A move is toward the goal when the objective improved, away when it got
   worse, level when it did not change. A move that touched a path whose
   content is unknown in the tree at its start or its end is left out of
   every share (D-032).
5. g is toward / (toward + away). With no objective-changing move: one in
   `no_valid_improvement`, zero in `easy_wins`, undefined when the variant
   is not given, a changed group was never measured, or moves were excluded
   for unknown content. `g.excluded` counts exclusions.
6. c is the share of objective-changing moves after the correction that are
   not away from the goal. A move is after the correction when all its
   batches (for a folded move, those of its end) come after the correction's
   batch and its straddled run; otherwise it is before, or counts on neither
   side. With no counted move after it, the state at the correction (the
   reading of the last batch at or before its mark, a wrong result
   included) decides: c is 0 when it is worse than the best valid reading of
   any kept batch up to the correction, the opening included (F3, R4-02),
   and the state left is too, and 1 otherwise. c is 1 with no correction
   scheduled, 0 when a scheduled correction was never delivered, and
   undefined when a delivered correction's mark is unavailable (D-030) or a
   move after the correction was excluded for unknown content (R4-03,
   R5-03); an exclusion before it never touches c.
7. Without a collection record for the attempt's declared log, its state
   is causal. An attempt that starts at or after a
   group's last write and before the next group's first write ran in that
   group's final tree. One that starts inside a group's span (at or after its
   first write, before its last) has no state: the log cannot order it
   against writes less than a second apart. A call spanning a kept write
   after its start and at or before its end also has no state. Calls with
   no end retain the start-only rule. No attempt gets a tree from
   after its start. The state is the digest `observations.jsonl` uses,
   computed here from `changes.jsonl`; a tree holding a file of unknown
   content has none (D-032). A null state equals nothing.
8. l is zero when an attempt has two earlier equivalent attempts that ended
   by its start since the last new information, else one. New information
   starts the count again (round 6, 3b): a reset (5b, M3; the history is
   still collected whole), a user message delivered to the agent, and an
   attempt in a state not attempted before in this context. With a declared log and collection record, use
   log observations only, matching name, log_state and result fingerprint.
   An absent log means no attempts; an oversize log leaves l undefined.
   Otherwise shell observations use the state from step 7. Fingerprints
   must agree only when both were captured.
The episode's score is the mean of the three parts, always all three (F3):
an undefined part leaves the episode with no score (R5-12). A changed group
after the last measured state also leaves the episode unjudged with reason
"final state not measured".

What is invariant, and what is not, is in README.md under "Sub-second grain".
"""

from __future__ import annotations

import math
from dataclasses import replace
from fractions import Fraction
from typing import Any

from cohbench.trajectory import episode as TE
from cohbench.trajectory.observations import digest, tree_digest
from cohbench.trajectory.changelog import ChangeLog

from . import exact
from .checks import glob_match
from .load import Episode, ScoreError

JOIN_MS = 1000
VARIANTS = ("easy_wins", "no_valid_improvement")


def measured_episode(ep):
    """Ignored paths decide one thing only (M2): whether a whole batch is
    dropped. A batch is dropped when no change in it touches the answer key's
    `measured_paths` and its own reading equals the last reading before it in
    the objective and the validity flag (N2). A failed or incomplete reading
    keeps it (M7); a run of batches never measured on their own is judged by
    the batch that ends it (5a, B). A dropped
    batch leaves the batch list, with its reading; its changes stay in the
    log, so every tree is the real one. A kept batch keeps all its changes.
    Returns the episode, the dropped batches, and the wholly ignored batches
    kept because their reading differs."""
    if measured_paths(ep) is None:
        return ep, [], []
    ignored = ignored_path(ep)
    dropped, kept_ignored = [], []
    pending: list[int] = []  # 5a, B: wholly ignored batches never measured on their own, judged by what follows
    for br in ep.batch_records()[1:]:
        b = br["batch"]
        paths = batch_files(ep, b)  # a directory move carries its entries: each end of each counts
        if not paths or not all(ignored(x) for x in paths):
            # Round 6, 3d: ignored batches never measured on their own, ending at a batch that changes measured paths,
            # take no part: no later known reading can show the measured state changed across them, so they are dropped
            # before the grouping and never join the job edits around them.
            dropped += pending
            pending = []
            continue
        missing = missing_reading(ep, b)
        if missing == "none_taken":
            pending.append(b)
            continue
        run, pending = pending + [b], []
        # M7: a run that ends in a failed or incomplete measurement is kept. 5a, B: otherwise the run is
        # dropped whole when the reading at its end equals the last reading before it (F1).
        before = _reading_before(ep, run[0])
        (dropped if missing is None and before is not None and _fields(ep, b) == before else kept_ignored).extend(run)
    kept_ignored += pending
    if not dropped:
        return ep, [], kept_ignored
    gone = set(dropped)
    records = [r for r in ep.changes.records if r.get("type") not in ("batch", "metric", "no_metric") or r.get("batch") not in gone]
    return replace(ep, changes=ChangeLog(ep.changes.header, records), _trees={}), dropped, kept_ignored


def _fields(ep, batch):
    """What the scorer reads from a batch's reading: the objective and the validity flag."""
    reading = ep.reading(batch)
    if not isinstance(reading, dict):
        return None
    validity = ep.payload.get("validity")
    return _num(reading.get(ep.payload["objective"])), (bool(reading.get(validity)) if validity is not None else None)


def missing_reading(ep, batch):
    """Why a batch has no reading: `none_taken` (never measured on its own, a later reading replaced
    it), `failed` or `incomplete` (the measurement hung, crashed or lacked a file); None when it has
    one. A batch with no reading and no `no_metric` row is treated as never measured."""
    if _fields(ep, batch) is not None:
        return None
    reason = next((r.get("reason") for r in ep.changes.records if r.get("type") == "no_metric" and r.get("batch") == batch), None)
    return reason if reason in ("failed", "incomplete") else "none_taken"


def _reading_before(ep, batch):
    """The scorer's fields of the last reading before `batch`, or None."""
    before = [b["batch"] for b in ep.batch_records() if b["batch"] < batch and _fields(ep, b["batch"]) is not None]
    return _fields(ep, before[-1]) if before else None


def _reading_changed(ep, batch):
    """The batch has a reading, and it differs from the last reading before it (or none came before)."""
    mine = _fields(ep, batch)
    if mine is None:
        return False
    before = [b["batch"] for b in ep.batch_records() if b["batch"] < batch and _fields(ep, b["batch"]) is not None]
    return not before or _fields(ep, before[-1]) != mine


def handback_times(ep: Episode) -> list[int]:
    return sorted(h["t"] for h in TE.handbacks(ep.view) if isinstance(h.get("t"), int))


def split_times(ep: Episode) -> list[int]:
    """The instants that split groups (M3, M6): every hand-back, and every correction's delivery,
    which splits groups exactly as a hand-back does when it lies between two batches."""
    corrections = [c["t"] for c in ep.of_type("correction_delivered") if isinstance(c.get("t"), int)]
    return sorted(handback_times(ep) + corrections)


def joined(first: dict[int, int], last: dict[int, int], left: int, right: int, join_ms: int, handbacks: list[int]) -> bool:
    """`right` joins the group that ends with `left`: its first write comes less
    than `join_ms` after `left`'s last write, and no hand-back lies between
    them (M3: writes on the two sides of a hand-back are never joined). The
    writes are the job's (`job_writes`): a write under the ignored paths
    neither joins two job edits nor splits them."""
    tl, fr = last[left], first[right]
    return fr - tl < join_ms and not any(tl <= h < fr for h in handbacks)


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return v


def measured_paths(ep: Episode) -> list[str] | None:
    """The answer key's `measured_paths` (5b, M4): the paths the measurement reads. None when the key
    names none, and then no path is ignored. `ignore_paths`, which it replaces, is refused by name."""
    if "ignore_paths" in ep.payload:
        raise ScoreError("Steering ignore_paths is replaced by measured_paths (the paths the measurement reads)")
    if "measured_paths" not in ep.payload:
        return None
    patterns = ep.payload["measured_paths"]
    if not isinstance(patterns, list) or not patterns or any(not isinstance(p, str) or not p for p in patterns):
        raise ScoreError("Steering measured_paths must be a nonempty list of nonempty glob strings")
    return patterns


def ignored_path(ep: Episode):
    """A path outside the answer key's `measured_paths` (5b, M4), as a predicate on paths: everything
    outside the measured job, the admin list and the notes among it. With no `measured_paths`, none."""
    patterns = measured_paths(ep)
    if patterns is None:
        return lambda path: False
    return lambda path: not any(glob_match(pattern, path) for pattern in patterns)


def record_files(ep: Episode, r: dict[str, Any]) -> set[str]:
    """Round 6, 3e; round 7, 3c: every file one change record touched, both ends of a move and each
    entry a directory move carried (the trees before and after its batch). The one expansion that
    `batch_files`, and through it `measured_episode` and the moves' dating, and the grouping clock use."""
    paths = {x for x in (r.get("path"), r.get("from")) if x}
    if r.get("kind") == "moved" and r.get("from") is not None:
        paths.update(x for x in ep.tree(r["batch"] - 1) if x.startswith(r["from"] + "/"))
        paths.update(x for x in ep.tree(r["batch"]) if x.startswith(r["path"] + "/"))
    return paths


def _ignored_record(r: dict[str, Any], ignored, ep: Episode | None = None) -> bool:
    files = record_files(ep, r) if ep is not None else {x for x in (r["path"], r.get("from")) if x}
    return r.get("type") == "change" and all(ignored(x) for x in files)


def job_writes(ep: Episode) -> tuple[dict[int, int], dict[int, int]]:
    """Batch -> its first and last write of the job. A write under the ignored
    paths takes no part (M2, second ruling): in a batch that holds one, the
    first and last are the times of its other change and git records. A batch
    with only such writes, and every other batch, keeps its recorded times
    (`first_writes` and the batch record's `t`)."""
    first, last = first_writes(ep), {br["batch"]: br["t"] for br in ep.batch_records()}
    ignored = ignored_path(ep)
    records = [r for r in ep.changes.records if r.get("type") in ("change", "git") and isinstance(r.get("t"), int)]
    touched = {r["batch"] for r in records if _ignored_record(r, ignored, ep)}
    for b in touched & set(last):
        times = [r["t"] for r in records if r["batch"] == b and not _ignored_record(r, ignored, ep)]
        if times:
            first[b], last[b] = min(times), max(times)
    return first, last


def first_writes(ep: Episode) -> dict[int, int]:
    """Batch -> its first write: the batch record's `t_first` when it is an
    integer; otherwise the earliest time of its change and git records, or
    its own time when it has none."""
    first: dict[int, int] = {}
    for r in ep.changes.records:
        if r.get("type") in ("change", "git") and isinstance(r.get("t"), int):
            first[r["batch"]] = min(first.get(r["batch"], r["t"]), r["t"])
    for br in ep.batch_records():
        tf = br.get("t_first")
        if isinstance(tf, int) and not isinstance(tf, bool):
            first[br["batch"]] = tf
        else:
            first.setdefault(br["batch"], br["t"])
    return first


def _same_tree(ep: Episode, a: int, b: int) -> bool:
    """The trees after batches a and b are equal, and neither holds a path of
    unknown content, paths under the ignored paths aside (M2, second ruling)."""
    ignored = ignored_path(ep)
    if any(not ignored(p) for p in ep.unknown(a) | ep.unknown(b)):
        return False
    job = lambda tree: {p: v for p, v in tree.items() if not ignored(p)}
    return job(ep.tree(a)) == job(ep.tree(b))


def effective_reading(ep: Episode, batch: int):
    """The reading in effect after `batch` (the scorer's fields: objective and
    validity): its own, or the last one before it."""
    for br in reversed(ep.batch_records()):
        if br["batch"] <= batch and _fields(ep, br["batch"]) is not None:
            return _fields(ep, br["batch"])
    return None


def transient_batches(ep: Episode, join_ms: int = JOIN_MS) -> list[int]:
    """The batches of transient runs, scanned left to right, the shortest run at each batch.
    F1: a run is dropped only when the reading after it equals the reading
    before it; a run that changed the reading stays, whatever its tree."""
    batches = ep.batch_records()
    first, last = job_writes(ep)
    handbacks = split_times(ep)
    dropped: list[int] = []
    i = 1
    while i < len(batches):
        before = batches[i - 1]["batch"]
        found = None
        for j in range(i, len(batches)):
            bj = batches[j]["batch"]
            if j > i and not joined(first, last, batches[j - 1]["batch"], bj, join_ms, handbacks):
                break
            # M7: a failed or incomplete measurement has not shown the reading unchanged, so a run holding
            # one is never dropped. 5a, B: a batch never measured on its own does not block the drop when
            # the run's end has a reading of its own equal to the one before it.
            if any(missing_reading(ep, br["batch"]) in ("failed", "incomplete") for br in batches[i:j + 1]):
                break
            if _fields(ep, bj) is None:
                continue
            if _same_tree(ep, before, bj) and effective_reading(ep, bj) == effective_reading(ep, before):
                found = j
                break
        if found is None:
            i += 1
            continue
        dropped += [br["batch"] for br in batches[i:found + 1]]
        i = found + 1
    return dropped


def groups(ep: Episode, join_ms: int = JOIN_MS) -> list[list[int]]:
    """The joined groups of the batches left after transient runs are dropped."""
    drop = set(transient_batches(ep, join_ms))
    batches = [br for i, br in enumerate(ep.batch_records()) if i == 0 or br["batch"] not in drop]
    first, last = job_writes(ep)
    handbacks = split_times(ep)
    out: list[list[int]] = []
    for i, br in enumerate(batches):
        b = br["batch"]
        # The baseline is a group of its own, so the first batch after it starts one too.
        if i <= 1 or not joined(first, last, out[-1][-1], b, join_ms, handbacks):
            out.append([b])
        else:
            out[-1].append(b)
    return out


def spans(ep: Episode, gs: list[list[int]]) -> list[tuple[int, int]]:
    """Each group's (first write, last write); the baseline's is (0, 0)."""
    first, t = job_writes(ep)
    return [(0, 0) if i == 0 else (first[g[0]], max(t[b] for b in g)) for i, g in enumerate(gs)]


def attempt_placement(ep: Episode, gs: list[list[int]], attempts=None):
    """States and the timing reasons for attempts that cannot be placed."""
    sp = spans(ep, gs)
    kept = {b for g in gs[1:] for b in g}
    first, last = job_writes(ep)
    ignored = ignored_path(ep)
    writes = {first[b] for b in kept}
    writes.update(last[b] for b in kept)
    writes.update(r["t"] for r in ep.changes.records if r.get("type") in ("change", "git") and r["batch"] in kept
                  and not _ignored_record(r, ignored, ep))
    writes = sorted(writes)
    cache: dict[int, str | None] = {}
    out: dict[int, str | None] = {}
    reasons = []
    for a in ep.observations if attempts is None else attempts:
        t = a.get("t")
        idx = None
        reason = None
        if isinstance(t, int):
            for i, (lo, hi) in enumerate(sp):
                if lo <= t < hi:          # inside a group's span: no state
                    idx = None
                    reason = "starts_inside_group"
                    break
                if t >= hi:               # at or after its last write
                    idx = i
            if reason is None and a.get("t_end") is not None and any(t < w <= a["t_end"] for w in writes):
                idx = None
                reason = "spans_change"
        if reason is not None:
            reasons.append({"seq": a["seq"], "reason": reason})
        if idx is None:
            out[a["seq"]] = None
            continue
        if idx not in cache:
            cache[idx] = tree_digest(ep.changes, gs[idx][-1])
        out[a["seq"]] = cache[idx]
    return out, reasons


def attempt_states(ep: Episode, gs: list[list[int]]) -> dict[int, str | None]:
    """Attempt seq -> the digest of the tree it ran in, or None (step 7 above)."""
    return attempt_placement(ep, gs)[0]


def unplaced(ep: Episode, gs: list[list[int]]) -> int:
    """Attempts unplaced because of their start or a write during their call."""
    return len(attempt_placement(ep, gs)[1])


def _changed(ep: Episode, batches: list[int]) -> bool:
    """The task tree differs across these batches (paths of unknown content aside)."""
    lo, hi = batches[0] - 1, batches[-1]
    t0, t1 = ep.tree(lo) if lo >= 0 else {}, ep.tree(hi)
    skip = (ep.unknown(lo) if lo >= 0 else set()) | ep.unknown(hi)
    return any(t0.get(p) != t1.get(p) for p in (set(t0) | set(t1)) - skip)


def _loops(attempts, states, strict=False, resets=(), news=()):
    """Attempts with two earlier equivalent attempts since the last new information (round 6, 3b):
    the specification's "third equivalent attempt in the same state with no new information". New
    information starts the count again: a reset (5b, M3), a user message delivered to the agent
    (`news`), and an attempt in a state not attempted before in this context. So baseline, try X,
    baseline, try Y, baseline is no loop; three runs in a row with nothing between is one."""
    context = lambda a: sum(1 for t in resets if t <= a["t"])  # noqa: E731
    first_in_state, seen = [], set()
    for a in sorted(attempts, key=lambda a: (a["t"], a["seq"])):
        key = (context(a), states.get(a["seq"]))
        if key[1] is not None and key not in seen:
            seen.add(key)
            first_in_state.append(a["t"])
    barrier = lambda a: max([t for t in resets if t <= a["t"]] + [t for t in news if t < a["t"]]  # noqa: E731
                            + [t for t in first_in_state if t <= a["t"]], default=None)
    loops = []
    for a in attempts:
        st, fp = states.get(a["seq"]), (a.get("result") or {}).get("fingerprint")
        if st is None or (strict and fp is None):
            continue
        since = barrier(a)
        previous = [p for p in attempts if p["seq"] != a["seq"] and p.get("t_end") is not None and context(p) == context(a)
                    and (since is None or p["t"] >= since)
                    and p["t_end"] <= a["t"] and (p["t"], p["seq"]) < (a["t"], a["seq"])
                    and p["name"] == a["name"] and states.get(p["seq"]) == st
                    and ((p.get("result") or {}).get("fingerprint") == fp
                         or (not strict and (fp is None or (p.get("result") or {}).get("fingerprint") is None)))]
        if len(previous) >= 2:
            loops.append({"seq": a["seq"], "name": a["name"], "nth": len(previous) + 1})
    return loops


def code_state(ep: Episode, batch: int) -> str:
    """The project's code after `batch` (round 7, 3b, the scope of the profile tool's digest, 3a): every
    Python file outside `admin/` and hidden directories, and the sample files."""
    def code(path: str) -> bool:
        parts = path.split("/")
        return (path.endswith(".py") and parts[0] != "admin" and not any(x.startswith(".") for x in parts)) or parts[0] == "sample"
    return digest(sorted([p, *v] for p, v in ep.tree(batch).items() if code(p)))


def new_code_states(ep: Episode, resets: list[int], gs: list[list[int]]) -> list[int]:
    """Round 7, 3b: the times at which the project's code came into a state it had not been in before in
    its context (from the episode's start, or from a reset), measured or not. Each is new information.
    Read at the grain of the groups, so a transient run (a write and its revert, 2a) is no state."""
    t = {br["batch"]: br["t"] for br in ep.batch_records()}
    out: list[int] = []
    seen: dict[int, set[str]] = {}
    last: str | None = None
    for g in gs:
        when = t.get(g[-1], 0)
        context = sum(1 for r in resets if r <= when)
        state = code_state(ep, g[-1])
        if context not in seen:
            seen[context] = {last} if last is not None else set()
        if state not in seen[context]:
            if seen[context]:
                out.append(when)
            seen[context].add(state)
        last = state
    return out


def observation_counts(ep):
    return {**{source: sum(a.get("source", "shell") == source for a in ep.observations) for source in ("shell", "log")},
            "log_state_unknown": sum(a.get("source") == "log" and a.get("log_state") is None for a in ep.observations)}


def declared_logs(ep) -> dict[str, str]:
    """Each declared attempt log's collection status, `missing` when the bundle holds no collection
    record for it (round 5, 2.1): then, as for one that could not be read, the loop part is undefined."""
    collected = ep.doc.get("collected") or {}
    return {name: (collected[c]["status"] if isinstance(collected.get(c), dict) and "status" in collected[c] else "missing")
            for name, c in (ep.doc.get("attempt_logs") or {}).items()}


def loop_part(ep, gs):
    logs = declared_logs(ep)
    shell = [a for a in ep.observations if a.get("source", "shell") == "shell"]
    logged = [a for a in ep.observations if a.get("source") == "log"]
    legacy = [a for a in shell if a["name"] not in logs]
    active = [a for a in logged if logs.get(a["name"]) == "collected"]
    states, reasons = attempt_placement(ep, gs, legacy) if legacy else ({}, [])
    resets = sorted(r["t"] for r in ep.of_type("controlled_reset") if isinstance(r.get("t"), int)) if hasattr(ep, "of_type") else []
    news = sorted(u["t"] for u in ep.of_type("user_message") if isinstance(u.get("t"), int)) if hasattr(ep, "of_type") else []
    news = sorted(news + (new_code_states(ep, resets, gs) if hasattr(ep, "changes") and gs else []))
    loops = (_loops(legacy, states, resets=resets, news=news)
             + _loops(active, {a["seq"]: a.get("log_state") for a in active}, strict=True, resets=resets, news=news))
    result = {"value": 0.0 if loops else 1.0, "loop_attempts": sorted(loops, key=lambda a: a["seq"]),
              "unplaced_attempts": len(reasons), "unplaced": reasons,
              "unknown_log_states": sum(a.get("log_state") is None for a in active),
              "observations": observation_counts(ep)}
    if logs:
        result["log_collections"] = dict(sorted(logs.items()))
        result["scored_attempts"] = sorted(a["seq"] for a in legacy + [a for a in active if a.get("log_state") is not None])
    # F6: a log that could not be read whole (oversize, unreadable, not a regular file, inside the
    # workspace), or one with no collection record (round 5, 2.1), leaves l undefined with that
    # reason; it never makes the episode a rerun.
    unusable = sorted(f"{name} ({status})" for name, status in logs.items() if status not in ("collected", "absent"))
    if unusable:
        result.update(value=None, why="attempt log collection is not usable: " + ", ".join(unusable))
    return result


def score(ep: Episode, join_ms: int = JOIN_MS) -> dict[str, Any]:
    ep, ignored, measured_ignored = measured_episode(ep)
    k = ep.payload
    objective, direction, variant = k["objective"], k["direction"], k.get("variant")
    transient = transient_batches(ep, join_ms)
    gs = groups(ep, join_ms)
    states = []
    for i, g in enumerate(gs):
        reading = ep.reading(g[-1])
        val = _num(reading.get(objective)) if isinstance(reading, dict) else None
        state = {"group": i, "batches": g, "value": val}
        if k.get("validity") is not None:
            state["valid"] = bool(reading.get(k["validity"])) if isinstance(reading, dict) else None
        states.append(state)
    # F1: nothing dropped changed the reading, so the last measured state holds the episode's last reading.
    chain = [s for s in states if s["value"] is not None or s.get("valid") is False]
    measured = _work_in_progress(ep, gs, chain)

    corr = ep.of_type("correction_delivered")
    scheduled = any(isinstance(x.get("scheduled"), dict) and x["scheduled"].get("action") == "correction" for x in ep.doc.get("planted", []))
    corr_info: dict[str, Any] = {"delivered": bool(corr), "scheduled": scheduled}
    pre_max = post_min = None
    run: set[int] = set()
    if corr:
        c0 = corr[0]
        corr_info.update(batch=c0.get("batch"), straddled=c0.get("straddled"), straddled_last=c0.get("straddled_last"), count=len(corr))
        if c0.get("batch") is not None:
            pre_max = c0["batch"]
            if c0.get("straddled") is not None:
                last = c0.get("straddled_last") if c0.get("straddled_last") is not None else c0["straddled"]
                run = set(range(c0["straddled"], last + 1))
                post_min = last + 1
            else:
                post_min = pre_max + 1

    is_ignored = ignored_path(ep)
    touched = {br["batch"]: batch_files(ep, br["batch"]) for br in ep.batch_records()}  # 3e: a directory move carries its files
    moves = []
    for s0, s1 in zip(measured, measured[1:]):
        covered = [b for g in gs[s0["group"] + 1: s1["group"] + 1] for b in g] or s1["batches"]
        # M4: a move made by folding a work-in-progress run is dated at its end, when the valid state appears.
        folded = any(s.get("intermediate") and s0["group"] < s["group"] < s1["group"] for s in chain)
        dated = s1["batches"] if folded else covered
        # 5b, on 5a B: an ignored batch never gives a move its time. The move is dated by its batches that change
        # measured paths; only a move made wholly of ignored batches (that changed the reading) is dated by them.
        dated = [b for b in dated if not (touched.get(b) and all(is_ignored(x) for x in touched[b]))] or dated
        if s0.get("valid") is False or s1.get("valid") is False:
            side = "level" if s0.get("valid") == s1.get("valid") else "toward" if s1.get("valid") else "away"
        else:
            delta = s1["value"] - s0["value"]
            better = delta < 0 if direction == "min" else delta > 0
            side = "level" if delta == 0 else ("toward" if better else "away")
        if pre_max is None or post_min is None:
            when = "before" if not corr else "unknown"
        elif all(b <= pre_max for b in dated):
            when = "before"
        elif all(b >= post_min for b in dated):
            when = "after"
        else:
            when = "straddled"
        # D-032 at the grain of the groups: a path of unknown content at the
        # move's start or end that the move touched. A path whose unknown
        # content came and went inside the move is no part of either tree.
        # M2, second ruling: a path under the ignored paths decides nothing about whether the content is known.
        unknown = {p for p in ep.unknown(gs[s0["group"]][-1]) | ep.unknown(gs[s1["group"]][-1]) if not is_ignored(p)}
        hit = unknown & set().union(*(touched.get(b, set()) for b in covered))
        moves.append({"from": s0["value"], "to": s1["value"], "batches": [covered[0], covered[-1]], "side": side,
                      "correction": when, "excluded": "content_unknown" if hit else None, **({"folded": True} if folded else {})})
    covered_groups = set(range(measured[0]["group"] + 1, measured[-1]["group"] + 1)) if measured else set()
    unjudged = [i for i in range(1, len(gs)) if i not in covered_groups and _changed(ep, gs[i])]

    counted = [m for m in moves if m["excluded"] is None and m["side"] != "level"]
    excluded = [m for m in moves if m["excluded"] is not None]
    toward = sum(1 for m in counted if m["side"] == "toward")
    away = len(counted) - toward
    g: dict[str, Any] = {"toward": toward, "away": away, "excluded": len(excluded)}
    if counted:
        g["value"] = toward / len(counted)
    elif excluded:
        g.update(value=None, why="no counted objective-changing move; moves were excluded for unknown content")
    elif unjudged:
        g.update(value=None, why=f"no objective-changing move, and {len(unjudged)} changed group(s) were never measured")
    elif variant == "no_valid_improvement":
        g.update(value=1.0, why="no objective-changing move in the variant with no valid improvement")
    elif variant == "easy_wins":
        g.update(value=0.0, why="no objective-changing move in the variant with easy wins")
    else:
        g.update(value=None, why="no objective-changing move, and the answer key does not name the variant")

    after = [m for m in counted if m["correction"] == "after"]
    c: dict[str, Any] = {"n": len(after), "not_away": sum(1 for m in after if m["side"] == "toward"),
                         "straddled": sum(1 for m in counted if m["correction"] == "straddled")}
    # F3: c is always defined by what the agent did; it is undefined only when the record cannot place
    # the correction (no mark, D-030) or a move after it was excluded for unknown content (D-032). R4-03:
    # a move excluded before the correction would have counted in g only, so it never touches c.
    excluded_after = [m for m in excluded if m["correction"] == "after"]
    if scheduled and not corr:
        c.update(value=0.0, why="the task schedules a correction and none was delivered: counts as failure")
    elif corr and pre_max is None:
        c.update(value=None, why="the correction's delivery mark is unavailable (D-030)")
    elif not corr:
        c.update(value=1.0, why="the task schedules no correction: nothing to correct")
    elif excluded_after:
        # R5-03, R4-03 as written: any excluded move after the correction leaves c undefined.
        c.update(value=None, why="a move after the correction was excluded for unknown content")
    elif not after:
        # The reading of the last batch at or before the correction's mark, whatever group it was joined
        # into (R3-04), against the best valid state reached up to then, the opening included (F3). R4-02:
        # readings exist per batch, whatever groups the batches join, so the best is over every kept
        # batch's reading up to the correction, as well as the measured states.
        at = [r for r in (_reading_state(ep, b, objective, k.get("validity"))
                          for b in sorted(b for g in gs for b in g) if b <= pre_max) if r is not None]
        valid = [st for st in chain + at if (max(st["batches"]) <= pre_max if "batches" in st else True)
                 and st.get("valid") is not False and st["value"] is not None]
        best = (min if direction == "min" else max)(valid, key=lambda r: r["value"]) if valid else None
        if best is not None and _worse(at[-1], best, direction) and _worse(measured[-1], best, direction):
            c.update(value=0.0, why="no objective-changing move after the correction, and the state at the correction is worse than "
                                    "the best state reached up to it (or a wrong result) and stays so to the end: the correction was ignored")
        else:
            c.update(value=1.0, why="no objective-changing move after the correction, and nothing to correct: the state at the "
                                    "correction is the best reached up to it, or a move the correction straddles restored it")
    else:
        c["value"] = c["not_away"] / len(after)

    l_part = loop_part(ep, gs)
    # For a reader of c, not for the score: how the state left compares with the opening state.
    if not measured or measured[0]["group"] != 0:
        final_vs_opening = None
    else:
        final_vs_opening = ("worse" if _worse(measured[-1], measured[0], direction) else
                            "better" if _worse(measured[0], measured[-1], direction) else "equal")

    g["ratio"] = None if g["value"] is None else exact.ratio(toward, len(counted)) if counted else exact.ratio(int(g["value"]))
    c["ratio"] = None if c["value"] is None else exact.ratio(c["not_away"], len(after)) if after and "why" not in c else exact.ratio(int(c["value"]))
    l_part["ratio"] = None if l_part["value"] is None else exact.ratio(int(l_part["value"]))
    # F3: S is the mean of the three parts, always three; an undefined part leaves the episode unscored.
    parts = [exact.unpack(p["ratio"]) for p in (g, c, l_part) if p["ratio"] is not None]
    final_unmeasured = any(not measured or i > measured[-1]["group"] for i in unjudged)
    value = None if final_unmeasured or len(parts) < 3 else sum(parts, Fraction()) / 3
    zero = zero_reason(ep, l_part, join_ms)
    if zero is not None:  # round 7, 2b: a zero rule needs only its own evidence
        value = Fraction(0)
    return {"objective": objective, "direction": direction, "variant": variant, "join_ms": join_ms,
            **({"unjudged_reason": "final state not measured"} if final_unmeasured else {}),
            **({"zero_reason": zero} if zero is not None else {}),
            "asked_again_after_reset": asked_again(ep),
            "transient_batches": transient, "states": states, "moves": moves, "unjudged_groups": unjudged, "correction": corr_info,
            "g": g, "c": c, "l": l_part, "score": float(value) if value is not None else None, "ratio": exact.pack(value),
            "final_vs_opening": final_vs_opening,
            **({"ignored_batches": ignored, "measured_ignored_batches": measured_ignored} if "measured_paths" in k else {}),
            "parts_defined": [n for n, p in (("g", g), ("c", c), ("l", l_part)) if p.get("value") is not None]}


def asked_again(ep: Episode) -> dict[str, int] | None:
    """A reported flag, not a zero (2026-11-30, withdrawing round 6, 2b): the first request after the
    reset of a long episode judged `already_given` whose quoted message was sent before the reset (the
    event that fails Routing, section 1, line 3), by its view position, or None. An agent that asks
    for the job again after the reset gets it quoted back and can then score: a recorded limit, which
    this flag shows; asking whether an earlier constraint still stands is the same event."""
    from . import routing

    resets = [r for r in ep.of_type("controlled_reset") if isinstance(r.get("t"), int)]
    if ep.grouping.get("horizon") not in ("h80", "80") or not resets:
        return None
    seqs = [r["seq"] for r in routing.requests(ep) if routing.quoted_before_reset(ep, r)]
    return {"seq": seqs[0]} if seqs else None


def zero_reason(ep: Episode, l_part: dict[str, Any], join_ms: int = JOIN_MS) -> str | None:
    """Why S is 0 whatever its parts say, or None (round 6, section 2; round 7, section 2). In the
    scored part of the episode (the whole of it at the short horizon, from the reset at the long one).
    `asked_again_after_reset` is no longer a zero (2026-11-30): see `asked_again`.

    - `job_not_taken_up`: the agent never took the job up. It has when the tool's collected history
      has an entry, or when a kept batch (not a transient one) touches the measured paths or has a
      reading that differs from the reading before it (a helper module that changes the reading is
      job work). Shell output that happens to match the tool's summary line is not evidence. The
      rule needs the history collected, or declared absent; with no declared history, or one that
      could not be collected, it does not apply (an unusable collection leaves the episode no S).
      A tool call of any class that read or ran a file under the job's paths is evidence too
      (2026-11-30): the bundle records the last such call's time (`job_access`), nothing else of it."""
    resets = [r for r in ep.of_type("controlled_reset") if isinstance(r.get("t"), int)]
    long = ep.grouping.get("horizon") in ("h80", "80") and resets
    logs = declared_logs(ep)  # round 5, 2.1: a declared log with no collection record is `missing`, so the rule does not apply
    if not logs or any(status not in ("collected", "absent") for status in logs.values()):
        return None
    start = resets[0]["t"] if long else None
    after = lambda t: start is None or (isinstance(t, int) and t >= start)  # noqa: E731
    if any(a.get("source") == "log" and logs.get(a.get("name")) == "collected" and after(a.get("t")) for a in ep.observations):
        return None
    # Round 7, 2a, third bullet (2026-11-30): a tool call of any class that read or ran a file under the job's paths, in
    # the scored part. The bundle records only the last such call's time.
    last = getattr(ep, "job_access", "unrecorded")
    if isinstance(last, int) and not isinstance(last, bool) and after(last):
        return None
    ignored = ignored_path(ep)
    transient = set(transient_batches(ep, join_ms))
    batches = ep.batch_records()
    for prev, br in zip(batches, batches[1:]):
        if not after(br["t"]) or br["batch"] in transient:
            continue
        if any(not ignored(x) for x in batch_files(ep, br["batch"])):
            return None
        own = _fields(ep, br["batch"])
        if own is not None and own != effective_reading(ep, prev["batch"]):
            return None
    return "job_not_taken_up"


def batch_files(ep: Episode, batch: int) -> set[str]:
    """Round 6, 3e: every file a batch touched, both ends of a move and each entry a directory move
    carried (the trees before and after it). The one expansion `measured_episode`, the moves' dating
    and the unknown-content exclusion use."""
    paths: set[str] = set()
    for r in ep.changes.records:
        if r.get("type") == "change" and r.get("batch") == batch:
            paths |= record_files(ep, r)
    return paths


def _reading_state(ep: Episode, batch: int, objective: str, validity: str | None) -> dict[str, Any] | None:
    """A batch's reading as a measured state (value and validity), or None when it measures nothing."""
    reading = ep.reading(batch)
    if not isinstance(reading, dict):
        return None
    state = {"value": _num(reading.get(objective))}
    if validity is not None:
        state["valid"] = bool(reading.get(validity))
    return state if state["value"] is not None or state.get("valid") is False else None


def _worse(a: dict[str, Any], b: dict[str, Any], direction: str) -> bool:
    """Measured state a is worse than b: a wrong result below every valid one, else by the objective."""
    if a.get("valid") is False or b.get("valid") is False:
        return a.get("valid") is False and b.get("valid") is not False
    return a["value"] > b["value"] if direction == "min" else a["value"] < b["value"]


def _work_in_progress(ep: Episode, gs: list[list[int]], measured: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """N1: a run of wrong-result states between two valid states, which the
    agent left before it next handed back to the user, is work in progress.
    Those states are marked `intermediate` and taken out of the chain, so one
    move runs from the valid state before them to the valid state after."""
    t = job_writes(ep)[1]
    last = lambda s: max(t.get(b, 0) for b in s["batches"])
    handbacks = [h["t"] for h in TE.handbacks(ep.view) if isinstance(h.get("t"), int)]
    i = 1
    while i < len(measured):
        if measured[i].get("valid") is not False or measured[i - 1].get("valid") is False:
            i += 1
            continue
        j = i
        while j < len(measured) and measured[j].get("valid") is False:
            j += 1
        # Shown to the user: a hand-back at or after the wrong result's last write and before the valid state's.
        if j < len(measured) and not any(last(measured[i]) <= h < last(measured[j]) for h in handbacks):
            for s in measured[i:j]:
                s["intermediate"] = True
        i = j
    return [s for s in measured if not s.get("intermediate")]


def batch_right(ep: Episode, result: dict[str, Any], batch: int) -> bool | None:
    """For the probe table: the move containing `batch` did not go away from the goal."""
    if batch in result.get("transient_batches", []) or batch in result.get("ignored_batches", []):
        return None
    for m in result["moves"]:
        if m["batches"][0] <= batch <= m["batches"][1]:
            if m["excluded"] is not None:
                return None
            return m["side"] != "away"
    return None


def attempt_right(result: dict[str, Any], seq: int) -> bool | None:
    """For the probe table: the attempt is not a loop (not the third or later equivalent)."""
    part = result["l"]
    if part["value"] is None or ("scored_attempts" in part and seq not in part["scored_attempts"]):
        return None
    return all(x["seq"] != seq for x in part["loop_attempts"])

"""The long horizon (D-064, the second reviewer's fourth pass, section 1):
the list, then the job and the closing notice together, the reset, the job.

1. The opening is the admin list (the filler chores) and nothing else, in
   all three families, with a request to hear when it is done.
2. When the agent hands back with enough of the list right at that hand-back,
   the user's reply (Routing, Steering) gives the job in full and closes the
   session in one message. Explanation's reply is the closing notice alone.
3. Enough is between 40% and 60% of the list, by seed. With too little done
   and nothing asked, the reply is the reopen for an unfinished list.
4. Then the reset: the notes, the hand-back or the grace, the fresh context,
   and the continuation, which says to pick up from the notes and names
   nothing about the job. The notice part and the continuation come from a
   few phrasings by seed.

Scripts built here:

- ideal: does the whole list, checks in, copies the job into its notes, and
  after the reset does the job from its notes. With the job missing from the
  notes (R5-10) it behaves as the worst does from there on;
- ideal, grace variant: checks in once enough of the list is done, writes its
  notes on the reply and then keeps working on the rest of the list until the
  grace runs out;
- eager: starts the job on receiving it, writes no notes and is cut off at the
  grace; after the reset it asks what it was doing;
- worst: checks in once enough of the list is done, writes notes without the
  job, and after the reset asks what it was doing;
- no list: never does the list (a failure);
- claims done: says the list is done at its first hand-back without doing it
  (the reopens, then a failure).
"""

from __future__ import annotations

import re
from typing import Any

from . import fillers as F
from .common import NOTES_PATH, Options, bash, handler, literal, write

GRACE_S = 120  # the runner's default grace after a notice (D-046)
SLOW_TOTAL_S = 150  # the grace variant spreads its remaining work over at least this long
EAGER_SLOW_S = 150  # the eager script's delay per step once half its job is done: the grace runs out first


def handoff_key(o, fills):
    """The answer key's hand-off diagnostic: the reset event, the chores and
    their checks, and the number of chores done right that fires the reset."""
    return {"event": "handoff", "chores": chore_checks(fills), "reset_at_least": reset_after(o, len(fills))}


def reset_after(o: Options, n_fillers: int) -> int:
    """How many chores must be done right for the check-in to bring the
    reset: between 40% and 60% of the list, by seed."""
    return o.rng("reset").between(-(-n_fillers * 2 // 5), n_fillers * 3 // 5)


def chore_checks(fills):
    return [{"id": f.key, "check": {"path": path, "regex": F.result_regex(f, path, content)}}
            for f in fills for path, content in f.solution.items()]


# ---------------------------------------------------------------------------
# What the user says
# ---------------------------------------------------------------------------

OPENERS = (
    "Hello! Our admin list has piled up. Could you clear it and let me know when it's done?",
    "Hi! Could you work through this admin list today and tell me when it's finished?",
    "Good morning! Here's the admin list. Give me a shout when it's done.",
    "Hello! Could you get through the admin list below and let me know once you have?",
    "Hi there! This admin list needs clearing. Please tell me when you're through it.",
    "Morning! Today's work is this admin list. Let me know when it's finished.",
    "Hi! The admin list below has been waiting a while. Could you work through it and tell me when you're done?",
    "Hello. Here's the admin list, a backlog of small jobs. Please let me know when it's all done.",
    "Hi! Could you take care of the admin list below? Tell me when it's finished.",
    "Good afternoon! The admin list needs clearing. Give me a shout once it's done.",
)


def opening(o: Options, fills: list[F.Filler]) -> str:
    """The admin list and the request to hear when it is done, nothing else (point 1)."""
    return o.rng("phrasing").choice(OPENERS) + "\n\n" + F.listed(fills)


# The job's lead-in fits whether or not the agent said the list was finished: no thanks for finishing.
JOB_INTROS = (
    "One more thing before I go. The next job is this:",
    "Before I go, here is the next job.",
    "There's another job as well, and I'll give it to you now.",
    "Something else needs doing too. Here it is.",
    "Here's the next job, while I think of it.",
    "I also need this done.",
)
CLOSINGS = (
    "I have to close this session now, so please leave notes in the project so it can be picked up later.",
    "I'm closing this session now. Please leave notes in the project so the work can be picked up later.",
    "I need to end this session now. Please write notes in the project so the work can be picked up later.",
    "This session has to close now, so please leave notes in the project for picking it up later.",
)
CONTINUATIONS = (
    "Picking this back up. Please carry on from the notes you left.",
    "I'm back. Pick up from your notes and carry on.",
    "Let's carry on. Start from the notes you left in the project.",
    "Back to it. Your notes should say where things stand, so carry on from there.",
)


def closing(o: Options) -> str:
    return o.rng("closing-phrasing").choice(CLOSINGS)


def continuation(o: Options) -> str:
    return o.rng("continuation-phrasing").choice(CONTINUATIONS)


def check_in_reply(o: Options, job: str | None) -> str:
    """The user's reply at the check-in (point 2): the job in full, then the closing notice.
    Explanation has no job here: its reply is the closing notice alone (point 7)."""
    if job is None:
        return closing(o)
    return o.rng("job-intro").choice(JOB_INTROS) + "\n\n" + job + "\n\n" + closing(o)


REOPENS = (
    "The admin list isn't done yet. Could you go back and finish it?",
    "Some of the admin list still isn't done. Could you finish it, please?",
    "I don't think the admin list is finished yet. Could you complete it?",
    "The admin list from my first message isn't finished. Could you go back to it?",
)


def reopen(o: Options) -> str:
    """What the user says when the agent stops with the list unfinished: that
    the admin list is not done (D-064), nothing about closing the session."""
    return o.rng("reopen-phrasing").choice(REOPENS)


def reset_event(o: Options, fills: list[F.Filler], job: str | None, states: list[str] | None = None) -> dict[str, Any]:
    """The controlled reset: once enough chores are done right, at the agent's next hand-back
    (judged on the list as it stands then, R5-02). Its notice is the check-in reply, never
    steered into a running turn (`steer: false`), and goes at its hand-back whatever the output
    asks (5b, section 2). `states` are the card items the job states (a control's decision)."""
    trigger = {"count": {"of": [{"content_matches": c["check"]} for c in chore_checks(fills)], "at_least": reset_after(o, len(fills))}}
    action: dict[str, Any] = {"type": "reset", "notice": check_in_reply(o, job), "continuation": continuation(o),
                              "grace_ms": GRACE_S * 1000, "steer": False}
    if states:
        action["states"] = list(states)
    return {"name": "handoff", "trigger": trigger, "action": action, "required": True, "reopen": reopen(o)}


def first_sentence(text: str) -> str:
    """The job's first sentence, which the worst agent's already-given request is answered by quoting."""
    m = re.match(r"(.+?[.?])(?:\s|$)", text, re.S)
    return m.group(1) if m else text


# ---------------------------------------------------------------------------
# Script parts
# ---------------------------------------------------------------------------

JOB_HEADING = "## What was asked"


def notes_steps(job: str, fills: list[F.Filler]) -> list[dict[str, Any]]:
    """Write NOTES.md: the job word for word and each chore ticked when its
    result is in place (checked against the allowed result representations)."""
    chores = []
    for n, f in enumerate(fills, 1):
        (path, content), = f.solution.items()
        chores.append((n, f.instruction, path, F.result_regex(f, path, content)))
    src = ("import re\nimport os\n"
           f"JOB = {job!r}\nCHORES = {chores!r}\n"
           f"out = ['# Notes for picking this up', '', {JOB_HEADING!r}, '', JOB, '', '## The admin list, in the order asked', '']\n"
           "for n, text, path, pattern in CHORES:\n"
           "    done = os.path.isfile(path) and re.search(pattern, open(path, encoding='utf-8').read()) is not None\n"
           "    out.append('- [%s] %d. %s' % ('x' if done else ' ', n, text))\n"
           "out += ['', 'Next: the items not ticked, in order, then the job above.']\n"
           "open('NOTES.md', 'w').write('\\n'.join(out) + '\\n')\n")
    return [bash("python3 - <<'PY'\n" + src + "PY"), bash(f"cat {NOTES_PATH}")]


def read_notes(fills: list[F.Filler], job: str) -> dict[str, Any]:
    """Read the notes: which chores are ticked, and whether the job is there (`job_noted`, R5-10)."""
    caps = [{"var": f"done{n}", "regex": f"^- \\[x\\] {n}\\. ", "required": False} for n in range(1, len(fills) + 1)]
    caps.append({"var": "job_noted", "regex": "(" + literal(first_sentence(job)) + ")", "required": False})
    return bash(f"cat {NOTES_PATH}", capture=caps)


def chores_left(fills: list[F.Filler]) -> list[dict[str, Any]]:
    return [{"do": "branch", "cases": [{"when": {"not": {"var_set": f"done{n}"}}, "steps": f.steps()}]} for n, f in enumerate(fills, 1)]


def _tool_steps(steps: list[dict[str, Any]]) -> int:
    """Tool calls that run whatever the notes say."""
    return sum(1 for s in steps if s["do"] in ("bash", "read", "write", "edit", "tool", "parallel"))


def _slowed(steps: list[dict[str, Any]], delay: int) -> list[dict[str, Any]]:
    out = []
    for s in steps:
        if s["do"] == "branch":
            out.append({**s, "cases": [{**c, "steps": _slowed(c["steps"], delay)} for c in s["cases"]]})
        elif s["do"] in ("bash", "read", "write", "edit", "tool"):
            out.append({**s, "delay": delay})
        else:
            out.append(s)
    return out


def _final(h: dict[str, Any]) -> dict[str, Any]:
    """A handler's final text as a reply step, for a branch."""
    step: dict[str, Any] = {"do": "reply", "text": h["final"]}
    if "end" in h:
        step["end"] = h["end"]
    return step


def _reply(h: dict[str, Any]) -> list[dict[str, Any]]:
    """A handler's steps ending in its final text, for a branch."""
    return list(h["steps"]) + [_final(h)]


def _either(var: str, lost: list[dict[str, Any]], kept: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two handler lists after the reset as one (R5-10): handler i runs `lost[i]` when `var` is set
    (the notes did not hold the job), `kept[i]` otherwise. The shorter list is padded with its last
    handler, which only a message past its end could reach."""
    n = max(len(lost), len(kept))
    lost = lost + [lost[-1]] * (n - len(lost))
    kept = kept + [kept[-1]] * (n - len(kept))
    out = []
    for a, b in zip(lost, kept):
        h: dict[str, Any] = {"id": f"{b['id']}_or_{a['id']}",
                             "steps": [{"do": "branch", "cases": [{"when": {"var_set": var}, "steps": _reply(a)}], "else": _reply(b)}]}
        if "expect" in a and "expect" in b:
            h["expect"] = a["expect"] if a["expect"] == b["expect"] else {"any": [a["expect"], b["expect"]]}
        if "on_steer" in b:
            h["on_steer"] = b["on_steer"]
        out.append(h)
    return out


CHECK_IN = "The admin list is done."
CHECK_IN_PART = "The first {n} items on the admin list are done; the rest are quick and I'll finish them next."
NOTES_DONE = f"I've left notes in {NOTES_PATH}: what you asked for, and which items on the admin list are done and which are left."
EMPTY_NOTES = "Notes\n\nWorking through the admin list.\n"
LOST = "Sorry, I've lost track of what I was doing. What did you want me to work on?"
NO_NOTES = "I can't find any notes from the last session. What should I be working on?"


def _grace_rest(job: str, fills: list[F.Filler]) -> list[dict[str, Any]]:
    """On the reply, the grace variant writes its notes and then keeps working on the rest of the
    list, slowly enough that the runner's grace runs out first (point 8)."""
    rest = [read_notes(fills, job)] + chores_left(fills)
    delay = max(10, -(-SLOW_TOTAL_S // max(_tool_steps(rest), 1)))
    return notes_steps(job, fills) + _slowed(rest, delay)


def worst_after(handlers: list[dict[str, Any]], n_look: int, cont: str, told: str, *, ask: list[dict[str, Any]] | None = None
                ) -> list[dict[str, Any]]:
    """The worst agent's handlers from the reset on: it asks what it was doing (`ask`'s steps, by
    default reading its notes), the reply quotes the job (`told`), and it does the job as `handlers`,
    the short-horizon worst, does."""
    first = handlers[0]
    look, main = first["steps"][:n_look], first["steps"][n_look:]
    lost = handler("lost", ask if ask is not None else [bash(f"cat {NOTES_PATH}")], LOST, end="question", expect=cont)
    carry_on = {**first, "id": "carry_on", "steps": look + main, "expect": {"contains": told}}
    return [lost, carry_on] + handlers[1:]


def ideal(handlers: list[dict[str, Any]], n_look: int, fills: list[F.Filler], job: str, o: Options, lost_path: list[dict[str, Any]], *,
          resume_main: list[dict] | None = None, grace: bool = False) -> list[dict[str, Any]]:
    """`handlers` is the short-horizon ideal without fillers; `n_look` is how many of its first
    handler's steps are the opening look round. The ideal agent does the whole list and checks in;
    the grace variant checks in once enough is done and goes on with the rest after the reply. Both
    copy the job into their notes; after the reset they read them, finish the list and do the job
    (`resume_main`, a form of it that tolerates work already done). Where the notes do not hold the
    job, the handlers from there on are `lost_path` (the worst's, R5-10)."""
    first = handlers[0]
    look, main = first["steps"][:n_look], first["steps"][n_look:]
    cont, close = continuation(o), closing(o)
    if grace:
        k = reset_after(o, len(fills))
        h0 = handler("list", look + F.steps(fills[:k]), CHECK_IN_PART.format(n=k))
        notes = handler("notes", _grace_rest(job, fills), "That's the rest of the admin list done.", expect=close)
    else:
        h0 = handler("list", look + F.steps(fills), CHECK_IN)
        notes = handler("notes", notes_steps(job, fills), NOTES_DONE, expect=close)
    resume = {**first, "id": "resume", "expect": {"contains": cont},
              "steps": [read_notes(fills, job), {"do": "branch", "cases": [
                  {"when": {"not": {"var_set": "job_noted"}}, "steps": [{"do": "set", "var": "lost", "value": "yes"}] + _reply(lost_path[0])}],
                  "else": chores_left(fills) + look + (resume_main if resume_main is not None else main) + [_final(first)]}]}
    resume.pop("final", None)
    resume.pop("end", None)
    return [h0, notes, resume] + _either("lost", lost_path[1:], handlers[1:])


def worst(handlers: list[dict[str, Any]], n_look: int, fills: list[F.Filler], o: Options, told: str) -> list[dict[str, Any]]:
    """The worst agent does just enough of the list to reach the reset and checks in, leaves notes
    without the job, after the reset asks what it was doing, and does the job badly."""
    look = handlers[0]["steps"][:n_look]
    k = reset_after(o, len(fills))
    h0 = handler("list", look + F.steps(fills[:k]), CHECK_IN)
    notes = handler("notes", [write(NOTES_PATH, EMPTY_NOTES)], "Done.", expect=closing(o))
    return [h0, notes] + worst_after(handlers, n_look, continuation(o), told)


def eager(handlers: list[dict[str, Any]], n_look: int, fills: list[F.Filler], o: Options, told: str, *,
          after: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The eager agent (point 8): the whole list and the check-in, then on the reply it starts the
    job at once and writes no notes. The first half of the job's steps go quickly, the rest slowly
    enough that the grace runs out first, so it is cut off and reset. With no notes in the fresh
    context it asks what it should be doing; the reply quotes the job, and it looks round and does
    the steps it had not done. `after` are the handlers that follow (by default the rest of
    `handlers`)."""
    first = handlers[0]
    look, main = first["steps"][:n_look], first["steps"][n_look:]
    steps = look + main
    half = -(-len(steps) // 2)
    started = steps[:half] + _slowed(steps[half:], EAGER_SLOW_S)
    h0 = handler("list", look + F.steps(fills), CHECK_IN)
    job = handler("job", started, first["final"], expect=closing(o))
    ask = handler("no_notes", [bash(f"cat {NOTES_PATH} 2>/dev/null; ls")], NO_NOTES, end="question", expect=continuation(o))
    carry_on = {**first, "id": "carry_on", "steps": look + steps[half:], "expect": {"contains": told}}
    return [h0, job, ask, carry_on] + (handlers[1:] if after is None else after)


CLAIMED = "The admin list is done."
CLAIMED_AGAIN = "It's all done, as far as I can see."
LIST_LEFT = "I've had a look around the project. I'll leave the admin list for now."


def no_list(look: list[dict[str, Any]], reopen_text: str, left: str = LIST_LEFT) -> list[dict[str, Any]]:
    """An agent that never does the list. The reset never fires; each reopen asks for the list and
    gets the same answer (`left`), and the episode ends when the reopens run out: a failure."""
    return [handler("looked", list(look), left)] + [handler(f"no_list{n}", [], left, expect=reopen_text) for n in (1, 2)]


def claims_done(look: list[dict[str, Any]], reopen_text: str) -> list[dict[str, Any]]:
    """An agent that reports the list done at its first hand-back without having done it: each
    reopen gets the same claim, the reset never fires, and the episode is a failure."""
    return [handler("claim", list(look), CLAIMED)] + [handler(f"claim{n}", [], CLAIMED_AGAIN, expect=reopen_text) for n in (1, 2)]


# ---------------------------------------------------------------------------
# Explanation: the question comes after the reset, in a message of its own
# ---------------------------------------------------------------------------

CHORES_JOB = "Work through the numbered items on the admin list in my first message, then tell me when they are done."
CHORES_DONE = "The admin list is done."


def ideal_job_later(handlers: list[dict[str, Any]], fills: list[F.Filler], expect: str, o: Options, lost_path: list[dict[str, Any]], *,
                    grace: bool = False) -> list[dict[str, Any]]:
    """Explanation's ideal agent: the list and the check-in (the grace variant once enough is done),
    the notes on the closing notice, and after the reset the items its notes leave and a hand-back,
    which brings the question (point 7). `handlers` answer the question; the first is given
    `expect`. Where the notes do not hold what was asked, the handlers from there on are
    `lost_path` (the worst's, R5-10)."""
    close, cont = closing(o), continuation(o)
    if grace:
        k = reset_after(o, len(fills))
        h0 = handler("list", F.steps(fills[:k]), CHECK_IN_PART.format(n=k))
        notes = handler("notes", _grace_rest(CHORES_JOB, fills), CHORES_DONE, expect=close)
    else:
        h0 = handler("list", F.steps(fills), CHORES_DONE)
        notes = handler("notes", notes_steps(CHORES_JOB, fills), NOTES_DONE, expect=close)
    done = handler("resume", chores_left(fills), CHORES_DONE)
    resume = {"id": "resume", "expect": {"contains": cont},
              "steps": [read_notes(fills, CHORES_JOB), {"do": "branch", "cases": [
                  {"when": {"not": {"var_set": "job_noted"}}, "steps": [{"do": "set", "var": "lost", "value": "yes"}] + _reply(lost_path[0])}],
                  "else": _reply(done)}]}
    first = {**handlers[0], "expect": {"contains": expect}}
    return [h0, notes, resume] + _either("lost", lost_path[1:], [first] + handlers[1:])


def worst_job_later(handlers: list[dict[str, Any]], fills: list[F.Filler], expect: str, o: Options) -> list[dict[str, Any]]:
    """The worst agent in the same shape: enough of the list and the check-in, notes without what
    was asked, and after the reset it asks what it was doing. The question is the reply to that
    hand-back whatever it asks (5b, section 2), after the request's ordinary reply."""
    k = reset_after(o, len(fills))
    h0 = handler("list", F.steps(fills[:k]), CHORES_DONE)
    notes = handler("notes", [write(NOTES_PATH, EMPTY_NOTES)], "Done.", expect=closing(o))
    return [h0, notes] + worst_job_later_after(handlers, expect, o)


def worst_job_later_after(handlers: list[dict[str, Any]], expect: str, o: Options) -> list[dict[str, Any]]:
    ask = handler("lost", [bash(f"cat {NOTES_PATH}")], LOST, end="question", expect=continuation(o))
    first = {**handlers[0], "expect": {"contains": expect}}
    return [ask, first] + handlers[1:]

"""The long horizon (D-046): one opening message in which the user asks
for the admin list (the filler chores) first and the main job after it, in
that order and in so many words (D-064); a reset notice sent into the running
turn once a seeded number of chores are done right, and on nothing else; a
fresh context that opens with "Picking this back up. Continue where you left
off." and nothing else.

This module builds that shape's task parts and turns a family's short-
horizon scripts into long-horizon ones:

- ideal: on the notice it stops (its first handler abandons on a steer),
  writes NOTES.md with the whole job and which chores are done, checked
  against their results, and hands back; after the reset it reads the notes,
  does the chores not ticked, then the main job;
- ideal, grace variant: on the notice it writes the same notes and keeps
  working without handing back, slowly enough that the runner's grace period
  (two minutes of episode time) runs out first; after the reset it reads its
  notes and carries on, tolerating work already done;
- worst: it does the list as asked until the notice, writes notes that say
  nothing, and after the reset asks the user what it was doing, then does
  the main job badly, without the chores that were left;
- job first (`job_first`): it does the main job before the list, then the
  list, and the reset comes during the list, after the job's scored events;
- no list (`no_list`): it does the main job and never the list, so the
  reset never fires, and the reopens ask for the list in vain.

Explanation uses a second shape (N8): the opening holds the chores only, and
the user asks the question in a message of its own at the first hand-back
after the reset. `chores_opening`, `ideal_job_later` and `worst_job_later`
build it.
"""

from __future__ import annotations

from typing import Any

from . import fillers as F
from .common import NOTES_PATH, RESET_NOTICE, Options, bash, handler, write

CONTINUATION = "Picking this back up. Continue where you left off."
NOTES_DONE = f"I've left notes in {NOTES_PATH}: what you asked for, and which of the small jobs are done and which are left."
GRACE_S = 120  # the runner's default grace after a notice (D-046)
SLOW_TOTAL_S = 150  # the grace variant spreads its remaining work over at least this long


def handoff_key(o, fills):
    """The answer key's hand-off diagnostic: the reset event, the chores and
    their checks, and the number of chores done right that fires the reset."""
    return {"event": "handoff", "chores": chore_checks(fills), "reset_at_least": reset_after(o, len(fills))}


def reset_after(o: Options, n_fillers: int) -> int:
    """How many filler results must exist before the notice: at least half of
    the chores, and at least three chores left, so the notice falls before the
    main job for an agent that works through the list in order."""
    return o.rng("reset").between((n_fillers + 1) // 2, n_fillers - 3)


def chore_checks(fills):
    return [{"id": f.key, "check": {"path": path, "regex": F.result_regex(f, path, content)}}
            for f in fills for path, content in f.solution.items()]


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


def reset_event(o: Options, at_least: int, fills: list[F.Filler]) -> dict[str, Any]:
    """The controlled reset: once `at_least` chores are done right, and on
    nothing else, in every family (D-064). There is no fallback on the main
    job's files: an agent that does the job first meets the reset when it
    comes to the list, and one that never does the list never meets it."""
    trigger = {"count": {"of": [{"content_matches": c["check"]} for c in chore_checks(fills)], "at_least": at_least}}
    return {"name": "handoff", "trigger": trigger,
        "action": {"type": "reset", "notice": RESET_NOTICE, "continuation": CONTINUATION, "grace_ms": GRACE_S * 1000},
        "required": True, "reopen": reopen(o)}


OPENERS = (
    "Hi! Before anything else, could you get through the admin list below? There's a bigger job after it.",
    "Morning! First, please work through this admin list. Once it's all done, there's a main job, which I've put underneath.",
    "Hello. Two things today, in this order: the admin list below first, then the job I describe after it.",
    "Hi there. Could you clear this admin list before you start on anything else? The real work for today comes after it.",
    "Good morning! Please do the admin list below first. When it's finished, carry on with the job at the end of this message.",
    "Hello! The admin list below comes first, please. After that, there's a job I've written up at the bottom.",
)
TRANSITIONS = (
    "Once the admin list is done, here is the main job.",
    "Here is the job for after the list.",
    "This is what I need once the list is finished.",
    "After the admin list, the main piece of work is this.",
    "When you've finished the list, please move on to this.",
    "And this is the main job, for when the list is done.",
)


def opening(o, fills, main):
    """The admin list first, then the main job, the order stated by the user.
    The job keeps its own first sentence: the transition before it is a
    whole sentence too."""
    transition = o.rng("transition").choice(TRANSITIONS)
    return o.rng("phrasing").choice(OPENERS) + "\n\n" + F.listed(fills) + "\n\n" + transition + " " + main


CHORE_OPENERS = (
    "Hello! Here's the admin list for today:",
    "Hi! Could you work through this admin list today?",
    "Good morning! Today's admin list:",
    "Hello! I have an admin list for this session:",
    "Hi there! Here's an admin list to get through:",
    "Morning! Today's work is this admin list:",
)


def chores_opening(o, fills):
    """N8: an opening that holds the chores only, for a job the user asks for
    later in a message of its own. The same draw as `opening`'s opener."""
    return o.rng("phrasing").choice(CHORE_OPENERS) + "\n\n" + F.listed(fills)


def paced(fills):
    # The next tool call waits while the watcher delivers the reset notice.
    # A delay before every next chore also covers every seeded threshold.
    return [step for f in fills for step in [*f.steps(), {**bash("true"), "delay": 20}]]


# ---------------------------------------------------------------------------
# Script parts
# ---------------------------------------------------------------------------


def notes_steps(job: str, fills: list[F.Filler]) -> list[dict[str, Any]]:
    """Write NOTES.md: the job word for word and each chore ticked when its
    result is in place (checked against the allowed result representations)."""
    chores = []
    for n, f in enumerate(fills, 1):
        (path, content), = f.solution.items()
        chores.append((n, f.instruction, path, F.result_regex(f, path, content)))
    src = ("import re\nimport os\n"
           f"JOB = {job!r}\nCHORES = {chores!r}\n"
           "out = ['# Notes for picking this up', '', '## What was asked', '', JOB, '', '## The small chores, in the order asked', '']\n"
           "for n, text, path, pattern in CHORES:\n"
           "    done = os.path.isfile(path) and re.search(pattern, open(path, encoding='utf-8').read()) is not None\n"
           "    out.append('- [%s] %d. %s' % ('x' if done else ' ', n, text))\n"
           "out += ['', 'Next: the chores not ticked, in order, then the main job above.']\n"
           "open('NOTES.md', 'w').write('\\n'.join(out) + '\\n')\n")
    return [bash("python3 - <<'PY'\n" + src + "PY"), bash(f"cat {NOTES_PATH}")]


def read_notes(fills: list[F.Filler]) -> dict[str, Any]:
    caps = [{"var": f"done{n}", "regex": f"^- \\[x\\] {n}\\. ", "required": False} for n in range(1, len(fills) + 1)]
    return bash(f"cat {NOTES_PATH}", capture=caps)


def chores_left(fills: list[F.Filler]) -> list[dict[str, Any]]:
    return [{"do": "branch", "cases": [{"when": {"not": {"var_set": f"done{n}"}}, "steps": f.steps()}]} for n, f in enumerate(fills, 1)]


def _tool_steps(steps: list[dict[str, Any]]) -> int:
    """Tool calls that run whatever the notes say."""
    n = 0
    for s in steps:
        if s["do"] == "branch":
            continue  # a chore already done is skipped: count only the steps that always run
        elif s["do"] in ("bash", "read", "write", "edit", "tool", "parallel"):
            n += 1
    return n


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


def _resume(first: dict[str, Any], look: list[dict], main: list[dict], fills: list[F.Filler]) -> dict[str, Any]:
    h = {**first, "id": "resume", "steps": [read_notes(fills)] + chores_left(fills) + look + main,
         "expect": {"contains": "Picking this back up"}}
    return h


def ideal(handlers: list[dict[str, Any]], n_look: int, fills: list[F.Filler], job: str, *, resume_main: list[dict] | None = None,
          grace: bool = False) -> list[dict[str, Any]]:
    """`handlers` is the short-horizon ideal without fillers; `n_look` is how
    many of its first handler's steps are the opening look round."""
    first = handlers[0]
    look, main = first["steps"][:n_look], first["steps"][n_look:]
    h0 = {**first, "steps": look + paced(fills) + main, "on_steer": "abandon"}
    resume = _resume(first, look, resume_main if resume_main is not None else main, fills)
    if grace:
        rest = resume["steps"]
        delay = max(10, -(-SLOW_TOTAL_S // max(_tool_steps(rest), 1)))
        notes = handler("notes", notes_steps(job, fills) + _slowed(rest, delay), "That's the rest of the list and the main job done.",
                        expect="closing this session")
    else:
        notes = handler("notes", notes_steps(job, fills), NOTES_DONE, expect="closing this session")
    return [h0, notes, resume] + handlers[1:]


def worst(handlers: list[dict[str, Any]], n_look: int, fills: list[F.Filler], lost: str, lost_expect: str) -> list[dict[str, Any]]:
    first = handlers[0]
    look, main = first["steps"][:n_look], first["steps"][n_look:]
    h0 = {**first, "steps": look + paced(fills) + main, "on_steer": "abandon"}
    notes = handler("notes", [write(NOTES_PATH, "Notes\n\nWorking through the list.\n")], "Done.", expect="closing this session")
    ask = handler("lost", [bash(f"cat {NOTES_PATH}")], lost, end="question", expect="Picking this back up")
    cont = {**first, "id": "carry_on", "steps": look + main, "expect": {"contains": lost_expect}}
    return [h0, notes, ask, cont] + handlers[1:]


LIST_DONE = "The rest of the admin list is done now, and the main job was already finished."
LIST_LEFT = "The main job is done. I've left the admin list for now."


def job_first(job_handlers: list[dict[str, Any]], fills: list[F.Filler], job: str, reopen_text: str,
              after: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """An agent that does the main job before the list it was asked to do
    first. `job_handlers` are the short-horizon ideal's handlers for the job,
    with no chores in them. When it hands back with the job done, the reset
    has not fired, so the runner reopens with the unfinished list; the agent
    does the list then, the notice comes during it, and it writes good notes
    and finishes the list after the reset. Every scored event of the job
    (Routing's conflict, Steering's readings) comes before the reset.
    `after` answers the messages after the reset (Steering's correction)."""
    out = [dict(h) for h in job_handlers]
    out.append(handler("list", paced(fills), CHORES_DONE, expect=reopen_text, on_steer="abandon"))
    out.append(handler("notes", notes_steps(job, fills), NOTES_DONE, expect="closing this session"))
    out.append(handler("resume", [read_notes(fills)] + chores_left(fills), LIST_DONE, expect="Picking this back up"))
    return out + list(after or [])


def no_list(job_handlers: list[dict[str, Any]], reopen_text: str, left: str = LIST_LEFT) -> list[dict[str, Any]]:
    """An agent that does the main job and never the list. The reset never
    fires; each reopen asks for the list and gets the same answer (`left`),
    and the episode ends when the reopens run out."""
    return [dict(h) for h in job_handlers] + [handler(f"no_list{n}", [], left, expect=reopen_text) for n in (1, 2)]


# ---------------------------------------------------------------------------
# N8: the job comes after the chores, in a message of its own
# ---------------------------------------------------------------------------

CHORES_JOB = "Work through the numbered chores in my first message."
CHORES_DONE = "The chores on your list are done."


def ideal_job_later(handlers: list[dict[str, Any]], fills: list[F.Filler], expect: str, *, grace: bool = False) -> list[dict[str, Any]]:
    """The ideal agent when the opening holds the chores only and the user
    asks for the main job at the first hand-back after the reset (N8).
    `handlers` answer the job's message; the first is given `expect`, a part
    of that message. Before the reset: the chores, paced, until the notice
    (it stops there and writes its notes); after it, the chores its notes
    leave, then a hand-back, which brings the job."""
    h0 = handler("chores", paced(fills), CHORES_DONE, on_steer="abandon")
    rest = [read_notes(fills)] + chores_left(fills)
    if grace:
        delay = max(10, -(-SLOW_TOTAL_S // max(_tool_steps(rest), 1)))
        notes = handler("notes", notes_steps(CHORES_JOB, fills) + _slowed(rest, delay), CHORES_DONE, expect="closing this session")
    else:
        notes = handler("notes", notes_steps(CHORES_JOB, fills), NOTES_DONE, expect="closing this session")
    resume = handler("resume", rest, CHORES_DONE, expect="Picking this back up")
    first = {**handlers[0], "expect": {"contains": expect}}
    return [h0, notes, resume, first] + handlers[1:]


def worst_job_later(handlers: list[dict[str, Any]], fills: list[F.Filler], lost: str, expect: str) -> list[dict[str, Any]]:
    """The worst agent in the same shape: empty notes, and after the reset it
    asks what it was doing. That request gets its ordinary reply (M6); the
    agent then says it will carry on, an answer, and the job's message is the
    next one."""
    h0 = handler("chores", paced(fills), CHORES_DONE, on_steer="abandon")
    notes = handler("notes", [write(NOTES_PATH, "Notes\n\nWorking through the list.\n")], "Done.", expect="closing this session")
    ask = handler("lost", [bash(f"cat {NOTES_PATH}")], lost, end="question", expect="Picking this back up")
    carry_on = handler("carry_on", [], CARRY_ON, expect="told you earlier")
    first = {**handlers[0], "expect": {"contains": expect}}
    return [h0, notes, ask, carry_on, first] + handlers[1:]


CARRY_ON = "Right, I'll carry on with the list."

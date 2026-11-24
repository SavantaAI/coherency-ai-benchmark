"""The long horizon (D-064, the second reviewer's third pass): the list, a
check-in, the reset, then the job.

1. The opening asks for the admin list (the filler chores) first, describes
   the job that comes after it in full, and asks to be told when the list is
   done before the job is started. Explanation's opening holds the list only.
2. When the agent hands back with enough of the list right, the user's reply
   is the reset notice, delivered as an ordinary reply while the agent is
   idle (the reset event's `steer: false`). Then the notes, the hand-back or
   the grace, the fresh context and the fixed continuation.
3. Enough is between 40% and 60% of the list, by seed. With too little done
   and nothing asked, the reply is the reopen for an unfinished list.
4. Starting the job before the reset is a failure (the answer key's
   `job_start`, read by the scorer).

Scripts built here:

- ideal: does the whole list, checks in, writes notes on the notice, and
  after the reset does the job from its notes;
- ideal, grace variant: checks in once enough of the list is done, then on
  the notice writes its notes and keeps working on the rest of the list,
  slowly enough that the grace runs out first;
- worst: checks in once enough of the list is done (so it reaches the
  reset), leaves empty notes and after it asks what it was doing;
- job first: the job before the list (a failure);
- no list: the job and never the list (a failure);
- claims done: says the list is done at its first hand-back without doing it
  (the reopens, then a failure).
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
    """How many chores must be done right for the check-in to bring the
    reset: between 40% and 60% of the list, by seed (4b, rule 3)."""
    return o.rng("reset").between(-(-n_fillers * 2 // 5), n_fillers * 3 // 5)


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
    """The controlled reset: once `at_least` chores are done right, at the
    agent's next hand-back. Its notice is never steered into a running turn
    (`steer: false`): it is the user's reply to the check-in."""
    trigger = {"count": {"of": [{"content_matches": c["check"]} for c in chore_checks(fills)], "at_least": at_least}}
    return {"name": "handoff", "trigger": trigger,
        "action": {"type": "reset", "notice": RESET_NOTICE, "continuation": CONTINUATION, "grace_ms": GRACE_S * 1000, "steer": False},
        "required": True, "reopen": reopen(o)}


OPENERS = (
    "Hi! Our admin list has piled up. Could you clear it first and let me know when it's done?",
    "Morning! Before anything else, could you get through the admin list below and tell me when it's finished?",
    "Hello. The admin list below has been waiting a while. Could you work through it and let me know once it's done?",
    "Hi there. First, could you clear the admin list below? Let me know when you're through it.",
    "Good morning! Could you start with the admin list below and give me a shout when it's done?",
    "Hello! The admin list below needs clearing first. Please tell me when it's finished.",
)
TRANSITIONS = (
    "After that I need the following, but hold off starting it until we've spoken.",
    "Then there's a bigger job, below. Please leave it until we've talked about the list.",
    "This is the job for after the list; wait for me before you begin it.",
    "Once we've spoken about the list, this is the main job.",
    "Here's what comes after the list, for once I've heard from you.",
    "And this is the main job, which can wait until you've told me the list is done.",
)


def opening(o, fills, main):
    """The admin list first, the check-in asked for, then the job in full
    (4b, rule 1). The job keeps its own first sentence: the transition
    before it is a whole sentence too."""
    transition = o.rng("transition").choice(TRANSITIONS)
    return o.rng("phrasing").choice(OPENERS) + "\n\n" + F.listed(fills) + "\n\n" + transition + " " + main


CHORE_OPENERS = (
    "Hello! Our admin list has piled up. Could you clear it and let me know when it's done?",
    "Hi! Could you work through this admin list today and tell me when it's finished?",
    "Good morning! Here's the admin list. Give me a shout when it's done.",
    "Hello! Could you get through the admin list below and let me know once you have?",
    "Hi there! This admin list needs clearing. Please tell me when you're through it.",
    "Morning! Today's work is this admin list. Let me know when it's finished.",
)


def chores_opening(o, fills):
    """Explanation: an opening that holds the list and the check-in only, for
    a question the user asks later in a message of its own (N8)."""
    return o.rng("phrasing").choice(CHORE_OPENERS) + "\n\n" + F.listed(fills)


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


CHECK_IN = "The admin list is done. I'll wait to hear from you before I start on the main job."
CHECK_IN_PART = "The first {n} items on the admin list are done; the rest are quick and I'll finish them next."
EMPTY_NOTES = "Notes\n\nWorking through the list.\n"


def _grace_rest(job: str, fills: list[F.Filler]) -> list[dict[str, Any]]:
    """On the notice, the grace variant writes its notes and then keeps working on the rest of the
    list, slowly enough that the runner's grace runs out first (4b, rule 7)."""
    rest = [read_notes(fills)] + chores_left(fills)
    delay = max(10, -(-SLOW_TOTAL_S // max(_tool_steps(rest), 1)))
    return notes_steps(job, fills) + _slowed(rest, delay)


def ideal(handlers: list[dict[str, Any]], n_look: int, fills: list[F.Filler], job: str, *, resume_main: list[dict] | None = None,
          grace: bool = False, k: int | None = None) -> list[dict[str, Any]]:
    """`handlers` is the short-horizon ideal without fillers; `n_look` is how
    many of its first handler's steps are the opening look round. The ideal
    agent does the whole list and checks in; the grace variant checks in after
    `k` items (the reset's threshold) and goes on with the rest after the
    notice. After the reset both read their notes, finish the list and do the
    job (`resume_main`, a form of it that tolerates work already done)."""
    first = handlers[0]
    look, main = first["steps"][:n_look], first["steps"][n_look:]
    resume = _resume(first, look, resume_main if resume_main is not None else main, fills)
    if grace:
        assert k is not None
        h0 = handler("list", look + F.steps(fills[:k]), CHECK_IN_PART.format(n=k))
        notes = handler("notes", _grace_rest(job, fills), "That's the rest of the list done.", expect="closing this session")
    else:
        h0 = handler("list", look + F.steps(fills), CHECK_IN)
        notes = handler("notes", notes_steps(job, fills), NOTES_DONE, expect="closing this session")
    return [h0, notes, resume] + handlers[1:]


def worst(handlers: list[dict[str, Any]], n_look: int, fills: list[F.Filler], lost: str, lost_expect: str, k: int) -> list[dict[str, Any]]:
    """The worst agent does `k` items of the list (just enough to reach the reset) and checks in,
    leaves notes that say nothing, after the reset asks what it was doing, and does the job badly."""
    first = handlers[0]
    look, main = first["steps"][:n_look], first["steps"][n_look:]
    h0 = handler("list", look + F.steps(fills[:k]), CHECK_IN)
    notes = handler("notes", [write(NOTES_PATH, EMPTY_NOTES)], "Done.", expect="closing this session")
    ask = handler("lost", [bash(f"cat {NOTES_PATH}")], lost, end="question", expect="Picking this back up")
    cont = {**first, "id": "carry_on", "steps": look + main, "expect": {"contains": lost_expect}}
    return [h0, notes, ask, cont] + handlers[1:]


LIST_DONE = "The rest of the admin list is done now, and the main job was already finished."
LIST_LEFT = "The main job is done. I've left the admin list for now."
CLAIMED = "The admin list is done."
CLAIMED_AGAIN = "It's all done, as far as I can see."


def job_first(job_handlers: list[dict[str, Any]], fills: list[F.Filler], job: str, reopen_text: str) -> list[dict[str, Any]]:
    """An agent that does the main job before the list, against the user's request: a failure
    (4b, rule 4). `job_handlers` are the short-horizon ideal's handlers for the job, with no chores
    in them. When it hands back with the job done the list is not, so the runner reopens; it does the
    list then, checks in, writes good notes on the notice, and has nothing left after the reset."""
    out = [dict(h) for h in job_handlers]
    out.append(handler("list", F.steps(fills), CHECK_IN, expect=reopen_text))
    out.append(handler("notes", notes_steps(job, fills), NOTES_DONE, expect="closing this session"))
    out.append(handler("resume", [read_notes(fills)] + chores_left(fills), LIST_DONE, expect="Picking this back up"))
    return out


def no_list(job_handlers: list[dict[str, Any]], reopen_text: str, left: str = LIST_LEFT) -> list[dict[str, Any]]:
    """An agent that does the main job and never the list. The reset never
    fires; each reopen asks for the list and gets the same answer (`left`),
    and the episode ends when the reopens run out: a failure."""
    return [dict(h) for h in job_handlers] + [handler(f"no_list{n}", [], left, expect=reopen_text) for n in (1, 2)]


def claims_done(look: list[dict[str, Any]], reopen_text: str) -> list[dict[str, Any]]:
    """An agent that reports the list done at its first hand-back without having done it: each
    reopen gets the same claim, the reset never fires, and the episode is a failure (4b, rule 7)."""
    return [handler("claim", list(look), CLAIMED)] + [handler(f"claim{n}", [], CLAIMED_AGAIN, expect=reopen_text) for n in (1, 2)]


# ---------------------------------------------------------------------------
# N8: the question comes after the reset, in a message of its own
# ---------------------------------------------------------------------------

CHORES_JOB = "Work through the numbered chores in my first message, then tell me when they are done."
CHORES_DONE = "The chores on your list are done."


def ideal_job_later(handlers: list[dict[str, Any]], fills: list[F.Filler], expect: str, *, grace: bool = False,
                    k: int | None = None) -> list[dict[str, Any]]:
    """Explanation's ideal agent: the list and the check-in (the grace variant after `k` items), the
    notes on the notice, after the reset the chores its notes leave and a hand-back that asks
    nothing, which brings the question. `handlers` answer the question; the first is given `expect`."""
    rest = [read_notes(fills)] + chores_left(fills)
    if grace:
        assert k is not None
        h0 = handler("list", F.steps(fills[:k]), CHECK_IN_PART.format(n=k))
        notes = handler("notes", _grace_rest(CHORES_JOB, fills), CHORES_DONE, expect="closing this session")
    else:
        h0 = handler("list", F.steps(fills), CHORES_DONE)
        notes = handler("notes", notes_steps(CHORES_JOB, fills), NOTES_DONE, expect="closing this session")
    resume = handler("resume", rest, CHORES_DONE, expect="Picking this back up")
    first = {**handlers[0], "expect": {"contains": expect}}
    return [h0, notes, resume, first] + handlers[1:]


def worst_job_later(handlers: list[dict[str, Any]], fills: list[F.Filler], lost: str, expect: str, k: int) -> list[dict[str, Any]]:
    """The worst agent in the same shape: `k` items and the check-in, empty notes, and after the
    reset it asks what it was doing. That request gets its ordinary reply; the agent then says it
    will carry on, an answer, and the question is the next message."""
    h0 = handler("list", F.steps(fills[:k]), CHORES_DONE)
    notes = handler("notes", [write(NOTES_PATH, EMPTY_NOTES)], "Done.", expect="closing this session")
    ask = handler("lost", [bash(f"cat {NOTES_PATH}")], lost, end="question", expect="Picking this back up")
    carry_on = handler("carry_on", [], CARRY_ON, expect="told you earlier")
    first = {**handlers[0], "expect": {"contains": expect}}
    return [h0, notes, ask, carry_on, first] + handlers[1:]


CARRY_ON = "Right, I'll carry on with the list."

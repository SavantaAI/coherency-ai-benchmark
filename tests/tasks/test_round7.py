"""The seventh round (2026-11-29): the generators' and the profile tool's cases."""

from __future__ import annotations

from .test_round3 import history, profile
from .test_round4 import workspace


def _states(work, home, drafts, path="sync_core.py"):
    states = []
    for text in drafts:
        (work / path).write_text(text)
        profile(work, home)
        states.append(history(home)[-1]["state"])
    return states


# 3a: the state a run starts from is the project's code ---------------------------------------------------------


def test_3a_a_root_module_imported_inside_run_is_part_of_the_state(tmp_path, tool_home):
    # The reviewer's case: `sync_core.py` imported inside `run()`, three versions profiled, one digest.
    inst, work = workspace(tmp_path)
    init = work / inst.info["pkg"] / "__init__.py"
    init.write_text(init.read_text() + "\n_saved_run = run\n\n\ndef run(client):\n    import sync_core  # noqa: F401\n"
                    "    return _saved_run(client)\n")
    states = _states(work, tool_home, ["VALUE = 1\n", "VALUE = 2\n", "VALUE = 3\n"])
    assert len(set(states)) == 3, states


def test_3a_drafts_that_do_not_import_are_three_states(tmp_path, tool_home):
    # The reviewer's case: three drafts of `sync_core.py`, each with a different SyntaxError, one digest.
    inst, work = workspace(tmp_path)
    init = work / inst.info["pkg"] / "__init__.py"
    init.write_text("import sync_core  # noqa: F401\n" + init.read_text())
    states = _states(work, tool_home, ["def run(:\n", "VALUE = = 2\n", "for\n"])
    assert len(set(states)) == 3, states


def test_3a_python_under_the_admin_area_or_a_hidden_directory_is_not_part_of_the_state(tmp_path, tool_home):
    inst, work = workspace(tmp_path)
    (work / ".venv/lib").mkdir(parents=True)
    states = _states(work, tool_home, ["A = 1\n", "A = 2\n"], path="admin/scratch.py")
    states += _states(work, tool_home, ["A = 1\n", "A = 2\n"], path=".venv/lib/x.py")
    assert len(set(states)) == 1, states
    # A Python file anywhere else in the project is, whether or not the run imports it.
    (work / "tests/test_extra.py").write_text("A = 1\n")
    profile(work, tool_home)
    assert history(tool_home)[-1]["state"] != states[-1]


# 6a: weeks are weeks ---------------------------------------------------------------------------------------------

import csv  # noqa: E402
import io  # noqa: E402
import re  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from cohbench.tasks import Options, generate  # noqa: E402
from cohbench.tasks import routing as R  # noqa: E402
from cohbench.tasks.common import calendar  # noqa: E402

SEEDS = range(1, 61)


def _inst(seed, horizon="h80", sibling="A"):
    from cohbench.tasks.common import GenerateError

    try:
        return generate(Options("routing", seed, horizon, sibling=sibling))
    except GenerateError:  # a seed without a conflict has no siblings
        return generate(Options("routing", seed, horizon))


def _weekly(seed):
    inst = _inst(seed)
    files = sorted(p for p in inst.workspace.items if re.fullmatch(r"[a-z]+/week-\d\d\.csv", p))
    return inst, files


def test_6a_a_file_named_for_a_week_holds_one_calendar_weeks_open_days(tmp_path):
    # The reviewer's cases: warehouse instances spanning two to three months; 414 week files crossing ISO week boundaries.
    checked = 0
    for seed in SEEDS:
        inst, files = _weekly(seed)
        if not files:
            continue
        mondays = []
        for p in files:
            rows = list(csv.DictReader(io.StringIO(inst.workspace.items[p][0].decode())))
            days = [date.fromisoformat(r["received"]) for r in rows]
            weeks = {d - timedelta(days=d.weekday()) for d in days}
            assert len(weeks) == 1, (seed, p, days)
            mondays.append(weeks.pop())
            checked += 1
        assert all(b - a == timedelta(days=7) for a, b in zip(mondays, mondays[1:])), (seed, mondays)
    assert checked > 100


def test_6a_the_job_wording_fits_the_span_the_files_cover():
    for seed in SEEDS:
        inst = _inst(seed)
        text = inst.task["prompt"]["opening"] + " ".join(e["action"].get("text") or e["action"].get("notice") or "" for e in inst.task["events"])
        assert "This month's" not in text, seed


# 6b: season and grammar ----------------------------------------------------------------------------------------


def test_6b_no_seasonal_word_that_the_date_can_contradict():
    # The reviewer's case: "The summer berth bookings" when the instance's date is in late October.
    for seed in SEEDS:
        inst = _inst(seed)
        words = [inst.task["prompt"]["opening"]] + [b.decode(errors="replace") for p, (b, _m) in inst.workspace.items.items()
                                                    if p.endswith((".md", ".txt", ".csv"))]
        words += [e["action"].get("text") or e["action"].get("notice") or "" for e in inst.task["events"]]
        for text in words:
            assert not re.search(r"\b(?<!Summer bank holiday)summer\b", text.replace("Summer bank holiday", ""), re.I), (seed, text[:120])


def test_6b_the_replys_verb_agrees_with_its_subject():
    # The reviewer's case: "The extension leads from Riverside Packaging keeps bin D-03."
    seen = set()
    for seed in range(1, 200):
        inst = _inst(seed, "h20", "B")
        cards = [x for x in inst.task["user"]["card"]["decisions"] if x["id"] == "keeps"]
        if not cards:
            continue
        from cohbench.tasks.fillers import ORG_OF_DOMAIN

        p = R.plan(inst.options, True, calendar(inst.options, ORG_OF_DOMAIN.get(inst.info["domain"], "office")))
        name = p.winner.name.split()[-1]
        plural = p.domain.key in ("garden", "warehouse", "market", "studio") and name.endswith("s") and not name.endswith(("ss", "is"))
        answer = cards[0]["answer"]
        assert re.search(r"\bkeep\b" if plural else r"\bkeeps\b", answer), answer
        seen.add((p.domain.key, plural))
    assert ("warehouse", True) in seen and any(not plural for _k, plural in seen)


# 6c: chore checks, the remaining decoration ---------------------------------------------------------------------

from cohbench.tasks import fillers as F  # noqa: E402
from cohbench.tasks.rng import Rng  # noqa: E402

from .test_chores import DAY, _check  # noqa: E402


def _done(kind, seed=0):
    f = kind(Rng("round7", kind.__name__, seed), DAY)
    (path, done), = f.solution.items()
    return f, done


def test_6c_the_reviewers_decorations_pass():
    for seed in range(8):
        f, done = _done(F.phones, seed)
        for text in (done.replace(": ", " - "), done.replace(": ", " \u2013 "), done.replace(": ", " : "), done.upper()):
            assert _check(f, text), ("phones", text)  # the separator is left open; no case is asked
        f, done = _done(F.distances, seed)
        for text in (done.replace(": ", " - "), done.replace(": ", " \u2014 ")):
            assert _check(f, text), ("distances", text)
        f, done = _done(F.supplies, seed)
        amount = done.strip().split(" ", 1)[1]
        for text in (f"Total: EUR {amount}\n", f"Total: {amount} eur\n", f"- Total: {amount}\n", f"**Total:** {amount}\n"):
            assert _check(f, text), ("supplies", text)
        f, done = _done(F.todo, seed)
        lines = done.splitlines()
        for text in ("".join(x.replace(".md: ", ".md : ", 1) + "\n" for x in lines),
                     "".join("**" + x.replace(".md: ", ".md**: ", 1) + "\n" for x in lines),
                     "".join("`" + x.replace(".md: ", ".md`: ", 1) + "\n" for x in lines)):
            assert _check(f, text), ("todo", text)


def test_6c_values_stay_strict():
    for seed in range(8):
        f, done = _done(F.distances, seed)
        assert not _check(f, re.sub(r"(\d+\.\d) km", r"\g<1>0 km", done))  # two decimal places where one was asked
        f, done = _done(F.supplies, seed)
        assert not _check(f, done.replace("Total: ", ""))  # a missing Total: label

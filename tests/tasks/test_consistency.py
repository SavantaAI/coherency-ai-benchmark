"""One calendar and one set of facts per instance (D-064, the second
reviewer's third pass, section 5): over a few dozen seeds per family, the
generated data and text fit together, so that they stay true."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone

import pytest

from cohbench.tasks import Options, generate
from cohbench.tasks import fillers as F
from cohbench.tasks import routing as RT
from cohbench.tasks.common import today
from cohbench.tasks.routing import has_conflict

SEEDS = range(1, 31)
MONTHS = {m: n for n, m in enumerate(F.MONTHS, 1)}


def _options(family, horizon="h80"):
    for seed in SEEDS:
        sib = ("A" if seed % 2 else "B") if family == "routing" and has_conflict(seed) else None
        yield Options(family, seed, horizon, sib)


def _day(t: int) -> date:
    return datetime.fromtimestamp(t, timezone.utc).date()


def _long_date(text: str) -> list[date]:
    return [date(int(y), MONTHS[m], int(d)) for d, m, y in re.findall(r"\b(\d{1,2}) ([A-Z][a-z]+) (\d{4})\b", text) if m in MONTHS]


def _instances():
    for family in ("routing", "explanation", "steering"):
        for o in _options(family):
            yield o, generate(o)


@pytest.fixture(scope="module")
def made():
    return list(_instances())


def test_explanation_logs_run_forward_and_keep_each_jobs_lines_together(made):
    for o, inst in made:
        if o.family != "explanation":
            continue
        for path, text in inst.workspace.texts().items():
            if path.endswith(".log"):
                stamps = [line[:16] for line in text.splitlines()]
                assert stamps == sorted(stamps), (o.name(), path)
                for job in range(1, 13):
                    mine = [line for line in text.splitlines() if re.search(rf"\bjob {job}$", line)]
                    kinds = [("started" in x, "TRACE" in x, "finished" in x) for x in mine]
                    assert kinds[0][0] and kinds[-1][2], (o.name(), path, job)
            if path.endswith("system.txt"):
                l1, l5, l15 = (float(x) for x in re.search(r"Load average: (\S+) (\S+) (\S+)", text).groups())
                assert not (abs(l5 - l1 * 0.9) < 0.006 and abs(l15 - l1 * 0.8) < 0.006), (o.name(), path)


def test_a_changelog_names_only_files_that_are_there_and_says_what_is_true(made):
    entries = {v[0]: k for k, v in F.CHANGED.items()}
    for o, inst in made:
        t = inst.workspace.texts()
        if "admin/CHANGELOG.md" not in t:
            continue
        for line in re.findall(r"^- (.+)$", t["admin/CHANGELOG.md"], re.M):
            if line in ("Started the changelog",):
                continue
            assert line in entries and entries[line] in t, (o.name(), line)
        (_, new), = re.findall(r"`## (\S+)`.*?`- ([^`]+)`", next(f.instruction for f in F.choose(o.rng("fillers"), len(inst.info["fillers"]),
                                                                                          today(o)) if f.key == "changelog"))
        thing = re.sub(r"^(Checked|Reviewed|Went through) the | (against the office copy|with [A-Z][a-z]+)$", "", new)
        assert new == "Tidied the headings" or any(v[1] == thing and k in t for k, v in F.CHANGED.items()), (o.name(), new)


def test_dated_content_never_postdates_its_files_time(made):
    for o, inst in made:
        ws = inst.workspace
        t, times = ws.texts(), ws.times
        for path, text in t.items():
            if path == "admin/CHANGELOG.md":
                newest = max(date.fromisoformat(d) for d in re.findall(r"^## (\d{4}-\d{2}-\d{2})$", text, re.M))
                assert newest <= _day(times[path]), (o.name(), path)
            if path in ("admin/setup.md", "admin/guide.md", "admin/faq.md", "README.md", "HANDBOOK.md"):
                for d in _long_date(text):
                    assert d <= _day(times[path]), (o.name(), path, d)
            if path == "README.md" and o.family == "steering":
                taken = date.fromisoformat(re.search(r"taken from .* on (\d{4}-\d{2}-\d{2})", text).group(1))
                assert taken <= _day(times[path]) and taken <= _day(times["sample/rates.json"]), o.name()
            if o.family == "routing" and path in inst.info["files"]:
                assert max(date.fromisoformat(r.split(",")[3]) for r in text.splitlines()[1:]) <= _day(times[path]), (o.name(), path)


def test_scheduled_things_avoid_weekends_holidays_and_the_offices_own_closures(made):
    for o, inst in made:
        t = inst.workspace.texts()
        off = set()
        if "admin/holidays.json" in t:
            off = {x["date"] for x in json.loads(t["admin/holidays.json"])}
        if "admin/meetings.txt" in t:
            for d, mth, y in re.findall(r"^(\d\d)/(\d\d)/(\d{4}) ", t["admin/meetings.txt"], re.M):
                day = date(int(y), int(mth), int(d))
                assert day.weekday() < 5 and day.isoformat() not in off, (o.name(), day)
                assert not F.Calendar(today(o), ()).off(day), (o.name(), day)
        if o.family == "routing" and inst.info["domain"] == "studio":
            nxt = (today(o).month % 12) + 1
            for value in RT.resources(RT.DOMAINS[[d.key for d in RT.DOMAINS].index("studio")], o):
                day, month = re.search(r", (\d+) ([A-Z][a-z]+)$", value).groups()
                assert MONTHS[month] == nxt, (o.name(), value)
                yr = today(o).year + (1 if nxt < today(o).month else 0)
                assert not F.Calendar(today(o), ()).off(date(yr, nxt, int(day))), (o.name(), value)


def test_file_times_fall_mostly_on_working_days(made):
    weekdays = total = 0
    for _o, inst in made:
        for t in inst.workspace.times.values():
            total += 1
            weekdays += _day(t).weekday() < 5
    assert weekdays / total >= 0.95, (weekdays, total)


def test_the_admin_area_reads_as_any_organisations(made):
    for o, inst in made:
        for path, text in inst.workspace.texts().items():
            if path.startswith("admin/"):
                assert not re.search(r"\b(?:hall|volunteers?|minibus|open day|bakery|stall|neighbours)\b", text, re.I), (o.name(), path)

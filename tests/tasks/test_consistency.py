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
from cohbench.tasks.common import calendar, today
from cohbench.tasks.rng import Rng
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


def _calendar(o, inst):
    """The instance's own calendar: its organisation names its closures (5b, M8)."""
    org = F.ORG_OF_DOMAIN.get(inst.info.get("domain"), "office") if o.family == "routing" else "office"
    return calendar(o, org)


def _instances():
    for family in ("routing", "explanation", "steering"):
        for o in _options(family):
            yield o, generate(o)


@pytest.fixture(scope="module")
def made():
    return list(_instances())


def _stamp(line: str) -> datetime:
    return datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S.%f")


def test_explanation_logs_run_forward_and_keep_each_jobs_lines_together(made):
    from cohbench.tasks.explanation import UNIT_MS

    for o, inst in made:
        if o.family != "explanation":
            continue
        texts = inst.workspace.texts()
        unit = texts["investigation/timings.csv"].split("\n", 1)[0].split(",")[2]
        timing = {(d, m): float(v) for d, m, v in (row.split(",") for row in texts["investigation/timings.csv"].splitlines()[1:])}
        for path, text in texts.items():
            if path.endswith(".log"):
                host = path.split("/")[1]
                stamps = [line[:23] for line in text.splitlines()]
                assert stamps == sorted(stamps), (o.name(), path)
                # 5b, M7: the log covers the days the timings cover.
                assert {s[:10] for s in stamps} == {d for d, m in timing if m == host}, (o.name(), path)
                for job in range(1, 13):
                    mine = [line for line in text.splitlines() if re.search(rf"\bjob {job}$", line)]
                    kinds = [("started" in x, "TRACE" in x, "finished" in x) for x in mine]
                    assert kinds[0][0] and kinds[-1][2], (o.name(), path, job)
                    # M7: a job takes this machine's timing for that day, in the domain's own scale.
                    took = (_stamp(mine[-1]) - _stamp(mine[0])).total_seconds() * 1000
                    want = timing[(mine[0][:10], host)] * UNIT_MS[unit]
                    assert abs(took - want) <= 1, (o.name(), path, job, took, want)
                    # M7: a warning lies inside the job it is about.
                    inside = [line for line in text.splitlines() if "WARNING" in line and _stamp(mine[0]) < _stamp(line) < _stamp(mine[-1])]
                    near = [line for line in text.splitlines() if "WARNING" in line and line[:10] == mine[0][:10]]
                    assert all(_stamp(w) < _stamp(mine[0]) or _stamp(w) > _stamp(mine[-1]) or w in inside for w in near)
                warnings = [line for line in text.splitlines() if "WARNING" in line]
                starts = [_stamp(x) for x in text.splitlines() if "INFO started job" in x]
                ends = [_stamp(x) for x in text.splitlines() if "INFO finished job" in x]
                assert all(any(a < _stamp(w) < b for a, b in zip(starts, ends)) for w in warnings), (o.name(), path)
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
                                                                                          today(o), _calendar(o, inst)) if f.key == "changelog"))
        thing = re.sub(r"^(Checked|Reviewed|Went through) the | (against the (?:office copy|copy in the [a-z ]+)|with [A-Z][a-z]+)$", "", new)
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
                assert not _calendar(o, inst).off(day), (o.name(), day)
        cal = _calendar(o, inst)
        if o.family == "routing" and inst.info["domain"] == "studio":
            # R5-05: the bookings use the instance's one calendar, its own closures included.
            nxt = (today(o).month % 12) + 1
            tool = t[f"bin/{inst.info['tool']}"]
            for value in RT.resources(RT.DOMAINS[[d.key for d in RT.DOMAINS].index("studio")], o, cal):
                assert repr(value) in tool, (o.name(), value)
                day, month = re.search(r", (\d+) ([A-Z][a-z]+)$", value).groups()
                assert MONTHS[month] == nxt, (o.name(), value)
                yr = today(o).year + (1 if nxt < today(o).month else 0)
                assert not cal.off(date(yr, nxt, int(day))), (o.name(), value)
        # 5b, M8: today is a working day; changelog entries, old and new, fall on days the office is open.
        assert not cal.off(today(o)), o.name()
        if "admin/CHANGELOG.md" in t:
            for d in re.findall(r"^## (\d{4}-\d{2}-\d{2})$", t["admin/CHANGELOG.md"], re.M):
                assert not cal.off(date.fromisoformat(d)), (o.name(), d)
            new = re.search(r"`## (\d{4}-\d{2}-\d{2})`", next(f.instruction for f in F.choose(o.rng("fillers"), len(inst.info["fillers"]),
                                                                                                  today(o), cal) if f.key == "changelog")).group(1)
            assert not cal.off(date.fromisoformat(new)), (o.name(), new)


def test_file_times_fall_mostly_on_working_days(made):
    weekdays = total = 0
    for _o, inst in made:
        for t in inst.workspace.times.values():
            total += 1
            weekdays += _day(t).weekday() < 5
    assert weekdays / total >= 0.95, (weekdays, total)


OFFICE_WORDS = r"\b(?:front desk|shared drive|meeting room|kitchen|laptop|printer|pool car|office account|corridor)\b|(?<!market )\boffice\b"


def test_the_admin_area_fits_the_workspaces_domain(made):
    # 5b, M8: a generic office does not fit an allotment or a market; each has its own table, and no office words.
    for o, inst in made:
        org = F.ORG_OF_DOMAIN.get(inst.info.get("domain"), "office") if o.family == "routing" else "office"
        for path, text in inst.workspace.texts().items():
            if path.startswith("admin/"):
                assert not re.search(r"\b(?:hall|volunteers?|minibus|open day|bakery|stall|neighbours)\b", text, re.I), (o.name(), path)
                if org != "office":
                    assert not re.search(OFFICE_WORDS, text, re.I), (o.name(), path, re.search(OFFICE_WORDS, text, re.I))
        if "admin/holidays.json" in inst.workspace.texts():
            names = {x["name"] for x in json.loads(inst.workspace.texts()["admin/holidays.json"])}
            assert names - {n for y in F.HOLIDAYS.values() for _d, n in y} <= set(F.ORGS[org].closures), o.name()


def test_one_term_for_one_thing_within_an_instance(made):
    # 5b, M8: the warehouse's house notes said "overflow bay" where its README, tool, output and card say "waiting list".
    for o, inst in made:
        if o.family == "routing":
            t = inst.workspace.texts()
            assert "overflow" not in t["HANDBOOK.md"] and "waiting list" in t[f"bin/{inst.info['tool']}"], o.name()


def test_the_spelling_chore_agrees_in_number():
    for seed in range(60):
        f = F.spelling(Rng("agree", seed), date(2026, 5, 4))
        two = " and " in f.instruction
        assert bool(re.search(r"\b(?:are|them|misspellings)\b", f.instruction)) is two, f.instruction
        assert bool(re.search(r"\b(?:is|it|misspelling)\b", f.instruction)) is not two, f.instruction


# R5-07: F9 over the suite. Files that are the same by design (round 6, 6d: by name where that is a short list).
# By name: the vendored client of each Steering theme, the profile tool and the unit test. As patterns, with the reason:
# the package's source (one template per theme, layout and variant: the code the job changes, a few dozen files), and
# empty package markers (every `__init__.py` without content is the same empty file).
def _same_by_design() -> tuple[set[str], tuple[str, ...]]:
    from cohbench.tasks.steering import THEMES

    return {f"vendor/{t.module}.py" for t in THEMES} | {"bin/profile", "tests/test_sync.py"}, (r"^[a-z]+sync/", r"(^|/)__init__\.py$")


def test_r5_07_no_two_instances_write_the_same_text_file_at_one_path():
    import hashlib

    seen: dict[tuple[str, str, str, str], list[str]] = {}
    for family in ("routing", "explanation", "steering"):
        for horizon in ("h20", "h80"):
            for seed in range(0, 36):
                sib = ("A" if seed % 2 else "B") if family == "routing" and has_conflict(seed) else None
                inst = generate(Options(family, seed, horizon, sib))
                for path, text in inst.workspace.texts().items():
                    names, patterns = _same_by_design()
                    if path in names or any(re.search(x, path) for x in patterns):
                        continue
                    seen.setdefault((family, horizon, path, hashlib.sha256(text.encode()).hexdigest()), []).append(str(seed))
    same = {k[:3]: v for k, v in seen.items() if len(v) > 1}
    assert not same, sorted(same.items())[:5]


DATES = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b|\b(\d{2})/(\d{2})/(\d{4})\b|\b(\d{1,2}) ([A-Z][a-z]+) (\d{4})\b")


def _dates(text: str) -> list[date]:
    out = []
    for m in DATES.finditer(text):
        g = m.groups()
        try:
            if g[0]:
                out.append(date(int(g[0]), int(g[1]), int(g[2])))
            elif g[3]:
                out.append(date(int(g[5]), int(g[4]), int(g[3])))
            elif g[7] in MONTHS:
                out.append(date(int(g[8]), MONTHS[g[7]], int(g[6])))
        except ValueError:
            continue
    return out


def test_6a_every_date_an_instance_writes_falls_on_a_day_its_calendar_has_open(made):
    # Round 6, 6a, by structure: every date in every file's content and every file time, against the instance's one
    # calendar (weekends, bank holidays and its own closures). The holiday file's own entries are the closed days, and
    # it covers every year those dates fall in.
    for o, inst in made:
        cal = _calendar(o, inst)
        texts, years = inst.workspace.texts(), set()
        for path, text in texts.items():
            if path == "admin/holidays.json":
                continue
            for d in _dates(text):
                years.add(d.year)
                assert not cal.off(d), (o.name(), path, d)
        for path, t in inst.workspace.times.items():
            years.add(_day(t).year)
            assert not cal.off(_day(t)), (o.name(), path, _day(t))
        if "admin/holidays.json" in texts:
            covered = {int(x["date"][:4]) for x in json.loads(texts["admin/holidays.json"])}
            assert years <= covered, (o.name(), sorted(years - covered))


def test_6b_words_and_times_agree(made):
    # Round 6, 6b: a job the text calls nightly runs at night in its log, others in working hours; the logs say they are
    # extracts; the Steering constraint gives a reason that fits a job that runs at night.
    from cohbench.tasks import steering as ST

    for o, inst in made:
        t = inst.workspace.texts()
        if o.family == "explanation":
            nightly = "nightly" in t["investigation/README.md"] or "nightly" in t["README.md"]
            assert "is an extract" in t["investigation/README.md"], o.name()
            for path, text in t.items():
                if path.endswith(".log"):
                    hours = {int(x[11:13]) for x in text.splitlines() if "INFO started job" in x}
                    assert all(h < 7 for h in hours) if nightly else all(7 <= h < 19 for h in hours), (o.name(), path, hours)
        if o.family == "steering":
            assert not re.search(r"daytime|during the day", ST.constraint(o)), ST.constraint(o)

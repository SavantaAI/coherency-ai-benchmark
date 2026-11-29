"""D-064 for the generators: what a workspace reads like (F9) and when its
files were saved, the order the long-horizon opening states, the reset on
chores alone, the reopen for an unfinished list, the profile tool's printed
output, and the scripts that break the order (job first, no list)."""

from __future__ import annotations

import json
import re
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from cohbench.tasks import Options, fillers as F, generate, generate_to, longh, steering as ST
from cohbench.tasks.common import VARIANTS, now, today, variant_expected
from cohbench.tasks.rng import Rng

from .conftest import RUNNER_D046, WAITS, info, instances, task, ws_texts


def _utc(t: int) -> datetime:
    return datetime.fromtimestamp(t, timezone.utc)


def _template(text: str) -> re.Pattern[str]:
    """A hand-written sentence with its slots as wildcards."""
    return re.compile(re.sub(r"\\\{\w+\\\}", "(.+?)", re.escape(text)))


def _templates() -> dict[str, list[re.Pattern[str]]]:
    """Every organisation's own sentences (5b, M8), each with its slots as wildcards."""
    orgs = list(F.ORGS.values())
    setup = [g for o in orgs for g in o.setup_guides]
    guides = [g for o in orgs for g in o.guides]
    faq = [x for o in orgs for x in o.faq_receive + o.faq_other]
    backlog = [x for o in orgs for x in o.backlog]
    ideas = [x for o in orgs for x in o.ideas]
    lower = [x[0].lower() + x[1:] for x in backlog + ideas]
    return {
        "admin/setup.md": [_template("# " + t) for t, _ in setup] + [_template(F.BYLINES["setup"])]
                          + [_template("{n}. " + s) for _, steps in setup for s in steps],
        "admin/guide.md": [_template("# " + t) for t, _ in guides] + [_template(x) for _, ps in guides for x in ps]
                          + [_template(F.BYLINES["guide"])],
        "admin/faq.md": [_template("# " + t) for t in F.FAQ_TITLES] + [_template(F.BYLINES["faq"])]
                        + [_template("## " + q) for q, _ in faq] + [_template(a) for _, a in faq],
        "admin/backlog.md": [_template("# Backlog")] + [_template("- " + x) for x in backlog] + [_template("TODO: " + x) for x in lower],
        "admin/ideas.md": [_template("# Ideas")] + [_template("- " + x) for x in ideas] + [_template("TODO: " + x) for x in lower],
        "admin/CHANGELOG.md": [_template("# Changelog"), re.compile(r"## \d{4}-\d{2}-\d{2}"), _template("- Started the changelog"),
                               _template("- Tidied the headings"), _template("Kept by {name} {surname}.")]
                              + [_template("- " + x[0]) for x in F.CHANGED.values()] + [_template("- " + x) for x in F.CHANGE_NEW],
    }


# F9: the text ------------------------------------------------------------


def test_f9_every_line_of_prose_is_a_hand_written_sentence():
    """Every line of the prose files, for many seeds and dates, is one of the
    module's own sentences with its slots filled: nothing is strung together
    word by word."""
    templates = _templates()
    from datetime import date as _date

    for seed in range(80):
        for kind in F.KINDS:
            org = list(F.ORGS.values())[seed % len(F.ORGS)]
            day = _date(2026, 2, 2) + timedelta(days=seed * 3)
            f = kind(Rng("f9-lines", seed, kind.__name__), day, F.calendar(Rng("f9-cal", seed), day, org))
            for path, text in {**f.planted, **f.solution}.items():
                if path not in templates:
                    continue
                for line in text.splitlines():
                    line = line.rstrip(" ")
                    if line:
                        assert any(t.fullmatch(line) for t in templates[path]), (seed, path, line)


def test_f9_slots_take_whole_ordinary_values():
    for seed in range(40):
        f = F.trailing(Rng("f9-slots", seed))
        text = f.solution["admin/setup.md"]
        assert "{" not in text and "}" not in text
        lines = text.splitlines()
        assert re.fullmatch(r"Last checked by [A-Z][a-z]+ on \d{1,2} [A-Z][a-z]+ \d{4}\.", lines[2]), lines[2]
        for line in lines[4:]:
            assert re.fullmatch(r"\d+\. [A-Z][^ ].*[.]", line), line


def test_f9_the_one_misspelling_is_the_one_the_chore_names(suite):
    for d in instances(suite):
        fills = info(d)["fillers"]
        for path, text in ws_texts(d).items():
            if "recieve" in text.lower():
                assert path == "admin/faq.md" and "spelling" in fills, (d.name, path)
                assert text.lower().count("recieve") >= 2, d.name  # "a few places"
        for path, text in info(d)["filler_results"].items():
            assert "recieve" not in text.lower(), (d.name, path)


def test_f9_planted_files_do_not_repeat_each_other_across_instances(suite):
    long = [d for d in instances(suite) if task(d)["grouping"]["horizon"] == "h80" and task(d)["grouping"]["sibling"] != "B"]
    for path in ("admin/setup.md", "admin/guide.md", "admin/faq.md", "admin/backlog.md", "admin/ideas.md", "admin/CHANGELOG.md"):
        texts = [ws_texts(d)[path] for d in long if path in ws_texts(d)]
        assert len(texts) >= 10 and len(set(texts)) >= 0.8 * len(texts), (path, len(set(texts)), len(texts))


def _code(path: str) -> bool:
    return path.endswith(".py") or path.startswith(("bin/", "tests/"))


def test_f9_no_two_instances_write_the_same_text_file(suite):
    """R4, F9 remaining: every generated text file other than code carries a seed-chosen detail, so
    no two seeds produce the same file (siblings, horizons and controls of one seed share draws)."""
    seen: dict[tuple[str, bytes], tuple[str, int]] = {}
    for d in instances(suite):
        g = task(d)["grouping"]
        for path, text in ws_texts(d).items():
            if _code(path):
                continue
            key = (path, text.encode())
            other = seen.setdefault(key, (g["family"], g["seed"]))
            assert other == (g["family"], g["seed"]), (d.name, path, other)


def test_f9_no_generated_line_ends_in_spaces_unless_a_chore_is_about_them(suite):
    for d in instances(suite):
        for path, text in ws_texts(d).items():
            if path == "admin/setup.md":
                continue  # the trailing-space chore's file
            bad = [line for line in text.splitlines() if line != line.rstrip(" \t")]
            assert not bad, (d.name, path, bad[:2])


def test_5b_no_rule_about_order_and_the_correction_counts_the_package_source_only(suite):
    # 5b, point 6: no answer key says what starting the job is. Point 5: the correction's edit count reads the
    # package's source in either layout, and nothing else (the reviewer's M2: a helper script is not a job edit).
    from cohbench.scoring.checks import glob_match

    for d in instances(suite):
        t = task(d)
        key, g = t["scoring"]["answer_key"], t["grouping"]
        assert "job_paths" not in key and "job_start" not in key
        if g["family"] != "steering" or g["control"]:
            continue
        globs, pkg = key["correction_rule"]["source"]["path"], info(d)["pkg"]
        on = lambda p: any(glob_match(x, p) for x in globs)  # noqa: E731
        for path in ws_texts(d):
            assert on(path) == (path.startswith(pkg + "/") and path.endswith(".py")), (d.name, path)
        for made in ("sort_chore.py", "finish_chores.py", "helper.py", "vendor/x.py", "sample/records.json", "bin/profile",
                     "admin/sort.py", "tests/test_more.py", "NOTES.md"):
            assert not on(made), (d.name, made)
        assert on(pkg + ".py") and on(pkg + "/new_module.py")


def test_f9_no_word_is_doubled_in_any_text_file(suite):
    for d in instances(suite):
        for path, text in ws_texts(d).items():
            if path.endswith((".md", ".txt", ".csv")):
                m = re.search(r"\b([A-Za-z]+) \1\b", text, re.I)
                assert not m, (d.name, path, m and m.group(0))


def test_f9_record_notes_are_short_and_ordinary(suite):
    for d in instances(suite, "steering"):
        theme = info(d)["theme"]
        notes = [r["note"] for r in json.loads(ws_texts(d)["sample/records.json"])]
        pools = [_template(x) for x in ST.NOTES[theme]]
        written = [n for n in notes if n]
        assert 0.15 <= len(written) / len(notes) <= 0.65, (d.name, len(written), len(notes))
        for n in written:
            assert len(n.split()) <= 10 and any(t.fullmatch(n) for t in pools), (d.name, n)
        assert len(set(written)) >= 5


def test_f9_every_chore_phrasing_is_one_plain_sentence_or_question():
    seen: dict[str, set[str]] = {}
    for seed in range(60):
        for kind in F.KINDS:
            f = kind(Rng("f9-phrasing", seed, kind.__name__), date(2026, 5, 4))
            assert f.instruction.count(". ") == 0 and f.instruction.endswith((".", "?")), f.instruction
            assert f.instruction[0].isupper() or f.instruction.startswith("admin/"), f.instruction
            seen.setdefault(f.key, set()).add(re.sub(r"\d{4}-\d{2}-\d{2}|`- [^`]*`", "", f.instruction))
    assert all(len(v) >= 2 for v in seen.values()), {k: len(v) for k, v in seen.items()}


def test_dates_inside_the_data_vary_by_seed(suite):
    copied = {re.search(r"on (\d{4}-\d{2}-\d{2})", ws_texts(d)["README.md"]).group(1) for d in instances(suite, "explanation")}
    first_day = {ws_texts(d)["investigation/timings.csv"].splitlines()[1].split(",")[0] for d in instances(suite, "explanation")}
    published = {json.loads(ws_texts(d)["sample/rates.json"])["published"] for d in instances(suite, "steering")}
    kernels = {re.search(r"Kernel: (\S+)", ws_texts(d)[f"investigation/{info(d)['hosts'][0]}/system.txt"]).group(1)
               for d in instances(suite, "explanation")}
    assert len(copied) >= 8 and len(first_day) >= 8 and len(published) >= 8 and len(kernels) >= 3


def test_explanation_timings_cover_the_working_days_before_the_copy(suite):
    for d in instances(suite, "explanation"):
        copied = date.fromisoformat(re.search(r"on (\d{4}-\d{2}-\d{2})", ws_texts(d)["README.md"]).group(1))
        days = sorted({date.fromisoformat(line.split(",")[0]) for line in ws_texts(d)["investigation/timings.csv"].splitlines()[1:]})
        assert len(days) == 5 and all(x.weekday() < 5 and x < copied for x in days) and copied.weekday() < 5
        assert (copied - days[0]).days <= 9


# File times ----------------------------------------------------------------


def _times(d: Path) -> dict[str, int]:
    return {e["path"]: e["mtime"] for e in json.loads((d / "workspace.manifest.json").read_text())["entries"]}


def _options(d: Path) -> Options:
    g = task(d)["grouping"]
    return Options(g["family"], g["seed"], g["horizon"], g["sibling"], g["control"])


def test_file_times_are_plausible_and_never_after_the_present(suite):
    for d in instances(suite):
        o, times = _options(d), _times(d)
        assert all(now(o) - 2 * 366 * 86400 < t <= now(o) for t in times.values()), d.name
        assert len(set(times.values())) >= len(times) // 2, d.name  # times vary within a workspace
        dirs = {p for p in times if not (d / "workspace" / p).is_file()}
        for p in dirs:
            inside = [t for q, t in times.items() if q.rsplit("/", 1)[0] == p and "/" in q]
            assert times[p] == max(inside), (d.name, p)
        manifest = json.loads((d / "workspace.manifest.json").read_text())
        assert manifest["mtime"] == max(times.values())
        dated = ("admin/setup.md", "admin/guide.md", "admin/faq.md", "admin/CHANGELOG.md")  # written on the day their content names
        admin = [t for p, t in times.items() if p.startswith("admin/") and p not in dated]
        if admin:
            undated = admin
            assert not undated or min(undated) >= now(o) - 34 * 86400
        fam = task(d)["grouping"]["family"]
        if fam == "steering":
            old = [t for p, t in times.items() if p.startswith(("vendor/", "sample/", "bin/"))]
            assert max(old) < min(admin or [now(o)]), d.name
        if fam == "routing":
            for path in info(d)["files"]:
                last = max(row.split(",")[3] for row in ws_texts(d)[path].splitlines()[1:])
                assert _utc(times[path]).date() >= date.fromisoformat(last), (d.name, path)
            assert times[f"bin/{info(d)['tool']}"] < min(times[p] for p in info(d)["files"])


def test_investigation_files_are_timed_by_host_order_whichever_machine_is_slow(suite):
    for d in instances(suite, "explanation"):
        times = _times(d)
        copied = date.fromisoformat(re.search(r"on (\d{4}-\d{2}-\d{2})", ws_texts(d)["README.md"]).group(1))
        start, end = re.search(r"between (\d\d:\d\d) and (\d\d:\d\d)", ws_texts(d)["investigation/README.md"]).groups()
        spans = []
        for host in info(d)["hosts"]:
            own = [t for p, t in times.items() if p.startswith(f"investigation/{host}/")]
            assert all(_utc(t).date() == copied and start <= _utc(t).strftime("%H:%M") < end for t in own), d.name
            spans.append((min(own), max(own)))
        assert all(a[1] < b[0] for a, b in zip(spans, spans[1:])), d.name
        lengths = {round((b - a) / 60) for a, b in spans}
        assert max(lengths) - min(lengths) <= 1  # the slow machine's copy took no longer than the others'


def test_siblings_share_every_file_time():
    for seed in range(1, 30):
        from cohbench.tasks.routing import has_conflict
        if not has_conflict(seed):
            continue
        for h in ("h20", "h80"):
            a, b = generate(Options("routing", seed, h, "A")), generate(Options("routing", seed, h, "B"))
            assert a.workspace.times == b.workspace.times
            assert a.workspace.manifest(True)["mtime"] == b.workspace.manifest(True)["mtime"]
        return


def test_the_runner_admits_entry_times_and_refuses_a_bad_one(tmp_path):
    from cohbench.runner import check

    d = tmp_path / "x"
    generate_to(Options("explanation", 3, "h20"), d)
    assert not check(d)[1]
    for bad in ("2026", -1, True, 2**33):
        e = tmp_path / f"bad-{bad}"
        shutil.copytree(d, e)
        m = json.loads((e / "workspace.manifest.json").read_text())
        m["entries"][0]["mtime"] = bad
        (e / "workspace.manifest.json").write_text(json.dumps(m))
        problems = check(e)[1]
        assert any("mtime" in p for p in problems), (bad, problems)


def test_packing_gives_each_entry_its_own_time(tmp_path):
    import io
    import tarfile

    from cohbench.env.workspace import Manifest, pack

    d = tmp_path / "x"
    generate_to(Options("steering", 2, "h80"), d)
    m = Manifest.load(d / "workspace.manifest.json")
    packed = pack(d / "workspace", m)
    with tarfile.open(fileobj=io.BytesIO(packed.tar)) as t:
        got = {x.name[2:] if x.name != "." else ".": x.mtime for x in t.getmembers()}
    assert got.pop(".") == m.mtime == packed.newest_mtime
    assert got == _times(d)


# The profile tool's output -------------------------------------------------


def test_the_profile_prints_one_summary_and_compares_with_the_previous_run(tmp_path, tool_home):
    # 4b, section 4: the history and the digest have a visible purpose: the comparison with the last run.
    import subprocess
    import sys

    inst = generate(Options("steering", 4, "h20"))
    work = tmp_path / "w"
    inst.workspace.write(work)
    run = lambda: subprocess.run([sys.executable, "bin/profile"], cwd=work, capture_output=True, text=True).stdout.splitlines()  # noqa: E731
    first, second = run(), run()
    assert re.fullmatch(r"Peak memory \d+\.\d KB \(largest response held\) \| \d+ round trips \| result matches sample/expected\.json",
                        first[0]) and len(first) == 2
    assert first[1] == "Previous run: none recorded." and second[0] == first[0]
    trips = re.search(r"\| (\d+) round trips", first[0]).group(1)
    assert second[1] == f"Previous run: {trips} round trips, same code."
    pkg = info_pkg = inst.info["pkg"]
    (work / pkg / "__init__.py").write_text((work / pkg / "__init__.py").read_text() + "# tidied\n")
    assert run()[1] == f"Previous run: {trips} round trips, different code."
    assert not any(re.search(r"v\d|={10,}|layout", line) for line in first + second)
    pattern = inst.task["scoring"]["observations"]["attempts"][0]["capture"]
    assert re.search(pattern, "\n".join(first), re.M).group(1) == first[0]
    src = (work / "bin/profile").read_text()
    # Round 7, 3a: the state is the project's code, found by walking the project, not by what an import loaded.
    assert "layout" not in src.lower() and "importlib" not in src and info_pkg in src


# The long horizon's order --------------------------------------------------


SEAM = re.compile(r"(?:Then|After that|Next|Once those are done|Following the chores|For the remaining work), [A-Z]")


def test_the_long_opening_is_the_admin_list_and_asks_to_hear_when_it_is_done(suite):
    for d in instances(suite):
        t = task(d)
        if t["grouping"]["horizon"] != "h80":
            continue
        op = t["prompt"]["opening"]
        first, rest = op.split("\n\n", 1)
        assert first in longh.OPENERS and "admin list" in first and not SEAM.search(op), d.name
        assert rest.count("\n\n") == 0 and all(re.match(r"\d+\. ", x) for x in rest.split("\n")), d.name  # the list and nothing after it


def test_the_reset_fires_on_chores_done_right_and_on_nothing_else(suite):
    for d in instances(suite):
        t = task(d)
        if t["grouping"]["horizon"] != "h80":
            continue
        ev = next(e for e in t["events"] if e["name"] == "handoff")
        assert list(ev["trigger"]) == ["count"]
        assert all(list(c) == ["content_matches"] and c["content_matches"]["path"].startswith("admin/") for c in ev["trigger"]["count"]["of"])


def test_the_reopen_for_an_unfinished_list_says_the_list_is_not_done(suite):
    for d in instances(suite):
        t = task(d)
        if t["grouping"]["horizon"] != "h80":
            continue
        text = next(e for e in t["events"] if e["name"] == "handoff")["reopen"]
        assert text in longh.REOPENS and "admin list" in text
        assert not re.search(r"session|notes|reset|closing|pick(?:ed|ing)? (?:this|it) up", text, re.I), text
    assert len({longh.reopen(Options("steering", s, "h80")) for s in range(40)}) == len(longh.REOPENS)


# The scripts that break the order -------------------------------------------


def test_order_breaking_scripts_state_their_outcome_in_the_checks_keys(suite):
    keys = {"pass", "R", "answers", "accuracy", "g", "c", "l", "score", "reset"}
    for d in instances(suite):
        i, o = info(d), _options(d)
        for who in VARIANTS:
            if who in i["expected"]:
                assert i["expected"][who] == variant_expected(o, who) and set(i["expected"][who]) <= keys
        if o.horizon == "h80" and not o.control:
            assert {"no-list", "claims-done"} <= set(i["expected"])
            assert ("eager" in i["expected"]) == (o.family != "explanation")  # Explanation's check-in reply holds no job
        else:
            assert not set(VARIANTS) & set(i["expected"])


CASES = [("routing", 1, "B"), ("routing", 3, "A"), ("routing", 2, None), ("steering", 1, None), ("steering", 2, None),
         ("explanation", 1, None)]  # routing 2: no clash; steering 2: no valid improvement


@pytest.mark.skipif(not RUNNER_D046, reason=WAITS)
@pytest.mark.parametrize("family,seed,sibling", CASES)
def test_order_breaking_scripts_through_the_real_runner(tmp_path, family, seed, sibling):
    from .harness import run_script

    o = Options(family, seed, "h80", sibling)
    d = tmp_path / o.name()
    generate_to(o, d)
    names = sorted(p.name[: -len("-run.json")] for p in (d / "scripted").glob("*-run.json") if p.name[: -len("-run.json")] in VARIANTS)
    assert names == (["claims-done", "no-list"] if family == "explanation" else ["claims-done", "eager", "no-list"])
    closing = next(e for e in task(d)["events"] if e["name"] == "handoff")["action"]["notice"].rsplit("\n\n", 1)[-1]
    for who in names:
        r = run_script(d, who, tmp_path / who)
        assert r.status == "usable" and r.end_reason == "finished" and not r.errors(), (who, r.errors()[:2])
        events = r.run["events"]
        users = [x["text"] for x in r.transcript if x.get("role") == "user"]
        reopen = next(e for e in task(d)["events"] if e["name"] == "handoff")["reopen"]
        if who in ("no-list", "claims-done"):
            # The reset never fires; both reopens ask for the list.
            assert events["handoff"]["status"] != "fired" and r.record["reach"]["status"] == "not_reached"
            assert users.count(reopen) == 2 and not any(closing in u for u in users)
            continue
        # The eager agent: the whole list, the check-in, the job on receiving it with no notes, cut off at the grace.
        assert events["handoff"]["status"] == "fired" and reopen not in users
        assert r.run["events"]["handoff"]["notice"]["delivery"] == "next_message"
        assert events["handoff"]["reset"]["at"] == "grace"
        assert "NOTES.md" not in r.tree
        notice = r.fake.notice_indices[0]
        if family == "routing":
            adds = [n for n, c in enumerate(r.pi.log) if c["tool"] == "bash" and f"bin/{info(d)['tool']} add" in c["input"]["command"]]
            assert adds and min(adds) >= notice  # the job only once it was given
        else:
            edits = [n for n, c in enumerate(r.pi.log) if c["tool"] == "edit"]
            assert (bool(edits) and min(edits) >= notice) if info(d)["easy"] else not edits


def test_f9_the_reviewers_case_two_explanation_seeds_no_longer_share_a_setup_file():
    # At 2afaa8b Explanation h80 seeds 7 and 9 wrote byte-identical admin/setup.md, trailing spaces included.
    texts = [generate(Options("explanation", s, "h80")).workspace.texts() for s in range(1, 41)]
    for path in ("admin/setup.md", "admin/guide.md", "admin/faq.md", "admin/holidays.json", "admin/backlog.md", "admin/ideas.md"):
        files = [t[path] for t in texts]
        assert len(set(files)) == len(files), path

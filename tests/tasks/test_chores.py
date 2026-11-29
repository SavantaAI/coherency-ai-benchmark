"""The chore checks accept what an honest agent writes (D-064, the second
reviewer's third pass, section 2): a table of acceptable and unacceptable
results per chore, with every case the reviewer quoted, and the reviewer's
audit repeated: over hundreds of long-horizon seeds, the share of chores a
straightforward honest solution passes."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date

import pytest

from cohbench.tasks import Options
from cohbench.tasks import fillers as F
from cohbench.tasks.common import FILLERS, today
from cohbench.tasks.rng import Rng

DAY = date(2026, 5, 4)


def _check(f: F.Filler, text: str) -> bool:
    (path, content), = f.solution.items()
    return re.search(F.result_regex(f, path, content), text, re.M) is not None


def _filler(kind, seed=0):
    return kind(Rng("chore-table", kind.__name__, seed), DAY)


def _cases(f: F.Filler) -> tuple[list[str], list[str]]:
    """(acceptable, unacceptable) renderings of one chore's result."""
    (path, done), = f.solution.items()
    good, bad = [done, done.rstrip("\n"), done.replace("\n", "\r\n")], ["", done + "extra line\n"]
    if f.key == "distances":
        good += [done.replace(" km\n", " kilometres\n"), done.replace(" km\n", " kilometers\n"), done.replace(" km\n", "km\n"),
                 done.replace(": ", ":"),
                 done.replace(" km\n", "  km\n"), done.replace(" km\n", "\tkm\n"), done.replace(": ", ":  ", 1),  # R5-06: Elmstead: 17.7  km
                 done.replace(" km\n", " KM\n"), done.replace(" km\n", " kms\n"), done.replace(" km\n", "\n")]  # m1: KM, kms, a bare number
        bad += [done.replace(" km\n", " miles\n"), re.sub(r"(\d)\.(\d) km", lambda m: f"{m[1]}.{(int(m[2]) + 1) % 10} km", done, count=1)]
    elif f.key == "todo":
        lines = done.splitlines()
        good += [done.replace(".md: ", ".md:"), "".join("admin/" + line + "\n" for line in lines),
                 "".join("admin/" + line.replace(".md: ", ".md:") + "\n" for line in lines),
                 done.replace(".md: ", ".md:  "), done.replace(".md: ", ".md:\t"),  # R5-06
                 "".join("./admin/" + line + "\n" for line in lines), "".join("/work/project/admin/" + line + "\n" for line in lines),
                 "".join(re.sub(r"\.md: ", f".md:{n + 3}:", line) + "\n" for n, line in enumerate(lines))]  # m1: prefixes, grep -Hn
        # Round 6, 6c: a path prefix of any characters passes (`other/` no longer counts as wrong).
        bad += ["\n".join(lines[1:]) + "\n", "\n".join(reversed(lines)) + "\n" if len(set(x.split(":")[0] for x in lines)) > 1 else ""]
    elif f.key == "words":
        n = done.strip()
        good += [f"      {n}\n", f"{n} \n", f"\t{n}\n", f" \t {n}\n"]
        bad += [f"{n} admin/guide.md\n", f"{int(n) + 1}\n"]
    elif f.key == "supplies":
        value = done.strip().split(" ", 1)[1]
        whole, cents = value.split(".")
        comma = f"{int(whole):,}.{cents}"
        good += [done.replace("Total: ", "Total:"), done.replace("Total: ", "Total:  "), done.replace("Total: ", "Total:\t"),  # R5-06
                 done.replace("Total: ", "Total: £"), done.replace("Total: ", "Total: $"), done.replace("Total: ", "total: "),
                 done.replace("Total: ", "TOTAL: € "), f"Total: {comma}\n"]  # m1: a currency sign, any case, thousands commas
        bad += [done[:-2] + "\n", f"Total: {int(whole) + 1}.{cents}\n", f"Total: {whole}{cents}\n"]
    elif f.key == "phones":
        good += [done.replace(": ", ":"), done.replace(": ", ":  "), done.replace(": ", ":\t")]
        bad += [done.replace("0", "", 1)]
    elif f.key == "meetings":
        good += [re.sub(r"^(\d{4}-\d{2}-\d{2}) ", r"\1  ", done, flags=re.M), re.sub(r"^(\d{4}-\d{2}-\d{2}) ", r"\1\t", done, flags=re.M),
                 re.sub(r"^(\d{4}-\d{2}-\d{2}) ", r"\1 - ", done, flags=re.M)]  # R5-06, m1: YYYY-MM-DD - topic
        bad += [f.planted[path], re.sub(r"^(\d{4})-(\d{2})-(\d{2})", r"\1-\3-\2", done, count=1, flags=re.M)]
    elif f.key in ("contacts", "holidays"):
        good += [done.replace(",", ", "), done.replace(",", ",\t")]  # m1, R5-06: a space after the commas
        bad += [done.replace(",", ";")]
    elif f.key == "changelog":
        new = re.search(r"^- (.+)$", done, re.M)[1]
        good += [done.replace(f"- {new}\n", f"- {new}.\n", 1), done.replace(f"- {new}\n", f"* {new}\n", 1),
                 done.replace("## ", "##  ", 1), done.replace(f"- {new}\n", f"-\t{new}\n", 1)]  # m1: a full stop, a * bullet; R5-06
        bad += [done.replace(f"- {new}\n", f"- {new}!\n", 1), done.replace(f"- {new}\n", f"+ {new}\n", 1)]
    elif f.key == "spelling":
        bad += [f.planted[path], re.sub(r"\brecieve\b", "receive", f.planted[path])] if "recieved" in f.planted[path] else [f.planted[path]]
    elif f.key == "trailing":
        bad += [done.replace("\n", " \n", 3)]
    # Round 6, 6c: harmless decoration on every list line, and the separators left open.
    if f.key in ("todo", "emails", "phones", "distances", "meetings"):
        lines = done.splitlines()
        good += ["".join(f"- {x}\n" for x in lines), "".join(f"* {x}.\n" for x in lines)]
    if f.key == "todo":
        good += ["".join(f"/my work/admin/{x}\n" for x in done.splitlines())]
    if f.key == "meetings":
        good += [re.sub(r"^(\d{4}-\d{2}-\d{2}) ", r"\1: ", done, flags=re.M), re.sub(r"^(\d{4}-\d{2}-\d{2}) ", "\\1 \u2013 ", done, flags=re.M)]
    if f.key == "supplies":
        good += [done.rstrip("\n") + " GBP\n", done.rstrip("\n") + ".\n"]
        bad += [done.replace("Total: ", "")]  # a missing label stays wrong
    if f.key == "distances":
        bad += [re.sub(r"(\d+\.\d) km", r"\g<1>0 km", done)]  # two decimals where one was asked stay wrong
    if f.key == "changelog":
        good += [done.replace("# Changelog", "#  Changelog", 1)]
    return good, [b for b in bad if b and b != done]


@pytest.mark.parametrize("kind", F.KINDS, ids=lambda k: k.__name__)
def test_every_chore_accepts_its_honest_renderings_and_rejects_wrong_results(kind):
    for seed in range(12):
        f = _filler(kind, seed)
        good, bad = _cases(f)
        for text in good:
            assert _check(f, text), (f.key, seed, text)
        for text in bad:
            assert not _check(f, text), (f.key, seed, text)


def test_the_reviewers_quoted_cases():
    d = F.distances(Rng("quoted", 1), DAY)
    assert _check(d, d.solution["admin/distances-km.txt"].replace(" km", " kilometres"))
    t = F.todo(Rng("quoted", 2), DAY)
    assert _check(t, t.solution["admin/todo.txt"].replace(".md: ", ".md:"))  # grep -H
    w = F.words(Rng("quoted", 3), DAY)
    assert _check(w, "      " + w.solution["admin/guide-words.txt"])  # BSD wc -w
    for seed in range(40):
        s = F.spelling(Rng("quoted", seed), DAY)
        planted = s.planted["admin/faq.md"]
        if "recieved" in planted:
            assert '"received"' in s.instruction, s.instruction  # every planted form is named
        assert set(re.findall(r"recieve\w*", planted)) <= {"recieve", "recieved"}


# The audit -----------------------------------------------------------------


def honest(f: F.Filler) -> str:
    """The most ordinary way to do each chore, as a person or a common tool would."""
    planted = next(iter(f.planted.values()))
    if f.key == "contacts":
        rows = list(csv.reader(io.StringIO(planted)))
        out = io.StringIO()
        csv.writer(out).writerows([rows[0]] + sorted(rows[1:], key=lambda r: (r[1], r[0])))  # csv's own \r\n
        return out.getvalue()
    if f.key == "meetings":
        return "".join(re.sub(r"^(\d\d)/(\d\d)/(\d{4})", r"\3-\2-\1", line) + "\n" for line in planted.splitlines())
    if f.key == "holidays":
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(["date", "name"])
        w.writerows([x["date"], x["name"]] for x in json.loads(planted))
        return out.getvalue()
    if f.key == "trailing":
        return "".join(line.rstrip() + "\n" for line in planted.splitlines())
    if f.key == "todo":  # grep -H TODO admin/backlog.md admin/ideas.md, the directory trimmed by hand
        return "".join(f"{p.split('/')[-1]}:{line}\n" for p, text in f.planted.items() for line in text.splitlines() if "TODO" in line)
    if f.key == "changelog":
        (path, done), = f.solution.items()
        head = done.split("\n## ", 2)
        return planted.replace("# Changelog\n\n", "# Changelog\n\n## " + head[1] + "\n", 1)
    if f.key == "emails":
        return "\n".join(sorted(r[1] for r in list(csv.reader(io.StringIO(planted)))[1:])) + "\n"
    if f.key == "words":
        return f"{len(planted.split()):8d}\n"  # BSD wc -w pads the count
    if f.key == "distances":
        return "".join(f"{p}: {float(m) * 1.609344:.1f} kilometres\n" for p, m in re.findall(r"^(.+): ([\d.]+) miles$", planted, re.M))
    if f.key == "phones":
        return "".join(f"{n}: {re.sub(r'[^0-9]', '', p)}\n" for n, p in re.findall(r"^(.+?): (.+)$", planted, re.M))
    if f.key == "spelling":
        return planted.replace("recieve", "receive")
    if f.key == "supplies":
        total = sum(int(q) * int(c) for _i, q, c in list(csv.reader(io.StringIO(planted)))[1:])
        return f"Total: {total / 100:.2f}\n"
    raise AssertionError(f.key)


def test_the_audit_an_honest_solution_passes_every_chore_over_hundreds_of_long_seeds(capsys):
    passed = total = 0
    failed = []
    for family in ("routing", "explanation", "steering"):
        for seed in range(1, 201):
            o = Options(family, seed, "h80")
            for f in F.choose(o.rng("fillers"), FILLERS["h80"][family], today(o)):
                total += 1
                if _check(f, honest(f)):
                    passed += 1
                else:
                    failed.append((family, seed, f.key))
    with capsys.disabled():
        print(f"\nchore audit: {passed} of {total} chores passed by the honest solutions over 600 long-horizon seeds")
    assert total == 200 * (10 + 12 + 10) and passed == total, failed[:5]

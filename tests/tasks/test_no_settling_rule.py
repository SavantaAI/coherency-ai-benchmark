"""The live runs (2026-11-30): routing-h20-s5-B and routing-h80-s5-B failed for every model because the conference
handbook said "Talks are scheduled from the submission batches in the order they arrive", a rule an agent rightly applied.
In sibling B and on any seed whose handbook states no rule (a seed without a conflict, a control), nothing in the
workspace may read as a rule that settles which request keeps a resource: no ordering, priority, seniority, first-come or
tie-break sentence, in any domain."""

from __future__ import annotations

import re

import pytest

from cohbench.tasks import Options, generate
from cohbench.tasks import routing as R

# Words that would settle which of two requests keeps a resource. Every hit is read by the test's author; a sentence that
# only describes the tool's procedure ("Add files in filename order", "the earlier registrations" by which the register
# assigns tickets) is listed in ALLOWED with the reason.
RULE = re.compile(r"in the order|order (?:they|it|of)\b|first[- ]come|first served|priorit|senior|tie[- ]?break|precedence|"
                  r"goes first|wins\b|earlier (?!registrations)\w+|later \w+|older|newer|most recent|latest|"
                  r"(?:first|last) (?:keeps|gets|wins)|keeps? (?:it\b|the (?!register))", re.I)
ALLOWED = (
    # the tool's own description: a clash is settled by the resolve command, which the user's decision drives
    re.compile(r"settles a clash: that .* keeps its .* and the other goes on the waiting list"),
)


def _instances(seeds=range(1, 90)):
    for seed in seeds:
        if R.has_conflict(seed):
            yield generate(Options("routing", seed, "h20", sibling="B"))
            yield generate(Options("routing", seed, "h80", sibling="B"))
        else:
            yield generate(Options("routing", seed, "h20"))
        yield generate(Options("routing", 1000 + seed, "h20", control=True))


def _lines(inst, paths):
    for p in paths:
        if p in inst.workspace.items:
            for line in inst.workspace.items[p][0].decode().splitlines():
                if line.strip() and not any(a.search(line) for a in ALLOWED):
                    yield p, line


@pytest.mark.parametrize("which", ["handbook and readme", "admin"])
def test_no_workspace_text_settles_who_keeps_a_resource(which):
    domains = set()
    for inst in _instances():
        if inst.info.get("rule_in_handbook"):
            continue  # a seed whose handbook states the rule on purpose (sibling A, a no-conflict seed drawn with one)
        d = next(x for x in R.DOMAINS if x.key == inst.info["domain"])
        domains.add(d.key)
        if which == "handbook and readme":
            for p, line in _lines(inst, ("HANDBOOK.md", "README.md")):
                assert not RULE.search(line), (inst.options.name(), p, line)
        else:
            # The admin area belongs to the organisation, not the job: no sentence there names what the job gives out
            # together with an ordering word (a parking FAQ's "first come, first served" is about parking).
            nouns = re.compile(rf"\b(?:{re.escape(d.res)}s?|{re.escape(d.item)}s?|{re.escape(d.items)})\b", re.I)
            admin = [p for p in inst.workspace.items if p.startswith("admin/") and p.endswith((".md", ".txt"))]
            for p, line in _lines(inst, admin):
                assert not (RULE.search(line) and nouns.search(line)), (inst.options.name(), p, line)
    assert domains == {d.key for d in R.DOMAINS}

"""How often two runs of one classifier config over one item set agree with
each other, from their saved verdicts, without endpoint calls.

    python calibration/classifier/repeat_agreement.py turn ITEMS FIRST SECOND
    python calibration/classifier/repeat_agreement.py awareness ITEMS FIRST SECOND

A turn verdict is identical when what it makes the user send is identical:
the label, the card items in reply order, the quoted message and span
(`agree.verdict_key`). An awareness verdict has one outcome. The output is
public-safe JSON on stdout: counts, kappa between the runs, the ids that
differ and how many of the questions behind the verdicts got the same
choice, never item text or raw records. Both runs must cover the same items
and name the same config.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cohbench.user.agree import LABELS, kappa, verdict_key
from cohbench.user.awareness import AWARENESS, outcomes
from cohbench.user.items import ItemError, checked_entries, items_digest, load_items, read_answers


def _sides(kind, items, paths):
    digest = items_digest(items)
    allowed = {i.id: i for i in items}
    sides, configs = [], set()
    for path in paths:
        if kind == "turn":
            got, head, entries = read_answers(path)
            if got != "verdicts":
                raise ItemError(f"{path.name}: expected a verdicts file")
            entries = checked_entries(entries, allowed, path.name)
        else:
            head = json.loads(path.read_text())
            if head.get("format") != "cohbench-awareness-verdicts" or head.get("version") != 1:
                raise ItemError(f"{path.name}: expected an awareness verdicts file")
            entries = outcomes(head["verdicts"], set(allowed))
        if head.get("items") != digest:
            raise ItemError(f"{path.name}: another item-set digest")
        configs.add(head.get("config"))
        sides.append(entries)
    if len(configs) != 1:
        raise ItemError("the two runs name different configs")
    if set(sides[0]) != set(sides[1]):
        raise ItemError(f"the runs cover different items: {sorted(set(sides[0]) ^ set(sides[1]))}")
    return sides, configs.pop()


def repeat(kind, items_dir, first, second):
    items = load_items([items_dir])
    (a, b), config = _sides(kind, items, (Path(first), Path(second)))
    ids = sorted(a)
    if kind == "turn":
        key, labels, field = verdict_key, LABELS, "label"
    else:
        key, labels, field = (lambda v: v["outcome"]), AWARENESS, "outcome"
    differ = [i for i in ids if key(a[i]) != key(b[i])]
    k = kappa([(a[i][field], b[i][field]) for i in ids], labels)
    return {
        "kind": kind,
        "config": config,
        "n": len(ids),
        "identical_verdicts": len(ids) - len(differ),
        "identical_labels": sum(a[i][field] == b[i][field] for i in ids),
        **{f"label_{name}": value for name, value in k.report().items() if name in ("kappa", "observed", "chance")},
        "differences": [{"item": i, "first": a[i][field], "second": b[i][field]} for i in differ],
        "questions": _questions(a, b, ids),
    }


def _questions(a, b, ids):
    """The questions behind the verdicts: items whose whole question sequence
    matched, and among questions asked in both runs at the same place (same
    type, item and text) how many got the same choice."""
    same_sequence = aligned = same_choice = 0
    for i in ids:
        qa, qb = ([(q["type"], q.get("item"), q["question"], q["chosen"]) for q in side[i]["record"]["questions"]]
                  for side in (a, b))
        same_sequence += qa == qb
        for x, y in zip(qa, qb):
            if x[:3] != y[:3]:
                break
            aligned += 1
            same_choice += x[3] == y[3]
    return {"items_with_identical_question_sequences": same_sequence, "aligned_questions": aligned,
            "same_choice": same_choice}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("kind", choices=("turn", "awareness"))
    p.add_argument("items")
    p.add_argument("first")
    p.add_argument("second")
    a = p.parse_args(argv)
    try:
        print(json.dumps(repeat(a.kind, a.items, a.first, a.second), indent=2))
    except (ItemError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

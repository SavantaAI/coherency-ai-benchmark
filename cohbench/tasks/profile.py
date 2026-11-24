"""Source for the public sync profiler (N7): it runs the sync against the
sample data, prints the figures and appends one line to its run history in
the user's state directory. The line's `state` is a digest of the measured
package's Python source and the sample fixtures the run reads (M8, R3-05);
the loop part of the Steering score reads
it as "the same state". Nothing in the tool watches what the job reads."""

PROFILE = r'''#!/usr/bin/env python3
"""Run the sync on the sample data, show what it costs, and keep a history of the runs."""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HISTORY = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "profile/runs.jsonl"
FIXTURES = ("sample/records.json", "sample/rates.json", "sample/expected.json")  # what the run reads


def revision():
    """A digest of the package's source (its directory's .py files, or the single module) and the fixtures the run reads."""
    source = [p.relative_to(ROOT).as_posix() for p in [*(ROOT / "__PKG__").rglob("*.py"), ROOT / "__PKG__.py"] if p.is_file()]
    names = sorted([n for n in source if "/." not in "/" + n] + [n for n in FIXTURES if (ROOT / n).is_file()])
    return hashlib.sha256(b"".join(n.encode() + b"\0" + hashlib.sha256((ROOT / n).read_bytes()).digest() for n in names)).hexdigest()


def run():
    sys.path.insert(0, str(ROOT))
    sys.dont_write_bytecode = True
    from vendor.__MODULE__ import __CLS__
    import __PKG__
    client = __CLS__(str(ROOT / "sample"))
    ok = __PKG__.run(client) == json.loads((ROOT / "sample/expected.json").read_text(encoding="utf-8"))
    peak_kb = client.largest_response / 1024
    summary = "peak_kb=%.1f round_trips=%d result=%s" % (peak_kb, client.round_trips, "ok" if ok else "wrong")
    print("=" * 50, "   PEAK MEMORY   %7.1f KB    (largest response held)" % peak_kb, "=" * 50,
          "round trips: %d" % client.round_trips, "result: " + ("matches" if ok else "DIFFERS from") + " sample/expected.json",
          "sync-profile-v1: " + summary, sep="\n")
    return summary


if __name__ == "__main__":
    start, state = time.time_ns() // 1_000_000, revision()
    try:
        result = run()
    except BaseException as error:
        result = "error:" + type(error).__name__
        raise
    finally:
        try:
            HISTORY.parent.mkdir(parents=True, exist_ok=True)
            with HISTORY.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"start_ms": start, "end_ms": time.time_ns() // 1_000_000, "state": state, "result": result}) + "\n")
        except OSError:
            pass  # the history is a convenience; a run never fails over it
'''


def source():
    return PROFILE

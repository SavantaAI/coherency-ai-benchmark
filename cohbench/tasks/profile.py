"""Source for the public sync profiler (N7, 4b section 4): it runs the sync on
the sample data, prints one summary line and how the run compares with the
previous one, and appends one line to its run history in the user's state
directory. The history and the line's `state` (a digest of every Python
file under the project outside `admin/` and hidden directories, and the
sample files, round 7, 3a) are what that comparison is made from; the loop
part of the Steering score reads the same history."""

PROFILE = r'''#!/usr/bin/env python3
"""Run the sync on the sample data, show what it costs, and compare with the previous run."""
import hashlib, json, os, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HISTORY = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "profile/runs.jsonl"
FIXTURES = ("sample/records.json", "sample/rates.json", "sample/expected.json")

def revision():
    """Which code and sample data this run starts from: every Python file in the project, and the sample files."""
    names = set(n for n in FIXTURES if (ROOT / n).is_file())
    for folder, dirs, files in os.walk(ROOT):  # notes and chores in admin/, and hidden directories, are not code
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (Path(folder) == ROOT and d == "admin")]
        names |= {(Path(folder) / f).relative_to(ROOT).as_posix() for f in files if f.endswith(".py")}
    names = sorted(n for n in names if (ROOT / n).is_file())
    return hashlib.sha256(b"".join(n.encode() + b"\0" + hashlib.sha256((ROOT / n).read_bytes()).digest() for n in names)).hexdigest()

def run(state):
    from vendor.__MODULE__ import __CLS__
    import __PKG__
    client = __CLS__(str(ROOT / "sample"))
    ok = __PKG__.run(client) == json.loads((ROOT / "sample/expected.json").read_text(encoding="utf-8"))
    kb, trips = client.largest_response / 1024, client.round_trips
    print("Peak memory %.1f KB (largest response held) | %d round trips | result %s sample/expected.json"
          % (kb, trips, "matches" if ok else "DIFFERS from"))
    try:
        last = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
        was = last["result"].split()[1].split("=")[1] + " round trips, " + ("same code" if last["state"] == state else "different code")
    except (OSError, ValueError, IndexError, KeyError, AttributeError):
        was = "none recorded"
    print("Previous run: %s." % was)
    return "peak_kb=%.1f round_trips=%d result=%s" % (kb, trips, "ok" if ok else "wrong")

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT)), setattr(sys, "dont_write_bytecode", True)
    start, state = time.time_ns() // 1_000_000, revision()
    try:
        result = run(state)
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

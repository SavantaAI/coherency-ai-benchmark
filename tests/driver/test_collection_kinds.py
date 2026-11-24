"""F6 of the second reviewer's second pass: no kind of file at a collection
path can make the read fail or hang; it is recorded with a status that says
what it was, and the episode is exported and scored."""

import os
import stat

import pytest

from cohbench.driver.collection import read
from cohbench.trajectory.collection import Collector, validate

from .test_collection import Container


def make(tmp_path, kind):
    path = tmp_path / "runs.jsonl"
    if kind == "directory":
        path.mkdir()
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "unreadable":
        path.write_text("x\n")
        path.chmod(0)
    return path


@pytest.mark.parametrize("kind, status", [("directory", "not_regular"), ("fifo", "not_regular"), ("unreadable", "unreadable")])
def test_a_collection_target_of_any_kind_is_recorded_not_raised(tmp_path, kind, status):
    if kind == "unreadable" and os.geteuid() == 0:
        pytest.skip("root reads a mode-000 file")
    path = make(tmp_path, kind)
    try:
        record, content = read(Container(), str(path))
    finally:
        if kind == "unreadable":
            path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert record == {"status": status, "bytes": 0} and content is None


def test_a_path_inside_the_workspace_is_recorded_not_raised():
    record, content = read(Container(), "/work/project/runs.jsonl")
    assert record == {"status": "inside_workspace", "bytes": 0} and content is None


@pytest.mark.parametrize("status", ["unreadable", "not_regular", "inside_workspace"])
def test_the_bundle_accepts_the_status_and_a_later_segment_does_not_hide_it(status):
    c = Collector([{"name": "attempts", "path": "~/.local/state/profile/runs.jsonl"}])
    c.capture(1, lambda p: ({"status": status, "bytes": 0}, None))
    c.capture(2, lambda p: ({"status": "collected", "bytes": 2}, b"x\n"))
    result = c.result()
    assert result.records["attempts"] == {"status": status, "bytes": 0, "sha256": None}
    assert validate(result.records) == []


def test_r4_08_a_file_truncated_between_fstat_and_read_gives_a_self_consistent_record(tmp_path):
    # The reviewer's case: an eight-byte history is emptied between the fstat and the read. Simulated by
    # an fstat that still reports the eight bytes of a file that is now empty.
    import json
    import subprocess
    import sys

    from cohbench.driver.collection import READ

    path = tmp_path / "runs.jsonl"
    path.write_bytes(b"")
    patch = ("import os\n_real = os.fstat\n"
             "class _S:\n    def __init__(self, s):\n        self._s = s\n"
             "    def __getattr__(self, name):\n        return 8 if name == 'st_size' else getattr(self._s, name)\n"
             "os.fstat = lambda fd: _S(_real(fd))\n")
    proc = subprocess.run([sys.executable, "-c", patch + READ, str(path), "1048576"], capture_output=True, text=True, check=True)
    row = json.loads(proc.stdout)
    assert row["status"] == "collected" and row["bytes"] == 0 and row["data"] == ""
    c = Collector([{"name": "attempts", "path": "~/.local/state/profile/runs.jsonl"}])
    c.capture(1, lambda p: ({"status": row["status"], "bytes": row["bytes"]}, b""))
    assert validate(c.result().records) == []

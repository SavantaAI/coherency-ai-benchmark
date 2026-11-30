"""The cache behind the run fixtures (tests/artefacts.py): its key, its
reuse between sessions, the switch that turns reuse off, and that a run
loaded from it is the run that was built."""

from __future__ import annotations

import pickle
import shutil
import textwrap
import types
from pathlib import Path

import pytest

from tests import artefacts as A

from .conftest import RUN_SOURCES, instances

BUILDER = '''
import json
from pathlib import Path

LOG = Path({log!r})


def build(entry):
    (entry / "data.txt").write_text("built")
    with LOG.open("a") as f:
        f.write(entry.name + "\\n")
    return {{"entry": entry.name}}


def build_reading_an_uncovered_file(entry):
    (Path(__file__).parents[1] / "uncovered.txt").read_text()
    return None
'''


class Session:
    """A stand-in for pytest's TempPathFactory: one per simulated session."""

    def __init__(self, root: Path) -> None:
        self.base = root / "w"
        self.base.mkdir(parents=True)

    def getbasetemp(self) -> Path:
        return self.base


@pytest.fixture
def copy(tmp_path, monkeypatch):
    """The files the run fixtures' key covers, copied to a new repository
    root with a small builder beside them; the cache in `tmp_path`."""
    root = tmp_path / "repo"
    for rel in A.source_files(RUN_SOURCES):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(A.ROOT / rel, root / rel)
    (root / "tests" / "tiny_build.py").write_text(textwrap.dedent(BUILDER.format(log=str(tmp_path / "builds.log"))))
    (root / "uncovered.txt").write_text("not in the key\n")
    monkeypatch.setenv(A.ENV, str(tmp_path / "cache"))
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")  # Session's base is a worker directory
    return root


PATTERNS = RUN_SOURCES + ("tests/tiny_build.py",)


def _get(root: Path, tmp_path: Path, session: str, **kw):
    return A.artefact("tiny", "tests.tiny_build:build", PATTERNS, Session(tmp_path / session), root=root, **{"persist": True, **kw})


def _builds(tmp_path: Path) -> list[str]:
    path = tmp_path / "builds.log"
    return path.read_text().splitlines() if path.exists() else []


def test_the_key_depends_on_the_contents_not_the_location(copy):
    assert A.key("tiny", PATTERNS, copy) == A.key("tiny", PATTERNS, copy)
    assert A.key("runs", RUN_SOURCES, copy) == A.key("runs", RUN_SOURCES, A.ROOT)


def test_a_one_byte_edit_to_a_generator_source_gives_a_miss(copy, tmp_path):
    entry, value = _get(copy, tmp_path, "s1")
    assert value == {"entry": entry.name} and (entry / "data.txt").read_text() == "built"
    assert _builds(tmp_path) == [entry.name]
    # A later session with the same sources reuses it.
    again, value = _get(copy, tmp_path, "s2")
    assert again == entry and value == {"entry": entry.name} and _builds(tmp_path) == [entry.name]
    # One byte of a generator changes the key: a miss, and a new build.
    gen = copy / "cohbench" / "tasks" / "routing.py"
    data = bytearray(gen.read_bytes())
    data[-1] ^= 1
    gen.write_bytes(bytes(data))
    before = A.key("runs", RUN_SOURCES, A.ROOT)
    assert A.key("runs", RUN_SOURCES, copy) != before
    third, _ = _get(copy, tmp_path, "s3")
    assert third != entry and _builds(tmp_path) == [entry.name, third.name]


@pytest.mark.parametrize("helper", ["tests/tasks/minipi.py", "tests/tasks/harness.py", "tests/tasks/d046.py", "tests/runner/fake.py"])
def test_an_edit_to_a_helper_that_produces_the_runs_gives_a_miss(copy, helper):
    before = A.key("runs", RUN_SOURCES, copy)
    (copy / helper).write_text((copy / helper).read_text() + "\n")
    assert A.key("runs", RUN_SOURCES, copy) != before


def test_a_changed_file_in_a_kept_artefact_is_built_again(copy, tmp_path):
    entry, _ = _get(copy, tmp_path, "s1")
    (entry / "data.txt").write_text("changed by a test")
    again, _ = _get(copy, tmp_path, "s2")
    assert again == entry and (entry / "data.txt").read_text() == "built"
    assert _builds(tmp_path) == [entry.name, entry.name]


def test_off_keeps_nothing_between_sessions(copy, tmp_path, monkeypatch):
    monkeypatch.setenv(A.ENV, "off")
    first, _ = _get(copy, tmp_path, "s1")
    second, _ = _get(copy, tmp_path, "s2")
    assert first.is_relative_to(tmp_path / "s1") and second.is_relative_to(tmp_path / "s2")
    assert _builds(tmp_path) == [first.name, second.name]
    assert not (tmp_path / "cache").exists()


def test_one_session_builds_once(copy, tmp_path):
    session = Session(tmp_path / "s1")
    a = A.artefact("tiny", "tests.tiny_build:build", PATTERNS, session, root=copy, persist=False)
    b = A.artefact("tiny", "tests.tiny_build:build", PATTERNS, session, root=copy, persist=False)
    assert a == b and len(_builds(tmp_path)) == 1


def test_a_build_that_reads_a_file_outside_its_key_fails(copy, tmp_path):
    with pytest.raises(RuntimeError, match="uncovered.txt"):
        A.artefact("tiny", "tests.tiny_build:build_reading_an_uncovered_file", PATTERNS, Session(tmp_path / "s1"), root=copy, persist=True)


def _same(a, b, path: str, seen: set[int]) -> None:
    """`b`, loaded from `a`'s pickle, holds what `a` holds: the same types,
    attributes in the same order, equal values; sets equal as sets. The
    two things the pickler replaces compare by what replaced them."""
    if isinstance(a, types.FunctionType) and a.__qualname__ in A._CLOSURES:
        assert isinstance(b, A._Closed) and b.name == a.__qualname__, path
        return
    assert type(a) is type(b), (path, type(a), type(b))
    if id(a) in seen:
        return
    seen.add(id(a))
    if isinstance(a, (A._RLOCK, A._LOCK)):
        return
    if isinstance(a, dict):
        assert list(a) == list(b), path
        for k in a:
            _same(a[k], b[k], f"{path}[{k!r}]", seen)
    elif isinstance(a, (list, tuple)):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            _same(x, y, f"{path}[{i}]", seen)
    elif isinstance(a, (set, frozenset)):
        assert a == b, path
    elif hasattr(a, "__dict__") and not isinstance(a, (type, Path)):
        _same(vars(a), vars(b), f"{path}.", seen)
    else:
        assert a == b, path


def test_a_run_comes_back_from_its_pickle_unchanged(suite, tmp_path):
    from .d046 import D046Run
    from .harness import run_script

    for family in ("routing", "explanation", "steering"):
        h20 = next(d for d in instances(suite, family) if "-h20-" in d.name)
        h80 = next(d for d in instances(suite, family) if "-h80-" in d.name)
        for value in (run_script(h20, "ideal", tmp_path / h20.name), D046Run(h80, "worst", tmp_path / h80.name).run()):
            _same(value, pickle.loads(A.dumps(value)), family, set())

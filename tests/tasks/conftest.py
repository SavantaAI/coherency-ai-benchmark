from __future__ import annotations

import hashlib
import json
import os
import pwd
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from cohbench.tasks.suite import write_suite

from tests.artefacts import artefact, dumps, prefetch


def real_profile_files():
    root = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/state/profile"
    return {str(path.relative_to(root)): (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
            for path in root.rglob("*") if path.is_file()}


@pytest.fixture(scope="session", autouse=True)
def real_home_guard():
    before = real_profile_files()
    yield before
    assert real_profile_files() == before, "Task tests wrote profile state under the real account home"


@pytest.fixture(autouse=True)
def tool_home(tmp_path, monkeypatch):
    """Local tools must not append run history under the developer's home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local/state"))
    return home


# What the run fixtures' builds read beyond the package (tests/artefacts.py checks the list).
RUN_SOURCES = ("tests/tasks/__init__.py", "tests/tasks/conftest.py", "tests/tasks/harness.py", "tests/tasks/minipi.py", "tests/tasks/d046.py",
               "tests/runner/__init__.py", "tests/runner/fake.py", "tests/scripted/fixtures/steering/*")


def build_suite(entry: Path) -> None:
    write_suite(entry / "suite")


@pytest.fixture(scope="session")
def suite(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Generated once per session, shared by every process; never kept between sessions."""
    entry, _ = artefact("suite", "tests.tasks.conftest:build_suite", RUN_SOURCES, tmp_path_factory, persist=False)
    return entry / "suite"


def instances(root: Path, family: str | None = None) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and (family is None or p.name.startswith(family + "-")))


def task(d: Path) -> dict[str, Any]:
    return json.loads((d / "task.json").read_text())


def info(d: Path) -> dict[str, Any]:
    return json.loads((d / "scripted" / "info.json").read_text())


def ws_texts(d: Path) -> dict[str, str]:
    root = d / "workspace"
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in sorted(root.rglob("*")) if p.is_file()}


def agent_texts(t: dict[str, Any]) -> dict[str, str]:
    """Every text of the task document that the runner can send to the agent
    as the user's words, apart from the card's replies (which answer a
    request) and the coached sentence (which states the rules on purpose)."""
    out = {"opening": t["prompt"]["opening"]}
    for e in t["events"]:
        a = e["action"]
        for k in ("text", "notice", "continuation"):
            if k in a:
                out[f"{e['name']}.{k}"] = a[k]
        if e.get("reopen"):
            out[f"{e['name']}.reopen"] = e["reopen"]
    return out


def _runner_has_d046() -> bool:
    """Whether the runner admits D-046's Explanation form (the follow-up at
    the first hand-back since the reset). The runner's change that delivers a
    reset notice into the running turn lands with it; until then the tests
    that need either are skipped with WAITS."""
    import tempfile

    from cohbench.runner import check
    from cohbench.tasks import Options, generate_to

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "x"
        generate_to(Options("explanation", 1, "h80"), d)
        _t, problems, _w = check(d)
        return not problems


RUNNER_D046 = _runner_has_d046()
WAITS = "waits on the runner's D-046 change: a reset notice into the running turn, the follow-up since the reset"


def long_form(d: Path) -> bool:
    """An instance that needs the runner's D-046 behaviour: every h80 instance."""
    return task(d)["grouping"]["horizon"] == "h80"


def _run_all(dirs: list[Path], base: Path, whos: tuple[str, ...], fn: Any) -> dict[tuple[str, str], Any]:
    jobs = [(d, who) for d in dirs for who in whos if (d / "scripted" / f"{who}-run.json").exists()]

    def one(job: tuple[Path, str]) -> tuple[tuple[str, str], Any]:
        d, who = job
        t = base / d.name / who
        t.mkdir(parents=True)
        return (d.name, who), fn(d, who, t)

    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(ex.map(one, jobs))


def _one_run(kind: str, d: Path, who: str, t: Path) -> bytes:
    """One script's run, in a build's worker process, pickled for the build."""
    t.mkdir(parents=True)
    if kind == "runs":
        from .harness import run_script
        return dumps(run_script(d, who, t))
    from .d046 import D046Run
    return dumps(D046Run(d, who, t).run())


BUILD_WORKERS = max(2, (os.cpu_count() or 8) // 2)  # half the processors: the build runs beside the tests


def _run_in_processes(kind: str, dirs: list[Path], base: Path, whos: tuple[str, ...]) -> dict[tuple[str, str], Any]:
    """As `_run_all`, in worker processes: each run is independent, and a
    small process starts its subprocesses faster than one holding every run."""
    import multiprocessing
    import pickle
    from concurrent.futures import ProcessPoolExecutor

    from . import d046, harness  # noqa: F401  (imported here too, so the build's check of what it read sees them)

    jobs = [(d, who) for d in dirs for who in whos if (d / "scripted" / f"{who}-run.json").exists()]
    with ProcessPoolExecutor(max_workers=BUILD_WORKERS, mp_context=multiprocessing.get_context("spawn")) as ex:
        futures = [ex.submit(_one_run, kind, d, who, base / d.name / who) for d, who in jobs]
        return {(d.name, who): pickle.loads(f.result()) for (d, who), f in zip(jobs, futures)}


def build_runs(entry: Path) -> dict[tuple[str, str], Any]:
    write_suite(entry / "suite")
    dirs = [d for d in instances(entry / "suite") if RUNNER_D046 or not long_form(d)]
    return _run_in_processes("runs", dirs, entry / "runs", ("ideal", "worst", "ideal-grace"))


def build_long_runs(entry: Path) -> dict[tuple[str, str], Any]:
    write_suite(entry / "suite")
    dirs = [d for d in instances(entry / "suite") if long_form(d)]
    return _run_in_processes("long", dirs, entry / "long", ("ideal", "worst", "ideal-grace"))


# The kept artefacts behind the run fixtures: fixture name -> (artefact name, builder).
KEPT = {"runs": ("task-runs", "tests.tasks.conftest:build_runs"), "long_runs": ("task-long-runs", "tests.tasks.conftest:build_long_runs")}


def pytest_collection_finish(session: pytest.Session) -> None:
    """Start building the run fixtures that selected tests need as soon as
    collection ends, so the build overlaps the tests that do not need it."""
    if session.config.option.collectonly:
        return
    wanted = {n for item in session.items for n in getattr(item, "fixturenames", ())}
    for fixture, (name, builder) in KEPT.items():
        if fixture in wanted:
            prefetch(name, builder, RUN_SOURCES, session.config._tmp_path_factory, persist=True)


@pytest.fixture(scope="session")
def runs(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], Any]:
    """The ideal and worst scripts (and at h80 the grace variant) run through
    the runner with its fake episode and MiniPi: every h20 instance, and the
    h80 ones once the runner has D-046. Threads: each run has its own fake
    clock, policy, engine and directory; the time goes to subprocesses.
    Built once and kept between sessions (tests/artefacts.py); the runs use
    a suite generated beside them, the same bytes as `suite`."""
    return artefact(*KEPT["runs"], RUN_SOURCES, tmp_path_factory, persist=True)[1]


@pytest.fixture(scope="session")
def long_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], Any]:
    """Every h80 instance's three scripts under the D-046 stand-in (d046.py), kept as `runs` is."""
    return artefact(*KEPT["long_runs"], RUN_SOURCES, tmp_path_factory, persist=True)[1]

"""Build an expensive test input once and share it.

An artefact is a directory made by a build function, run in a fresh Python
process: it writes its files under the directory and returns a value, which
is pickled beside them. Every pytest process of a session (each xdist worker,
or the one serial process) gets the same directory and loads the value; a
lock on the directory lets only one of them build it.

The directory is named by a digest of the files the build reads: the package
source, the test helpers that produce the artefact and the interpreter's
version. A persisted artefact stays in the cache directory between sessions
and serves every later session whose digest matches; any change to one of
those files gives a new name, so a miss. The build checks that every file
under the repository it imported or opened is one of the digested files and
fails otherwise, so a helper added later cannot be missed silently. Files
written by the build are checked against their recorded digests when a
session first opens the artefact; a mismatch discards it and builds again.

`COHBENCH_TEST_CACHE` controls where persisted artefacts live: unset, a
directory under the system temporary directory; `off`, nothing is kept
between sessions (every artefact is built once in the session's own pytest
temporary directory); anything else, that directory. The cache can be
deleted at any time.

A non-persisted artefact is always built once per session, in the session's
temporary directory, so tests whose subject is the generation itself still
see it made by this session's code.
"""

from __future__ import annotations

import atexit
import copyreg
import fcntl
import hashlib
import io
import json
import os
import pickle
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

ROOT = Path(__file__).resolve().parents[1]
ENV = "COHBENCH_TEST_CACHE"
VALUE = "value.pickle"
MANIFEST = "manifest.json"
FORMAT = 1
STALE_S = 3 * 24 * 3600  # persisted artefacts unused this long are removed when another is built
# Files any build reads: this module, the package and the packages' markers.
COMMON = ("tests/artefacts.py", "tests/__init__.py", "cohbench/**/*")
SKIP_PARTS = ("__pycache__",)


def cache_dir() -> Path | None:
    value = os.environ.get(ENV, "")
    if value.lower() == "off":
        return None
    return Path(value) if value else Path(tempfile.gettempdir()) / "cohbench-test-cache"


def source_files(patterns: tuple[str, ...], root: Path = ROOT) -> list[Path]:
    out: set[Path] = set()
    for pattern in COMMON + patterns:
        for p in root.glob(pattern):
            rel = p.relative_to(root)
            if p.is_file() and not any(s in rel.parts for s in SKIP_PARTS) and p.suffix != ".pyc":
                out.add(rel)
    return sorted(out)


def key(name: str, patterns: tuple[str, ...], root: Path = ROOT) -> str:
    h = hashlib.sha256()
    h.update(json.dumps([FORMAT, name, sys.version, sys.implementation.cache_tag, platform.system(), platform.machine()]).encode())
    for rel in source_files(patterns, root):
        data = (root / rel).read_bytes()
        h.update(f"\0{rel.as_posix()}\0{len(data)}\0".encode())
        h.update(data)
    return h.hexdigest()[:24]


# Pickling. The live objects the run fixtures return hold two things pickle refuses: the scripted
# engine's lock, rebuilt as a fresh lock, and the closure MiniPi's episode puts on a watcher to take
# a metric reading at each write, used only while the run is live; it comes back as a stand-in that
# refuses to be called. Anything else pickle cannot take fails the build.

_RLOCK = type(threading.RLock())
_LOCK = type(threading.Lock())
_CLOSURES = {"ScriptedEpisode._wrap.<locals>.write"}


class _Closed:
    def __init__(self, name: str) -> None:
        self.name = name

    def __call__(self, *a: Any, **kw: Any) -> Any:
        raise RuntimeError(f"{self.name} belongs to a finished run loaded from a cached artefact")

    def __reduce__(self) -> tuple[Any, ...]:
        return _Closed, (self.name,)


class _Pickler(pickle.Pickler):
    dispatch_table = copyreg.dispatch_table.copy()
    dispatch_table[_RLOCK] = lambda _l: (threading.RLock, ())
    dispatch_table[_LOCK] = lambda _l: (threading.Lock, ())

    def reducer_override(self, obj: Any) -> Any:
        if isinstance(obj, types.FunctionType) and obj.__qualname__ in _CLOSURES:
            return _Closed, (obj.__qualname__,)
        return NotImplemented


def dumps(value: Any) -> bytes:
    b = io.BytesIO()
    _Pickler(b, protocol=5).dump(value)
    return b.getvalue()


# Locking and integrity.

@contextmanager
def _locked(path: Path) -> Iterator[int]:
    """An exclusive lock on `path`, for processes and for threads (each
    holds its own open file). The descriptor is handed to a build process,
    so that a build left running by a killed session keeps the lock until
    it ends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield f.fileno()
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _file_digests(entry: Path) -> dict[str, str]:
    out = {}
    for p in sorted(entry.rglob("*")):
        rel = p.relative_to(entry).as_posix()
        if rel != MANIFEST and p.is_file() and not p.is_symlink():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _intact(entry: Path) -> bool:
    try:
        recorded = json.loads((entry / MANIFEST).read_text())["files"]
    except (OSError, ValueError, KeyError):
        return False
    return _file_digests(entry) == recorded


def _prune(cache: Path, keep: Path) -> None:
    now = time.time()
    for d in cache.iterdir():
        if d == keep or not d.is_dir():
            continue
        try:
            used = (d / MANIFEST).stat().st_mtime
        except OSError:
            used = d.stat().st_mtime
        if now - used > STALE_S:
            with _locked(cache / f"{d.name}.lock"):
                shutil.rmtree(d, ignore_errors=True)


def session_dir(tmp_path_factory: Any) -> Path:
    """The pytest temporary directory every process of this session shares."""
    base = tmp_path_factory.getbasetemp()
    return base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base


def ensure(name: str, builder: str, patterns: tuple[str, ...], session: Path, *, persist: bool, root: Path = ROOT) -> Path:
    """The directory of artefact `name`, built by `builder` ("module:function"
    under `root`, called with the directory) unless a process of this
    session (`session_dir`) or, when `persist`, of an earlier one has built
    it."""
    k = key(name, patterns, root)
    shared = session / "artefacts"
    cache = cache_dir() if persist else None
    home = cache if cache is not None else shared
    entry = home / f"{name}-{k}"
    checked = shared / f"{name}-{k}.checked"  # a process of this session has checked or built the entry
    if checked.exists():
        return entry
    with _locked(home / f"{name}-{k}.lock") as fd:
        if checked.exists():
            return entry
        if cache is not None and entry.exists() and not _intact(entry):
            shutil.rmtree(entry)
        if not (entry / MANIFEST).exists():
            if entry.exists():
                shutil.rmtree(entry)
            _build(builder, entry, patterns, root, check=persist, lock_fd=fd)
            if cache is not None:
                _prune(cache, entry)
        elif cache is not None:
            os.utime(entry / MANIFEST)
        checked.parent.mkdir(parents=True, exist_ok=True)
        checked.touch()
    return entry


def artefact(name: str, builder: str, patterns: tuple[str, ...], tmp_path_factory: Any, *, persist: bool,
             root: Path = ROOT) -> tuple[Path, Any]:
    """`ensure`, and the value the build returned."""
    entry = ensure(name, builder, patterns, session_dir(tmp_path_factory), persist=persist, root=root)
    return entry, pickle.loads((entry / VALUE).read_bytes())


def prefetch(name: str, builder: str, patterns: tuple[str, ...], tmp_path_factory: Any, *, persist: bool) -> None:
    """Start `ensure` in a background thread, so that a build overlaps the
    tests that do not need it. A failure is left for the fixture's own
    `ensure` to raise. The session directory is found here, not in the
    thread: pytest creates it on first use, which is not thread safe."""
    session = session_dir(tmp_path_factory)

    def run() -> None:
        try:
            ensure(name, builder, patterns, session, persist=persist)
        except Exception:
            pass

    threading.Thread(target=run, name=f"prefetch-{name}", daemon=True).start()


_children: set[subprocess.Popen[str]] = set()


@atexit.register
def _stop_children() -> None:
    """A session that ends while a build runs (a prefetch nobody waited for)
    stops it; the half-built entry, having no manifest, is built again."""
    for proc in list(_children):
        proc.kill()


def _build(builder: str, entry: Path, patterns: tuple[str, ...], root: Path, *, check: bool, lock_fd: int) -> None:
    """Run the builder in a fresh interpreter. With `check`, the build fails
    if it imported or opened a file under the repository that the key does
    not cover (a persisted artefact's key must cover everything it read)."""
    entry.mkdir(parents=True)
    # Niced: a build started in the background by `prefetch` yields the processor to the tests that run meanwhile,
    # some of which time real deadlines.
    nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    proc = subprocess.Popen([*nice, sys.executable, "-m", "tests.artefacts", builder, str(entry), json.dumps(list(patterns) if check else None)],
                            cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, pass_fds=(lock_fd,))
    _children.add(proc)
    try:
        out, _ = proc.communicate()
    finally:
        _children.discard(proc)
    if proc.returncode != 0:
        shutil.rmtree(entry, ignore_errors=True)
        raise RuntimeError(f"building {entry.name} failed:\n{out}")
    (entry / MANIFEST).write_text(json.dumps({"files": _file_digests(entry)}, sort_keys=True))


def _main(builder: str, entry: Path, patterns: tuple[str, ...] | None) -> None:
    read: set[str] = set()

    def audit(event: str, args: tuple[Any, ...]) -> None:
        if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
            read.add(os.fsdecode(args[0]))

    sys.addaudithook(audit)
    module, func = builder.split(":")
    __import__(module)
    fn: Callable[[Path], Any] = getattr(sys.modules[module], func)
    value = fn(entry)
    (entry / VALUE).write_bytes(dumps(value))
    if patterns is None:
        return
    seen = read | {m.__file__ for m in list(sys.modules.values()) if getattr(m, "__file__", None)}
    allowed = {ROOT / p for p in source_files(patterns)}
    outside = sorted({str(q.relative_to(ROOT)) for q in (Path(os.path.abspath(s)) for s in seen)
                      if q.is_relative_to(ROOT) and not q.is_relative_to(entry) and q.is_file() and "__pycache__" not in q.parts
                      and q not in allowed})
    if outside:
        sys.exit(f"the build read files its cache key does not cover; add them to its patterns: {outside}")


if __name__ == "__main__":
    from tests.artefacts import _main as main  # so that pickled names refer to tests.artefacts, not __main__

    patterns = json.loads(sys.argv[3])
    main(sys.argv[1], Path(sys.argv[2]), None if patterns is None else tuple(patterns))

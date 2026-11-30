"""Episode-level operations on T3 Code for the runner. See README.md."""

import hashlib as _hashlib
from pathlib import Path as _Path

DRIVER_FORMAT = 3


def driver_version() -> str:
    """`cohbench-driver <format>+<hash>`: the hash is of everything the
    harness runs against, so two runs on the same code agree and a change to
    any of it is another version: this package's and cohbench/env's source
    files, `cohbench/delivery.py`, the gateway's code and configuration
    (`gateway/*.py`, `gateway/config.json`) and the `docker/` tree, every
    file (round 5, 2.7). Each file enters by its path from the repository
    root and its bytes."""
    h = _hashlib.sha256()
    pkg = _Path(__file__).resolve().parent
    repo = pkg.parent.parent
    files = [*pkg.glob("*.py"), *(pkg.parent / "env").glob("*.py"), pkg.parent / "delivery.py", *(repo / "gateway").glob("*.py"),
             repo / "gateway" / "config.json", *(p for p in (repo / "docker").rglob("*") if p.is_file() and "__pycache__" not in p.parts)]
    for p in sorted({f for f in files if f.is_file()}, key=lambda f: f.relative_to(repo).as_posix()):
        h.update(p.relative_to(repo).as_posix().encode() + b"\0" + p.read_bytes())
    return f"cohbench-driver {DRIVER_FORMAT}+{h.hexdigest()[:12]}"

from .episode import FINISH_S, Clock, Delivery, DriverFailure, Episode, EpisodeError, ProbeResult, Sent, TaskInfo, TurnNotRunning, TurnResult, install_sigterm
from .export import ExportFailed
from .harness import HARNESSES, Harness, harness
from .turns import Question, SecretRequest

__all__ = ["FINISH_S", "HARNESSES", "Clock", "Delivery", "DriverFailure", "Episode", "EpisodeError", "ExportFailed", "Harness", "ProbeResult", "Question", "SecretRequest", "Sent", "TaskInfo", "TurnNotRunning", "TurnResult", "driver_version", "harness", "install_sigterm"]

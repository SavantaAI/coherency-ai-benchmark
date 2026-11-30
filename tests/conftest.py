"""Configuration for the whole test session."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

# The removal runs at the lowest priority the platform offers, so that it does not slow the next session's tests:
# macOS's background policy (CPU and disk throttled), elsewhere `nice`.
LOW_PRIORITY = ["taskpolicy", "-b"] if shutil.which("taskpolicy") else ["nice", "-n", "19"] if shutil.which("nice") else []


@pytest.hookimpl(wrapper=True)
def pytest_sessionfinish(session: pytest.Session):
    """Pytest ends a session by deleting the oldest of the temporary
    directories it keeps (`tmp_path_retention_count`); one of this suite's
    holds some 300,000 files, which takes half a minute. The directories it
    deletes are the ones it picks, as before, but each is renamed out of
    pytest's directory and removed by a detached `rm`, so the session does
    not wait for it."""
    try:
        import _pytest.pathlib as pathlib

        original = pathlib.rm_rf
    except (ImportError, AttributeError):
        return (yield)

    def rm_in_background(path: Path) -> None:
        path = Path(path)
        trash = path.parent.parent / f"{path.parent.name}-trash"
        try:
            trash.mkdir(exist_ok=True)
            path.rename(trash / path.name)
            subprocess.Popen([*LOW_PRIORITY, "rm", "-rf", *map(str, trash.iterdir())], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            original(path)

    pathlib.rm_rf = rm_in_background
    try:
        return (yield)
    finally:
        pathlib.rm_rf = original

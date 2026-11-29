"""Watcher tests. Pure logic runs anywhere; tests marked `linux_inotify` need
real inotify and run inside a Linux container via tests/watcher/run_linux.sh.
On Linux those tests are never skipped: if inotify does not work they fail."""

from __future__ import annotations

import sys

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "linux_inotify: needs Linux inotify; run with tests/watcher/run_linux.sh")


def pytest_collection_modifyitems(config, items):
    if sys.platform.startswith("linux"):
        return
    skip = pytest.mark.skip(reason="needs Linux inotify: run tests/watcher/run_linux.sh")
    for item in items:
        if "linux_inotify" in item.keywords:
            item.add_marker(skip)


# Watchers that the tests' simulated watchers (`Sim` in test_round5_host.py) start; each holds pipes, a
# directory and its event log open. They are shut down after the test that made them, so that a process
# running many such tests does not reach descriptor numbers that `select()` refuses (1024 and above).
SIMULATED: list = []


@pytest.fixture(autouse=True)
def shut_down_simulated_watchers():
    yield
    while SIMULATED:
        w = SIMULATED.pop()
        try:
            w.shutdown()
        except Exception:
            pass  # cleanup only: the test's outcome is already decided


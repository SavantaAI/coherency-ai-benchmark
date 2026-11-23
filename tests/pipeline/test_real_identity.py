"""The live pipeline's opaque episode id (ruling B-V1)."""

from __future__ import annotations

import inspect

from . import real


def test_the_episode_id_says_nothing_of_the_harness_or_the_model():
    script, policy = {"version": 1, "handlers": []}, {"version": 1}
    a = real.episode_id("sha-of-task", script, policy)
    assert a == real.episode_id("sha-of-task", script, policy) and a.startswith("e") and len(a) == 17
    assert a != real.episode_id("sha-of-another-task", script, policy)
    # Nothing that names the harness or the model goes into it.
    assert set(inspect.signature(real.episode_id).parameters) == {"task_digest", "script", "policy"}
    src = inspect.getsource(real.run_live)
    assert "episode_id=opaque" in src and "opaque = episode_id(task.digest, read(script), read(policy))" in src

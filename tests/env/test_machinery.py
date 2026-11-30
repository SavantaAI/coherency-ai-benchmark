"""The episode machinery's cheaper paths keep each check's meaning (no Docker here; the Docker
tests are in tests/driver/test_integration.py)."""

from __future__ import annotations

from pathlib import Path


def test_cover_reads_each_added_root_and_each_changed_leaf_and_never_a_changed_directory():
    from cohbench.env.fsscan import cover

    entries = [("C", "/home"), ("C", "/home/node"), ("A", "/home/node/.codex"), ("A", "/home/node/.codex/sessions"),
               ("A", "/home/node/.codex/sessions/a.jsonl"), ("C", "/home/node/.t3"), ("C", "/home/node/.t3/userdata"),
               ("C", "/home/node/.t3/userdata/state.sqlite"), ("A", "/home/node/.t3/userdata/new.db"), ("C", "/etc/motd"), ("D", "/tmp/gone")]
    assert cover(entries) == ["/etc/motd", "/home/node/.codex", "/home/node/.t3/userdata/new.db", "/home/node/.t3/userdata/state.sqlite"]


def test_the_image_scan_is_kept_only_while_the_credential_file_holds_the_scanned_bytes(tmp_path, monkeypatch):
    from cohbench.env import fsscan
    from cohbench.env.docker import KeySource

    monkeypatch.setenv(fsscan.CACHE_ENV, str(tmp_path / "cache.json"))
    monkeypatch.setattr(fsscan, "_clean", set())
    keyfile = tmp_path / "auth"
    keyfile.write_text("secret-value-0123456789")
    key = KeySource(keyfile, "secret-value-0123456789")
    calls = []
    monkeypatch.setattr(fsscan, "image_id", lambda ref: "sha256:img")
    monkeypatch.setattr(fsscan, "scan_image_save", lambda ref, k: calls.append(ref) or {"exit": 0, "bytes": 10, "hits": {"key": 0}, "undecodable": [], "error": None})
    assert fsscan.image_clean("img", key)["cached"] is False
    monkeypatch.setattr(fsscan, "_clean", set())  # a new process: the kept file answers
    assert fsscan.image_clean("img", key)["cached"] is True and calls == ["img"]
    assert "secret-value" not in (tmp_path / "cache.json").read_text()  # only path, size, inode, time
    keyfile.write_text("secret-value-rotated-99")  # the file changed: nothing kept applies to the key in memory
    monkeypatch.setattr(fsscan, "_clean", set())
    assert fsscan.fingerprint(key) is None and fsscan.image_clean("img", key)["cached"] is False and calls == ["img", "img"]
    assert fsscan.fingerprint(KeySource(Path("/nonexistent/k"), "x" * 20)) is None


def test_the_upstream_network_is_drawn_outside_docker_s_default_pools_through_the_caller_s_runner():
    from types import SimpleNamespace

    from cohbench.env import checks

    seen = []
    replies = iter([SimpleNamespace(returncode=1, stderr="Pool overlaps with other one on this address space"), SimpleNamespace(returncode=0, stderr="")])
    subnet = checks.create_upstream_network("nabc", internal=True, runner=lambda args, **kw: seen.append(args) or next(replies))
    assert subnet.startswith("10.213.") and subnet.endswith(".0/24") and len(seen) == 2 and "--internal" in seen[-1]
    import inspect

    from cohbench.env import site

    assert "runner=run)" in inspect.getsource(site.start_site)  # the site's runner, which a test stands in for

"""A container's filesystem scanned for a key, as `docker export` shows it,
read in two parts instead of one 1.3 GB stream.

`docker export` streams the container's merged filesystem: the image's
layers and the container's own changes, mounts left out. Every episode's
harness image is the same immutable, content-addressed set of layers, so
it is scanned once per image and credential (`image_clean`, every layer, as
`scan_image_save` reads a probe snapshot) and the result kept. What the
container changed is what `docker diff` lists; those paths are read with
`docker cp` and scanned (`changed_paths`, `cover`, `scan_paths`). A file of
the image that the container did not change is a file of the scanned image;
one it added or changed is read; one it deleted is not in an export either.
The union is what the export held, so a hit in one is a hit in the other.

The kept result names the image id and the credential file by its path,
size, inode and modification time, nothing derived from its content, and is
used only while that file still holds exactly the bytes the scan looked
for. A key with no file (a test's) is never kept between processes.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .docker import KeySource, needle_hits, run, scan_command, scan_image_save, scan_ok

CACHE_ENV = "COHBENCH_SCAN_CACHE"
_lock = threading.Lock()
_clean: set[tuple[str, str]] = set()  # (image id, credential fingerprint) proven clean in this process


def cache_path() -> Path:
    base = os.environ.get(CACHE_ENV)
    if base:
        return Path(base)
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "cohbench" / "image-scans.json"


def fingerprint(key: KeySource) -> str | None:
    """The credential file by path, size, inode and modification time, when
    the file still holds exactly the bytes `key` was read from; else None
    (nothing is kept for it). Never a value derived from the secret."""
    try:
        p = Path(key.path)
        st = p.stat()
        text = p.read_text()
        if text != key.secret and text.strip() != key.secret:
            return None
    except (OSError, UnicodeDecodeError):
        return None
    return json.dumps({"path": str(p.resolve()), "size": st.st_size, "ino": st.st_ino, "mtime_ns": st.st_mtime_ns, "needles": len(key.needles)}, sort_keys=True)


def _ephemeral(key: KeySource) -> str:
    # A key with no file: known only in this process, by identity.
    return f"process:{id(key)}"


def _load() -> dict[str, Any]:
    try:
        data = json.loads(cache_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _store(image: str, fp: str) -> None:
    path = cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = _load()
        data[f"{image} {fp}"] = True
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
            json.dump(data, f)
        os.replace(f.name, path)
    except OSError:
        pass  # a cache that cannot be written only costs a scan next time


def image_id(ref: str) -> str:
    return run(["image", "inspect", "--format", "{{.Id}}", ref], timeout=60).stdout.strip()


def mark_clean(image: str, key: KeySource) -> None:
    """Record, for this process, an image proven clean by other means (a
    probe snapshot: its base image's layers and the changed paths it froze)."""
    fp = fingerprint(key) or _ephemeral(key)
    with _lock:
        _clean.add((image, fp))


def image_clean(ref: str, key: KeySource) -> dict[str, Any]:
    """Every layer of the image scanned for the key, once per image id and
    credential: `{"image", "ok", "cached", "bytes"}`."""
    image = image_id(ref)
    fp = fingerprint(key)
    mine = (image, fp or _ephemeral(key))
    with _lock:
        known = mine in _clean
    if not known and fp is not None and _load().get(f"{image} {fp}") is True:
        known = True
    if known:
        with _lock:
            _clean.add(mine)
        return {"image": image, "ok": True, "cached": True, "bytes": 0}
    res = scan_image_save(ref, key)
    ok = scan_ok(res) and not res["undecodable"] and res["error"] is None
    if ok:
        with _lock:
            _clean.add(mine)
        if fp is not None:
            _store(image, fp)
    return {"image": image, "ok": ok, "cached": False, "bytes": res["bytes"], "found": needle_hits(res["hits"]) > 0, "undecodable": res["undecodable"],
            "error": res["error"]}


def changed_paths(container: str) -> list[tuple[str, str]]:
    """`docker diff`: (kind, path), kind A added, C changed, D deleted."""
    out = run(["diff", container], timeout=120).stdout.splitlines()
    return [(line[0], line[2:]) for line in out if len(line) > 2 and line[0] in "ACD" and line[1] == " "]


def cover(entries: list[tuple[str, str]]) -> list[str]:
    """The fewest paths whose copies hold every added or changed entry: each
    added path no added ancestor holds, and each changed path that is a leaf
    of the list (a changed directory's changed children are listed on their
    own, and copying the directory would read the image's files again)."""
    kinds = dict((p, k) for k, p in entries)
    added = {p for p, k in kinds.items() if k == "A"}
    listed = sorted(kinds)
    out = []
    for p, k in kinds.items():
        parents = [p[:i] for i in range(len(p)) if p[i] == "/" and i > 0]
        if k == "A" and not any(a in added for a in parents):
            out.append(p)
        elif k == "C" and not any(q.startswith(p.rstrip("/") + "/") for q in listed):
            out.append(p)
    return sorted(out)


def scan_paths(container: str, paths: list[str], key: KeySource, *, workers: int = 4) -> dict[str, Any]:
    """Each path read with `docker cp container:path -` and scanned."""
    needles = key.needle_map()

    def one(p: str) -> dict[str, Any]:
        return scan_command(["cp", f"{container}:{p}", "-"], needles, timeout=600)

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(paths) or 1))) as pool:
        results = list(pool.map(one, paths))
    failed = [p for p, r in zip(paths, results) if not scan_ok(r)]
    return {"ok": not failed, "paths": len(paths), "bytes": sum(r["bytes"] for r in results),
            "found": any(needle_hits(r["hits"]) for r in results), "failed": failed[:10]}


def scan_container(container: str, key: KeySource, *, freeze: bool = True) -> dict[str, Any]:
    """What `docker export` of the container would hold, scanned for the key:
    its image's layers (once per image and credential) and the paths it
    changed. A running container is paused while its changes are listed and
    read, so the two agree, and resumed after."""
    image = run(["inspect", "--format", "{{.Image}}", container], timeout=60).stdout.strip()
    running = run(["inspect", "--format", "{{.State.Running}} {{.State.Paused}}", container], timeout=60).stdout.split()
    paused_here = freeze and running[:1] == ["true"] and running[1:2] == ["false"]
    if paused_here:
        run(["pause", container], timeout=60)
    try:
        img = image_clean(image, key)
        entries = changed_paths(container)
        changes = scan_paths(container, cover(entries), key)
    finally:
        if paused_here:
            run(["unpause", container], check=False, timeout=60)
    return {"ok": img["ok"] and changes["ok"], "bytes": img["bytes"] + changes["bytes"], "image": img["image"], "image_cached": img["cached"],
            "changed_entries": len(entries), "paths_read": changes["paths"], "found": bool(img.get("found") or changes["found"]),
            "failed": changes["failed"]}

"""Process confirmed daily agent files or existing official rebate task IDs."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import ads
import material_feed
import rebate_source

_TASK_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})--([A-Za-z0-9_-]{1,160})\.json$")
_KEYS = frozenset({"agent_id", "reference", "confirmed", "source"})
_NOFOLLOW = os.O_NOFOLLOW


def _mark(marker: Path) -> None:
    if os.path.lexists(marker) and marker.is_symlink():
        raise ValueError("symlink")
    fd, tmp = tempfile.mkstemp(dir=marker.parent, prefix=".mark.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(b"1\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, marker)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def _run_one(path: Path, download: bool) -> None:
    m = _TASK_RE.fullmatch(path.name)
    if not m:
        raise ValueError("invalid name")
    day_str, task_id = m.groups()
    ads.asday(day_str)
    meta = json.loads(material_feed.read_regular(path, 65536).decode("utf-8"))
    if not isinstance(meta, dict) or meta.keys() != _KEYS or meta["confirmed"] is not True:
        raise ValueError("invalid task")
    agent_id, ref, src = meta["agent_id"], meta["reference"], meta["source"]
    if not all(isinstance(v, str) and v for v in (agent_id, ref)) or src not in ("file", "official"):
        raise ValueError("invalid task")
    if src == "official" and not download:
        raise ValueError("download disabled")
    material_feed._validate_reference(ref)
    material_feed._target_path()
    agent, _ = rebate_source._config()
    if agent_id != agent:
        raise ValueError("agent mismatch")
    if src == "file":
        files = [q for q in (path.with_suffix(".csv"), path.with_suffix(".zip")) if os.path.lexists(q)]
        if len(files) != 1:
            raise ValueError("invalid source")
        raw = material_feed.read_regular(files[0], rebate_source.LIMIT)
        material_feed.publish(raw, task_id, ref, day=day_str)
    else:
        material_feed.acquire(task_id, ref, day=day_str)


def run_batch(folder: Path, *, download: bool = False) -> tuple[int, int]:
    folder = Path(folder)
    lock_path = folder / ".material_queue.lock"
    if folder.is_symlink() or not folder.is_dir() or (os.path.lexists(lock_path) and lock_path.is_symlink()):
        raise ValueError("invalid folder")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | _NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = sorted(p for p in folder.glob("*.json")
                         if p.with_suffix(".done").is_symlink() or not p.with_suffix(".done").exists())
        # Process new arrivals before retries so a run of malformed tickets cannot
        # indefinitely block later days. A retry marker contains no business data.
        pending.sort(key=lambda p: p.with_suffix(".retry").exists())
        ok = fail = 0
        for p in pending[:10]:
            try:
                if p.with_suffix(".done").is_symlink():
                    raise ValueError("invalid completion marker")
                _run_one(p, download)
                _mark(p.with_suffix(".done"))
                p.with_suffix(".retry").unlink(missing_ok=True)
                ok += 1
            except Exception:
                fail += 1
                if not os.path.lexists(p.with_suffix(".retry")):
                    _mark(p.with_suffix(".retry"))
        return ok, fail
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", type=Path, required=True)
    ap.add_argument("--download", action="store_true")
    args = ap.parse_args(argv)
    try:
        ok, fail = run_batch(args.folder, download=args.download)
    except Exception:
        ok, fail = 0, 1
    print(f"ok={ok} fail={fail}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())

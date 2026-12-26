"""Atomic durable JSON/JSONL storage and SHA-256 artifact ledger."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Iterable


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_json(path: Path, obj: Any) -> None:
    """Write JSON atomically via temp file + rename (with advisory lock)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    with tmp.open("w", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    tmp.replace(path)


def append_jsonl(path: Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        f.write(line)
        f.flush()
        os.fsync(f.fileno())
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


class ArtifactLedger:
    """Append-only registry of produced files with SHA-256 integrity checks."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "runtime" / "artifacts.jsonl"

    def register(self, rel_path: str | Path, *, kind: str = "artifact",
                 step: str = "", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        p = self.root / rel_path
        if not p.exists():
            raise FileNotFoundError(str(p))
        rec = {
            "path": str(Path(rel_path)).replace("\\", "/"),
            "kind": kind,
            "step": step,
            "sha256": sha256_file(p),
            "size_bytes": p.stat().st_size,
            "registered_at": time.time(),
            "metadata": metadata or {},
        }
        append_jsonl(self.path, rec)
        return rec

    def register_many(self, paths: Iterable[str | Path], **kwargs) -> list[dict[str, Any]]:
        return [self.register(p, **kwargs) for p in paths]

    def entries(self) -> list[dict[str, Any]]:
        """Return the latest record per path (append-only history is preserved on disk)."""
        latest: dict[str, dict[str, Any]] = {}
        for rec in read_jsonl(self.path):
            latest[rec["path"]] = rec
        return list(latest.values())

    def verify(self) -> dict[str, Any]:
        entries = self.entries()
        missing, tampered, ok = [], [], 0
        for e in entries:
            p = self.root / e["path"]
            if not p.exists():
                missing.append(e["path"])
                continue
            if sha256_file(p) != e["sha256"]:
                tampered.append(e["path"])
                continue
            ok += 1
        return {
            "total": len(entries),
            "verified": ok,
            "missing": missing,
            "tampered": tampered,
            "passed": not missing and not tampered,
        }

"""Per-run journal of agent writes since the latest successful project check."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

from modai.security import secure_atomic_text, sensitive_path


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def replace_bytes(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            os.fchmod(handle.fileno(), mode & 0o777)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


class Checkpoints:
    def __init__(self, workspace: Path, run_dir: Path, profile: str):
        self.root = workspace.resolve()
        self.profile = profile
        self.folder = run_dir / "checkpoints"
        self.folder.mkdir(mode=0o700, exist_ok=True)
        self.manifest = self.folder / "pending.json"
        self.data = (json.loads(self.manifest.read_text(encoding="utf-8")) if self.manifest.exists()
                     else {"verified": [], "pending": {}})

    def _save(self):
        secure_atomic_text(self.manifest, json.dumps(self.data, ensure_ascii=False))

    def _path(self, name):
        path = self.root / name
        if (Path(name).is_absolute() or ".." in Path(name).parts or path.resolve() != path
                or sensitive_path(path, self.root, self.profile) or ".git" in Path(name).parts):
            raise PermissionError(f"Invalid checkpoint target: {name}")
        return path

    def before_write(self, target: Path, data: bytes):
        name = str(target.relative_to(self.root))
        path = self._path(name)
        pending = self.data["pending"]
        if path.exists() and path.stat().st_size > 8_000_000:
            raise ValueError(f"Checkpoint file exceeds 8 MB: {name}")
        before = path.read_bytes() if path.exists() else None
        current = digest(before) if before is not None else None
        if name in pending:
            if pending[name]["after"] != current:
                raise ValueError(f"External change detected: {name}")
        else:
            if before is not None:
                replace_bytes(self.folder / current, before, 0o600)
            pending[name] = {"before": current, "mode": stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600}
        pending[name]["after"] = digest(data)
        self._save()

    def verified(self, paths):
        self.data = {"verified": sorted(paths), "pending": {}}
        self._save()

    def restore(self):
        # Check every file before replacing any of them. No Git reset or directory removal.
        operations = []
        for name, record in self.data["pending"].items():
            path = self._path(name)
            if not path.is_file() or digest(path.read_bytes()) != record["after"]:
                raise ValueError(f"Rollback stopped: external edit or missing file {name}")
            prior = record["before"]
            if prior is not None:
                if len(prior) != 64 or not all(c in "0123456789abcdef" for c in prior):
                    raise ValueError("Invalid checkpoint digest")
                backup = self.folder / prior
                if backup.is_symlink() or digest(backup.read_bytes()) != prior:
                    raise ValueError(f"Invalid checkpoint for {name}")
            operations.append((name, path, record))
        restored = []
        for name, path, record in operations:
            if digest(path.read_bytes()) != record["after"]:
                raise ValueError(f"Rollback stopped: external change in {name}")
            if record["before"] is None:
                path.unlink()
            else:
                replace_bytes(path, (self.folder / record["before"]).read_bytes(), record["mode"])
            del self.data["pending"][name]
            self._save()
            restored.append(name)
        return restored

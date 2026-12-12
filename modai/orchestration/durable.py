"""Run-local Git copies and conservative continuation at model-turn boundaries."""
from __future__ import annotations

import hashlib
import os
import subprocess
import time
from pathlib import Path

from modai.core.checkpoints import replace_bytes
from modai.security import sensitive_path


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run(["git", *args], cwd=root, env=env, timeout=90,
                            stdin=subprocess.DEVNULL, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[:500] or "Git command failed")
    return result.stdout


def isolated_copy(source: Path, run_dir: Path, state):
    target = run_dir / "checkout"
    if state.get("base_commit"):
        if target.is_symlink() or not (target / ".git").is_dir():
            raise ValueError("Isolated copy missing. The original checkout was left untouched.")
        if git(target, "rev-parse", "HEAD").decode().strip() != state["base_commit"]:
            raise ValueError("Isolated HEAD changed. Inspect the saved checkout.")
        return target
    if not (source / ".git").exists() or git(source, "status", "--porcelain").strip():
        raise ValueError("--isolate requires a clean Git repository root. Commit or set aside pending edits first.")
    head = git(source, "rev-parse", "HEAD").decode().strip()
    git(source, "clone", "--quiet", "--no-local", "--depth=1", "--single-branch", "--",
        str(source.resolve()), str(target.resolve()))
    git(target, "remote", "remove", "origin")
    if git(target, "rev-parse", "HEAD").decode().strip() != head:
        raise ValueError("Source changed while making isolated copy")
    state["base_commit"] = head
    state["checkout"] = str(target)
    return target


def export_patch(folder, run_dir, state, profile):
    if state["status"] != "completed" or state["verification"].get("verdict") != "PASS":
        return None
    paths = state.get("changed_paths", [])
    if not paths:
        return None
    for name in paths:
        target = folder / name
        if (Path(name).is_absolute() or ".." in Path(name).parts or ".git" in Path(name).parts
                or target.resolve() != folder.resolve() / name or not target.is_file()
                or sensitive_path(target, folder, profile)):
            raise ValueError(f"Cannot export {name}")
    git(folder, "--literal-pathspecs", "add", "-N", "--", *paths)
    patch = git(folder, "--literal-pathspecs", "diff", "--binary", "--no-ext-diff", "--no-textconv",
                state["base_commit"], "--", *paths)
    if not patch:
        return None
    path = run_dir / "changes.patch"
    replace_bytes(path, patch, 0o600)
    state["patch"] = str(path)
    return path


def progress_key(workspace, paths):
    result = hashlib.sha256()
    for name in sorted(paths):
        path = workspace / name
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(workspace.resolve()):
            result.update(name.encode())
            with path.open("rb") as file:
                for block in iter(lambda: file.read(65536), b""):
                    result.update(block)
    return result.hexdigest()


def continuation(state, folder, deadline):
    """Only retry temporary pressure or an exhausted turn window with new file content."""
    if not deadline or time.monotonic() >= deadline or state.get("cycles_left", 0) <= 0:
        return None
    if state.get("status") == "paused" and str(state.get("final", "")).startswith(
            ("active swap pressure:", "measured free memory ")):
        return "pressure"
    if (state.get("status") != "needs_attention" or not state.get("changed_paths")
            or state.get("metrics", {}).get("handoff_reason") != "turn_limit"
            or state.get("orchestra", {}).get("code") == "completed"):
        return None
    key = progress_key(folder, state["changed_paths"])
    if key in state.setdefault("progress_keys", []):
        return None
    state["progress_keys"].append(key)
    return "progress"

from __future__ import annotations

import difflib
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from .policy import ToolPolicy
from modai.core.continuity import change_example, fingerprint
from modai.core.checkpoints import Checkpoints, replace_bytes
from modai.security import redact, sensitive_path


# v4.1.3: canonical model-facing write-chunk size. Model-generated write/append
# content larger than this is rejected at the ToolRegistry boundary
# (CONTENT_TOO_LARGE) so large files are built as staged bounded mutations.
# Internal Python code and fixtures may still handle bigger files directly.
MODEL_WRITE_MAX_CHARS = 4000
# v4.1.4: preferred size for the bootstrap-rescue first artifact. Guidance
# only — runtime enforcement stays at MODEL_WRITE_MAX_CHARS, so a valid ~3K
# rescue write is accepted.
BOOTSTRAP_WRITE_TARGET_CHARS = 2500
# v4.1.4: deterministic evidence budget for the rescue micro-context.
RESCUE_EVIDENCE_MAX_CHARS = 2500


def unnumber_edit(text, old, new):
    """Recognize an exact, complete read() rendering on both sides of an edit."""
    before, after = old.split("\n"), new.split("\n")
    number = before[0].partition(" | ")[0].strip()
    if not number.isascii() or not number.isdigit() or len(number) > 7 or len(before) != len(after):
        return old, new
    start = int(number)
    if start < 1:
        return old, new
    source = text.split("\n")[start-1:start-1+len(before)]
    if len(source) != len(before):
        return old, new
    stripped = []
    for n, line, old_line, new_line in zip(range(start, start+len(before)), source, before, after):
        prefix = f"{n:>5} | "
        if old_line != prefix + line or not new_line.startswith(prefix):
            return old, new
        stripped.append(new_line[len(prefix):])
    return "\n".join(source), "\n".join(stripped)


class CodingTools:
    def __init__(self, workspace: Path, policy: ToolPolicy, log_dir: Path,
                 max_output_chars: int = 12000, privacy_profile: str = "guarded") -> None:
        self.workspace = workspace.resolve()
        self.policy = policy
        self.log_dir = log_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.max_output_chars = max_output_chars
        self.privacy_profile = privacy_profile
        self.mutated_paths: set[str] = set()
        self.checkpoints: Checkpoints | None = None
        self.protected = None
        self.experience = None
        self.repair_examples = None

    def _path(self, value: str = ".", *, must_exist: bool = False) -> Path:
        candidate = (self.workspace / value).resolve()
        try:
            candidate.relative_to(self.workspace)
        except ValueError as exc:
            raise PermissionError("path escapes the working directory") from exc
        if sensitive_path(candidate, self.workspace, self.privacy_profile):
            raise PermissionError("model-facing access to a sensitive path is denied")
        if must_exist and not candidate.exists():
            raise FileNotFoundError(value)
        return candidate

    def _relative(self, path: Path) -> str:
        return str(path.relative_to(self.workspace)) or "."

    def read(self, path: str, start_line: int = 1, end_line: int = 400) -> dict[str, Any]:
        target = self._path(path, must_exist=True)
        if not target.is_file():
            raise IsADirectoryError(path)
        if target.stat().st_size > 4_000_000:
            raise ValueError("targeted text reads are limited to 4 MB")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(start_line))
        end = min(len(lines), max(start, int(end_line)))
        rendered: list[str] = []
        rendered_chars = 0
        returned_end = start - 1
        output_limit = min(self.max_output_chars, 8_000)
        for number in range(start, end + 1):
            line = f"{number:>5} | {lines[number - 1]}"
            if rendered and rendered_chars + len(line) + 1 > output_limit:
                break
            rendered.append(line[:output_limit])
            rendered_chars += len(rendered[-1]) + 1
            returned_end = number
        numbered = "\n".join(rendered)
        return {"path": self._relative(target), "start_line": start, "end_line": returned_end,
                "total_lines": len(lines), "content": numbered,
                "truncated": returned_end < len(lines) or returned_end < end}

    def ls(self, path: str = ".", depth: int = 2, limit: int = 300) -> dict[str, Any]:
        target = self._path(path, must_exist=True)
        base_parts = len(target.parts)
        entries: list[str] = []
        for item in sorted(target.rglob("*")):
            if len(item.parts) - base_parts > max(1, min(int(depth), 6)):
                continue
            # v4.1: harness-internal paths stay out of model-facing discovery.
            if sensitive_path(item, self.workspace, self.privacy_profile):
                continue
            if any(part in {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache",
                            ".modai", ".benchmark_run", ".run",
                            "dist", "build", "coverage"} for part in item.parts):
                continue
            entries.append(self._relative(item) + ("/" if item.is_dir() else ""))
            if len(entries) >= limit:
                break
        return {"path": self._relative(target), "entries": entries, "truncated": len(entries) >= limit}

    def find(self, pattern: str = "*", path: str = ".", limit: int = 200) -> dict[str, Any]:
        target = self._path(path, must_exist=True)
        # v4.1: harness-internal paths stay out of model-facing discovery.
        ignored = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache",
                   ".modai", ".benchmark_run", ".run", "dist", "build", "coverage"}
        matches = [self._relative(item) for item in sorted(target.rglob(pattern))
                   if not ignored.intersection(item.parts)
                   and not sensitive_path(item, self.workspace, self.privacy_profile)][:limit]
        return {"pattern": pattern, "matches": matches, "truncated": len(matches) >= limit}

    def grep(self, pattern: str, path: str = ".", glob: str | None = None,
             limit: int = 200) -> dict[str, Any]:
        target = self._path(path, must_exist=True)
        argv = ["rg", "--line-number", "--no-heading", "--color", "never", "--max-count", str(limit)]
        if glob:
            argv.extend(["--glob", glob])
        if self.privacy_profile != "legacy":
            for exclusion in ("!.env", "!.env.*", "!*.env", "!*.pem", "!*.key", "!*.p12", "!*.pfx", "!*.p8", "!*.kdbx",
                              "!.npmrc", "!.pypirc", "!.netrc", "!id_rsa", "!id_ed25519",
                              "!credentials.json", "!service-account.json", "!.ssh/**",
                              "!.aws/**", "!.gnupg/**", "!.codex/**", "!.modai/**", "!.run/**"):
                argv.extend(["--glob", exclusion])
        argv.extend([pattern, str(target)])
        process = subprocess.run(argv, cwd=self.workspace, text=True, capture_output=True, timeout=30)
        output = process.stdout
        if process.returncode not in {0, 1}:
            raise RuntimeError(process.stderr.strip() or "rg failed")
        return {"pattern": pattern, "matches": redact(output[:self.max_output_chars]),
                "truncated": len(output) > self.max_output_chars}

    def _atomic_write(self, target: Path, data: bytes) -> None:
        if self.protected is not None and self._relative(target) in self.protected:
            raise PermissionError("Protected test or configuration. Repair the implementation.")
        if self.checkpoints:
            self.checkpoints.before_write(target, data)
        example = ""
        if self.repair_examples is not None and target.is_file() and target.stat().st_size <= 64000:
            example = change_example(target.read_text(encoding="utf-8", errors="replace"), data.decode("utf-8", "replace"))
        replace_bytes(target, data, target.stat().st_mode if target.exists() else 0o600)
        if example:
            self.repair_examples[self._relative(target)] = example

    def write(self, path: str, content: str) -> dict[str, Any]:
        if len(content.encode("utf-8")) > 2_000_000:
            raise ValueError("one atomic write is limited to 2 MB")
        target = self._path(path)
        before = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
        if before == content:
            return {"path": path, "changed": False, "reason": "content is unchanged",
                    "hint": "The edit repeats existing code. Derive a different replacement from the failing "
                            "test or expected behavior before trying again."}
        self._atomic_write(target, content.encode("utf-8"))
        self.mutated_paths.add(self._relative(target))
        return {"path": self._relative(target), "changed": True,
                "bytes": len(content.encode("utf-8")),
                "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "summary": "atomic replacement completed"}

    def make_directory(self, path: str) -> dict[str, Any]:
        target = self._path(path)
        existed = target.exists()
        target.mkdir(parents=True, exist_ok=True)
        return {"path": self._relative(target), "changed": not existed}

    def append(self, path: str, content: str) -> dict[str, Any]:
        """Append a bounded text chunk to the end of an existing text file.

        Never creates a missing file. Existing bytes are preserved exactly;
        the concatenation is written back atomically.
        """
        target = self._path(path, must_exist=True)
        if not target.is_file():
            raise IsADirectoryError(path)
        if not content:
            return {"path": self._relative(target), "changed": False,
                    "reason": "empty append is a no-op"}
        existing = target.read_bytes()
        self._atomic_write(target, existing + content.encode("utf-8"))
        self.mutated_paths.add(self._relative(target))
        return {"path": self._relative(target), "changed": True,
                "bytes_added": len(content.encode("utf-8")),
                "bytes": len(existing) + len(content.encode("utf-8"))}

    def edit(self, path: str, edits: list[dict[str, str]]) -> dict[str, Any]:
        target = self._path(path, must_exist=True)
        raw = target.read_bytes()
        name = self._relative(target)
        key = fingerprint(name, raw, edits) if self.experience else ""
        if self.experience:
            try:
                if self.experience.rejected(key):
                    raise ValueError("Repeated failed edit with identical file and arguments. Read current lines and choose a different exact match.")
            except sqlite3.Error:
                self.experience = None
        try:
            return self._edit_text(path, target, raw, edits)
        except ValueError as exc:
            if self.experience and ("old text" in str(exc) or "edits overlap" in str(exc)):
                try:
                    self.experience.reject(key, name, str(exc))
                except sqlite3.Error:
                    self.experience = None
            raise

    def _edit_text(self, path, target, raw, edits):
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw[3:].decode("utf-8") if bom else raw.decode("utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        normalized = text.replace("\r\n", "\n")
        ranges: list[tuple[int, int, str]] = []
        for index, edit in enumerate(edits):
            old = str(edit.get("old", "")).replace("\r\n", "\n")
            new = str(edit.get("new", "")).replace("\r\n", "\n")
            if " | " in old and " | " in new and old not in normalized:
                old, new = unnumber_edit(normalized, old, new)
            if not old:
                raise ValueError(f"edit {index}: old text must not be empty")
            count = normalized.count(old)
            if count != 1:
                raise ValueError(f"edit {index}: old text must match exactly once (found {count})")
            start = normalized.index(old)
            ranges.append((start, start + len(old), new))
        ordered = sorted(ranges)
        for previous, current in zip(ordered, ordered[1:]):
            if current[0] < previous[1]:
                raise ValueError("edits overlap; no changes were applied")
        updated = normalized
        for start, end, replacement in reversed(ordered):
            updated = updated[:start] + replacement + updated[end:]
        if updated == normalized:
            return {"path": path, "changed": False, "reason": "content is unchanged",
                    "hint": "The edit repeats existing code. Derive a different replacement from the failing "
                            "test or expected behavior before trying again."}
        serialized = updated.replace("\n", newline).encode("utf-8")
        if bom:
            serialized = b"\xef\xbb\xbf" + serialized
        self._atomic_write(target, serialized)
        self.mutated_paths.add(self._relative(target))
        return {"path": self._relative(target), "changed": True, "edits": len(edits),
                "diff": self._diff(normalized, updated, path)}

    def bash(self, argv: list[str], timeout: int = 120) -> dict[str, Any]:
        if argv and argv[0] == sys.executable:
            argv = ["python3", *argv[1:]]
        self.policy.validate_command(argv)
        if self.privacy_profile != "legacy" and any(
            sensitive_path(self.workspace / arg, self.workspace, self.privacy_profile)
            for arg in argv[1:] if not arg.startswith("-") and (self.workspace / arg).exists()
        ):
            raise PermissionError("model-facing command references a sensitive path")
        if argv[0] in {"python", "python3"}:
            argv = [sys.executable, *argv[1:]]
        log_path = self.log_dir / f"command-{len(list(self.log_dir.glob('command-*.log'))) + 1:04d}.log"
        env = None
        if argv[:3] == [sys.executable, "-m", "pytest"]:
            # Python's timestamp cache can accept same-size edits within one second.
            # Isolate imports without deleting user caches or writing new bytecode.
            env = dict(os.environ, PYTHONPYCACHEPREFIX=str(log_path.with_suffix(".cache").resolve()),
                       PYTHONDONTWRITEBYTECODE="1")
        descriptor = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as log:
                process = subprocess.run(argv, cwd=self.workspace, env=env, stdout=log, stderr=subprocess.STDOUT,
                                         timeout=max(1, min(int(timeout), 900)), check=False)
        finally:
            # Also scrub timeout/failure logs; keep auxiliary output bounded.
            size = log_path.stat().st_size
            with log_path.open("rb") as log:
                clean = redact(log.read(2_000_001).decode("utf-8", errors="replace"))
            if size > 2_000_000:
                clean = clean[:2_000_000] + "\n... log truncated at 2 MB ...\n"
            log_path.write_text(clean, encoding="utf-8")
        with log_path.open("rb") as log:
            size = log_path.stat().st_size
            if size <= self.max_output_chars:
                raw = log.read()
            else:
                half = self.max_output_chars // 2
                first = log.read(half)
                log.seek(max(0, size - half))
                raw = first + b"\n... output clipped; see full_output ...\n" + log.read(half)
        output = raw.decode("utf-8", errors="replace")
        return {"argv": argv, "exit_code": process.returncode,
                "output": output, "truncated": size > self.max_output_chars,
                "full_output": str(log_path)}

    @staticmethod
    def _diff(before: str, after: str, path: str) -> str:
        value = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                             fromfile=f"a/{path}", tofile=f"b/{path}", n=3))
        return value[:4000]

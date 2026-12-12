"""Local, workspace-scoped decisions, dependency names and verified history."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from statistics import median

from modai.security import redact, secure_atomic_text, sensitive_path


TESTS = {"acceptance", "pytest", "go test", "cargo test", "browser_quality", "npm test", "pnpm test", "yarn test", "bun test"}


def _notes_path(workspace: Path) -> Path:
    key = hashlib.sha256(str(workspace.resolve()).encode()).hexdigest()
    return Path.home() / ".modai" / "projects" / f"{key}.json"


def decisions(workspace: Path, note: str | None = None) -> list[str]:
    path = _notes_path(workspace)
    notes = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    if not isinstance(notes, list) or not all(isinstance(n, str) for n in notes):
        raise ValueError("Invalid project notes")
    if note is not None:
        note = redact(" ".join(note.split()))
        if not 1 <= len(note) <= 400:
            raise ValueError("Project note must be 1–400 characters")
        notes = [n for n in notes if n != note][-19:] + [note]
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        secure_atomic_text(path, json.dumps(notes, ensure_ascii=False))
    return notes


def history(workspace: Path, runs: Path):
    key = str(workspace.resolve())
    for directory in sorted(runs.glob("*"), reverse=True)[:250]:
        path = directory / "state.json"
        try:
            if directory.is_symlink() or path.is_symlink() or path.stat().st_size > 2_000_000:
                continue
            state = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(state, dict) and state.get("workspace") == key
                    and state.get("engine") == "coding-harness"
                    and state.get("status") in ("completed", "needs_attention")
                    and isinstance(state.get("verification"), dict)):
                yield state
        except (OSError, ValueError):
            continue


def verified(state: dict) -> bool:
    return state["status"] == "completed" and state["verification"].get("verdict") == "PASS"


def _dependencies(workspace: Path) -> list[str]:
    names = set()
    for filename in ("package.json", "requirements.txt", "pyproject.toml"):
        path = workspace / filename
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 128_000:
                continue
            text = path.read_text(encoding="utf-8")
            if filename == "package.json":
                data = json.loads(text)
                for group in ("dependencies", "devDependencies"):
                    if isinstance(data, dict) and isinstance(data.get(group), dict):
                        names.update(k for k in data[group] if re.fullmatch(r"[@\w./-]{1,64}", k))
                continue
            if filename == "pyproject.toml":
                import tomllib
                lines = tomllib.loads(text).get("project", {}).get("dependencies", [])
            else:
                lines = text.splitlines()
            for line in lines:
                match = re.match(r"^([A-Za-z0-9][\w.-]{0,63})(?=[\s\[<>=!~;]|$)", line.strip())
                if match:
                    names.add(match[1])
        except (OSError, ImportError, ValueError, AttributeError, TypeError):
            continue
    return sorted(names)[:24]


def project_memory(workspace: Path, runs: Path, profile: str) -> str:
    try:
        notes = decisions(workspace)
    except (ValueError, OSError):
        notes = []
    layout = [name for name in ("src", "app", "lib", "tests", "docs", "frontend", "backend", "packages")
              if (workspace / name).is_dir() and not (workspace / name).is_symlink()]
    changes = []
    for state in history(workspace, runs):
        paths = state.get("changed_paths")
        if not verified(state) or not isinstance(paths, list):
            continue
        safe = [name for name in paths[:12] if isinstance(name, str) and len(name) <= 150
                and not Path(name).is_absolute() and ".." not in Path(name).parts and "\0" not in name
                and not sensitive_path(workspace / name, workspace, profile)]
        if safe:
            changes.append(safe[:5])
        if len(changes) == 3:
            break
    data = {"decisions": notes[-5:][::-1], "directories": layout,
            "dependencies": _dependencies(workspace), "verified_changes": changes}
    return redact(json.dumps(data, ensure_ascii=False)) if any(data.values()) else ""


def performance(workspace: Path, runs: Path, snapshot, language: str) -> list[str]:
    tr = language == "tr"
    lines = ["Model · Başarı · Medyan süre · Yerel token" if tr else
             "Model · Success · Median time · Local tokens"]
    groups = {}
    for state in history(workspace, runs):
        try:
            seconds = float(state.get("elapsed_seconds", state.get("metrics", {}).get("wall_seconds", 0)))
            tokens = int(state["usage"]["local_tokens"])
            plan = state.get("model_plan", {})
            label = str(state["model"])
            if plan.get("switched"):
                label = f"{plan['primary']} → {label}"
            if plan.get("review"):
                label += f" + {plan['review']}"
            groups.setdefault(label, []).append((verified(state), seconds, tokens))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    for name, rows in sorted(groups.items()):
        times = [row[1] for row in rows if row[1] > 0]
        duration = f"{median(times):.1f} s" if times else "—"
        lines.append(f"{name} · {sum(row[0] for row in rows)}/{len(rows)} · {duration} · "
                     f"{sum(row[2] for row in rows):,}")
    if not groups:
        lines.append("Bu projede kayıt yok." if tr else "No runs for this project.")
    total = f"{snapshot.total_bytes / 2**30:.1f} GiB" if snapshot.total_bytes else "—"
    free = f"{snapshot.free_percent}%" if snapshot.free_percent is not None else "—"
    lines.append(f"RAM {total} · {free} " + ("şu an boş" if tr else "free now"))
    return lines


def tested_runs(workspace: Path, runs: Path):
    """Share a single evidence rule between automatic routing and the capability table."""
    for state in history(workspace, runs):
        plan = state.get("model_plan")
        if (not isinstance(plan, dict) or not state.get("write_allowed") or state.get("cloud_allowed")
                or plan.get("review") or plan.get("switched") or not isinstance(state.get("model"), str)):
            continue
        previous = state.get("rollback")
        evidence = state["verification"]
        if isinstance(previous, dict) and evidence.get("verdict") == "MISSING":
            evidence = previous.get("failed_checks", evidence)
        if not isinstance(evidence, dict) or not isinstance(evidence.get("checks"), list):
            continue
        if not verified(state) and evidence.get("verdict") != "FAIL":
            continue
        if not any(isinstance(c, dict) and c.get("name") in TESTS
                   and c.get("verdict", evidence.get("verdict")) in ("PASS", "FAIL")
                   for c in evidence["checks"]):
            continue
        paths = evidence.get("changed_paths") or state.get("changed_paths") or []
        yield state, paths if isinstance(paths, list) else []


def outcomes(workspace: Path, runs: Path, category: str, language="unknown") -> dict:
    """Prefer language-specific outcomes when two or more observations exist."""
    from modai.core.work_plan import language as detect_language
    results, specific = {}, {}
    for state, paths in tested_runs(workspace, runs):
        if state["model_plan"].get("category") != category:
            continue
        group = results.setdefault(state["model"], [])
        if len(group) < 12:
            group.append(verified(state))
        if language != "unknown" and detect_language(paths) == language:
            group = specific.setdefault(state["model"], [])
            if len(group) < 12:
                group.append(verified(state))
    results.update({model: rows for model, rows in specific.items() if len(rows) >= 2})
    return results

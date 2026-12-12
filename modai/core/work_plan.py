"""Local task breakdown. Work items are guidance, only the verifier decides success."""
from __future__ import annotations

import re
from pathlib import Path
from modai.security import sensitive_path

FILE = re.compile(r"(?<![\w./-])(?:[\w.-]+/)*[\w-]+\.(?:tsx?|jsx?|mjs|py|go|rs|css|html|md|txt|csv|toml|ya?ml|java|json|swift|rb|php|cpp|vue|sql)\b", re.I)
ACTION = re.compile(r"\b(?:fix|repair|create|implement|update|edit|add|change|write|refactor|modify|düzelt|onar|yaz|oluştur|güncelle|ekle|değiştir|uygula)\w*\b", re.I)
NEGATIVE = re.compile(r"\b(?:avoid|except|without|never|oluşturma\w*|ekleme\w*|yazma\w*|do not|don't|keep|preserve|koru\w*|dokunma\w*|değiştirme\w*)\b", re.I)


LANGUAGES = {"py": "python", "js": "javascript", "jsx": "javascript", "mjs": "javascript",
             "ts": "typescript", "tsx": "typescript", "go": "go", "rs": "rust", "java": "java",
             "html": "web", "css": "web", "vue": "web", "php": "php", "swift": "swift",
             "cpp": "cpp", "rb": "ruby", "sql": "sql"}


def language(paths):
    found = {LANGUAGES.get(Path(p).suffix[1:].lower()) for p in paths if isinstance(p, str)}
    found.discard(None)
    return next(iter(found)) if len(found) == 1 else "mixed" if found else "unknown"


def task_language(task):
    result = language(FILE.findall(task))
    if result == "unknown":
        for item in sorted(set(LANGUAGES.values())):
            if item in task.casefold().split():
                return item
    return result


def work_plan(task: str, workspace: Path, write: bool, profile="guarded"):
    items = [{"kind": "inspect", "title": "Inspect affected files and existing checks", "status": "active"}]
    if write:
        seen = set()
        parts = re.split(r"[\n;]+|(?<=[.!?])\s+|(?:,\s*)?\b(?:then|ardından|sonra)\b", task, flags=re.I)
        for part in parts:
            part = part.strip(" -\t")
            if not ACTION.search(part) or NEGATIVE.search(part):
                continue
            targets = FILE.findall(part)
            if not targets:
                items.append({"kind": "objective", "title": part[:220], "status": "pending"})
                if len(items) >= 13:
                    break
                continue
            for target in targets:
                if (target in seen or ".." in Path(target).parts
                        or sensitive_path(workspace / target, workspace, profile)):
                    continue
                seen.add(target)
                items.append({"kind": "implement", "target": target, "title": part[:220], "status": "pending",
                              "required_new": not (workspace / target).exists() and bool(
                                  re.search(r"\b(create|oluştur\w*)\b", part, re.I))})
                if len(items) >= 13:
                    break
            if len(items) >= 13:
                break
        if len(items) == 1:
            items.append({"kind": "implement", "title": "Make the smallest change satisfying the objective",
                          "status": "pending"})
    items.append({"kind": "verify", "title": "Verify the complete objective and repair failures", "status": "pending"})
    for item in items:
        item["criterion"] = {
            "inspect": "Observe project files or checks",
            "implement": "Confirm a nonempty new file" if item.get("required_new") else "Verify affected behavior",
            "objective": "Provide a targeted test or review manually",
            "verify": "Pass the applicable verification gates",
        }[item["kind"]]
    return items


def advance(plan, changed, *, inspected=False, verdict=None):
    if not plan:
        return
    if inspected or changed:
        plan[0]["status"] = "observed"
    for item in plan[1:-1]:
        if item["kind"] == "objective":
            item["status"] = "unconfirmed" if changed else "pending"
        elif (not item.get("target") and changed) or item.get("target") in changed:
            item["status"] = "changed"
        else:
            item["status"] = "pending"
    for item in plan:
        if item["status"] == "active":
            item["status"] = "pending"
    plan[-1]["status"] = "failed" if verdict == "FAIL" else "pending"
    if verdict == "PASS":
        plan[-1]["status"] = "passed"
        for step in plan[:-1]:
            if step["status"] == "pending":
                step["status"] = "unconfirmed"
    else:
        next((s for s in plan if s["status"] == "pending"), plan[-1])["status"] = "active"


def focus(plan):
    if not plan:
        return ""
    current = next((s for s in plan if s["status"] == "active"), plan[-1])
    remaining = [s["target"] for s in plan if s.get("target") and s["status"] in {"pending", "active"}]
    remaining.extend(s["title"] for s in plan if s["kind"] == "objective" and s != current)
    return (f"Work item {plan.index(current)+1}/{len(plan)}. {current.get('target', '')} {current['title']}. "
            f"Outstanding candidates: {', '.join(remaining)[:300]}. "
            f"Check: {current.get('criterion', 'verify objective')}. "
            "Follow the full user objective. Skip unnecessary edits. Verify all changes together.")


def missing_targets(plan, changed, workspace=None):
    # Only require file creation when explicitly requested. An untouched pre-existing
    # file can already meet its requirement and must never be edited just to tick a box.
    return [s["target"] for s in plan if s.get("required_new") and
            (s["target"] not in changed or (workspace is not None and
             (not (workspace / s["target"]).is_file() or not (workspace / s["target"]).stat().st_size)))]


def evidence(plan, changed, report, impact=None):
    """Keep observed modifications separate from demonstrated behavior."""
    if not plan:
        return
    checks = report.get("checks", [])
    passed = [c["name"] for c in checks if c.get("verdict") == "PASS"]
    for step in plan[1:-1]:
        target = step.get("target")
        if not target:
            step["evidence"] = {"status": "unconfirmed"}
            continue
        related = [c for c in checks if c["name"] == "acceptance" and
                   (c.get("details") or {}).get("target", "").rpartition(":")[0] == target]
        status = "unconfirmed"
        if related:
            status = "passed" if all(c["verdict"] == "PASS" for c in related) else "failed"
        step["evidence"] = dict(status=status, changed=target in changed,
                                checks=[c["name"] for c in related])
    plan[-1]["evidence"] = dict(status=report.get("verdict", "unconfirmed"), passed=passed,
                                 suggested_tests=(impact or {}).get("tests", [])[:12])

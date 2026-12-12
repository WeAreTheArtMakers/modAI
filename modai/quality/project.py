from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from modai.core.contracts import acceptance_contract, infer_contract
from modai.security import sensitive_path
from .python_checks import inspect_python
from .test_plan import discover_commands


@dataclass(slots=True)
class CheckResult:
    name: str
    verdict: str
    errors: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class VerificationReport:
    verdict: str
    checks: list[CheckResult]
    sequence: int
    changed_paths: list[str]

    @property
    def errors(self) -> list[str]:
        return [f"{check.name}: {error}" for check in self.checks for error in check.errors]

    def as_dict(self) -> dict[str, Any]:
        return {"verdict": self.verdict, "sequence": self.sequence,
                "changed_paths": self.changed_paths,
                "checks": [{"name": item.name, "verdict": item.verdict,
                            "errors": item.errors, "details": item.details} for item in self.checks]}


def is_static_site_task(task: str, workspace: Path) -> bool:
    folded = task.casefold()
    return (workspace / "index.html").exists() or any(marker in folded for marker in (
        "landing page", "landpage", "website", "web site", "web sitesi", "index.html",
        "html", "responsive", "statik site", "web sayfası",
    ))


def requires_artifact_change(task: str) -> bool:
    folded = task.casefold()
    return any(marker in folded for marker in (
        "create", "build", "implement", "fix", "repair", "edit", "write", "refactor", "migrate",
        "oluştur", "yap", "uygula", "düzelt", "onar", "yaz", "geliştir", "ekle", "kaldır",
        "code", "kod", "landing", "website", "uygulama",
    ))


def project_snapshot(workspace: Path, limit: int = 160, *, task: str = "", profile: str = "guarded") -> str:
    ignored = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache",
               ".modai", ".benchmark_run", ".run", "dist", ".next"}
    targets = set(re.findall(r"[\w./-]+\.[\w]+", task.casefold()))
    terms = set(re.findall(r"\w{3,}", task.casefold()))
    ranked = []
    for root, dirs, files in os.walk(workspace):
        directory = Path(root)
        dirs[:] = sorted(d for d in dirs if d not in ignored and not (directory / d).is_symlink()
                         and not sensitive_path(directory / d, workspace, profile))
        for name in dirs + sorted(files):
            item = directory / name
            if item.is_symlink() or sensitive_path(item, workspace, profile):
                continue
            relative = item.relative_to(workspace).as_posix()
            explicit = relative.casefold() in targets or name.casefold() in targets
            matches = len(terms.intersection(re.findall(r"\w+", relative.casefold())))
            ranked.append((not explicit, -matches, relative + ("/" if item.is_dir() else "")))
        if len(ranked) >= 5000:
            break
    lines = [row[-1] for row in sorted(ranked)[:limit]]
    if len(ranked) > limit:
        lines.append("…")
    return "\n".join(lines)[:6000] or "(empty directory)"


def project_instructions(workspace: Path) -> str:
    blocks: list[str] = []
    for name in ("AGENTS.md", "MODAI.md"):
        candidate = workspace / name
        if candidate.is_file():
            blocks.append(f"## {name}\n{candidate.read_text(encoding='utf-8', errors='replace')[:12000]}")
    return "\n\n".join(blocks)


class ProjectVerifier:
    def __init__(self, workspace: Path, task: str, command_runner: Callable[[list[str], int], dict[str, Any]],
                 write_allowed: bool = True, allow_project_commands: bool = True, privacy_profile: str = 'guarded') -> None:
        self.workspace = workspace
        self.task = task
        self.command_runner = command_runner
        self.write_allowed = write_allowed
        self.allow_project_commands = allow_project_commands
        self.privacy_profile = privacy_profile
        self.sequence = 0

    def _command_checks(self) -> list[CheckResult]:
        commands = discover_commands(self.workspace)
        if commands and not self.allow_project_commands:
            return [CheckResult("project_commands", "FAIL", [
                "Project scripts/tests were not executed. Explicitly enable trust_project_commands "
                "for this workspace after reviewing them."
            ], {"discovered": [name for name, _ in commands[:4]]})]
        results: list[CheckResult] = []
        for name, command in commands[:4]:
            try:
                result = self.command_runner(command, 300)
                verdict = "PASS" if result.get("exit_code") == 0 else "FAIL"
                details = {"argv": command, "exit_code": result.get("exit_code"),
                           "output": result.get("output", "")[-4000:]}
                errors = [] if verdict == "PASS" else [details["output"] or f"exit {details['exit_code']}"]
            except Exception as exc:
                verdict, details, errors = "FAIL", {"argv": command}, [str(exc)]
            results.append(CheckResult(name, verdict, errors, details))
        return results

    def verify(self, changed_paths: list[str]) -> VerificationReport:
        self.sequence += 1
        contract = infer_contract(self.task, self.workspace)
        acceptance = acceptance_contract(self.task, self.workspace)
        missing = [path for path in contract.files if not (self.workspace / path).is_file()
                   or (self.workspace / path).stat().st_size == 0]
        checks = [CheckResult("artifact_contract", "FAIL" if missing else "PASS",
                              [f"required file is missing or empty: {path}" for path in missing],
                              contract.as_dict())] if contract.files else []
        if self.write_allowed and requires_artifact_change(self.task) and not changed_paths:
            checks.append(CheckResult('artifact_change', 'FAIL', ['No requested artifact was changed; existing files alone do not prove task completion']))
        if any(path.endswith(".py") for path in changed_paths):
            errors, warnings = inspect_python(self.workspace, changed_paths, self.privacy_profile)
            checks.append(CheckResult("python_quality", "FAIL" if errors else "PASS", errors,
                                      {"warnings": warnings}))
        if contract.files:
            extras = sorted(set(changed_paths) - set(contract.files))
            if extras:
                checks[0].details["warnings"] = ["Check scope of additional changes: " + ", ".join(extras[:10])]
        checks.extend(self._command_checks())
        if is_static_site_task(self.task, self.workspace):
            from runtime_context import set_workspace
            from tools.browser_gate import validate_browser_quality
            from tools.static_site import validate_static_site
            set_workspace(self.workspace)
            for name, function in (("static_site", validate_static_site),
                                   ("browser_quality", validate_browser_quality)):
                try:
                    payload = json.loads(function("."))
                    verdict = str(payload.get("verdict", "FAIL"))
                    errors = [str(item) for item in payload.get("errors", [])]
                    errors.extend(f"{view.get('name', 'viewport')}: {error}"
                                  for view in payload.get("viewports", [])
                                  for error in view.get("errors", [])
                                  if not any(str(error) in existing for existing in errors))
                    if verdict == "FAIL" and not errors:
                        errors = [f"{name} failed without diagnostic details; inspect validator output"]
                    if verdict == "SKIP":
                        verdict, errors = "FAIL", ["required static-site evidence was skipped"]
                except Exception as exc:
                    verdict, payload, errors = "FAIL", {}, [f"{type(exc).__name__}: {exc}"]
                checks.append(CheckResult(name, verdict, errors, payload))
        # A bare "responsive/index.html" request already has the historical
        # browser/asset gates. Add this narrower gate when concrete feature
        # requirements or an explicit local acceptance source exist.
        targeted = any(item.source == "README.md" or item.id not in {"responsive", "index_html"}
                       for item in acceptance.requirements)
        if targeted and contract.static_site:
            from .requirements import evaluate_requirements
            coverage = evaluate_requirements(self.workspace, acceptance)
            checks.append(CheckResult("requirement_coverage", coverage["verdict"],
                                      coverage["errors"], coverage))
            checks.append(CheckResult("visual_design", "UNAVAILABLE", [], {
                "reason": "No independent screenshot aesthetics review has been performed; browser runtime is not visual-design certification"
            }))
        verdict = "PASS" if checks and all(item.verdict == "PASS" or
            (item.name == "visual_design" and item.verdict == "UNAVAILABLE") for item in checks) else "FAIL"
        if not checks:
            if not self.write_allowed or not requires_artifact_change(self.task):
                checks.append(CheckResult("read_only_analysis", "PASS"))
            else:
                checks.append(CheckResult("artifact_change", "PASS" if changed_paths else "FAIL",
                                          [] if changed_paths else ["no artifact was changed"]))
            verdict = checks[0].verdict
        return VerificationReport(verdict, checks, self.sequence, sorted(changed_paths))

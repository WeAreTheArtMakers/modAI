"""Sequential candidates on one Git baseline. Only reproducible, tested patches compete."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from modai.core.project_history import TESTS
from modai.orchestration.diversity import structure
from modai.orchestration.durable import git, isolated_copy
from modai.quality.independent import integrity
from modai.quality.project import ProjectVerifier
from modai.security import redact, secure_atomic_text
from modai.tools.coding import CodingTools
from modai.tools.policy import Capabilities, ToolPolicy

STRATEGIES = (
    "Prefer a minimal direct correction at the failing expression.",
    "Check data flow and edge cases. Prefer correcting the underlying invariant.",
    "Consider a simpler implementation using the existing standard library and preserve the public API.",
)


def evaluate(source, folder, state, base, profile, trusted):
    report = state.get("verification", {})
    if (state.get("status") != "completed" or report.get("verdict") != "PASS" or
            not state.get("patch") or state.get("base_commit") != base):
        return {"eligible": False, "reason": state.get("status", "missing")}
    suites = {c["name"] for c in report["checks"] if c["name"] in TESTS and c["verdict"] == "PASS"}
    if not suites:
        return {"eligible": False, "reason": "No passing test suite"}
    patch = folder / "changes.patch"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        replay = {}
        root = isolated_copy(source, Path(temp), replay)
        if replay["base_commit"] != base:
            raise ValueError("Git HEAD changed during comparison")
        git(root, "apply", "--index", str(patch.resolve()))
        if integrity(root, state["test_baseline"]).verdict != "PASS":
            raise ValueError("Test integrity failed in replay")
        tools = CodingTools(root, ToolPolicy(Capabilities(test=trusted)), folder / "replay", privacy_profile=profile)
        verifier = ProjectVerifier(root, state["task"], tools.bash, True, trusted, profile)
        result = verifier.verify(state["changed_paths"])
        if state.get("probes"):
            from modai.quality.probes import run_cases
            result.checks.append(run_cases(root, state["probes"], profile, trusted))
        passed = {c.name for c in result.checks if c.verdict == "PASS"}
        if (result.verdict != "PASS" or not suites <= passed or
                integrity(root, state["test_baseline"]).verdict != "PASS"):
            return {"eligible": False, "reason": "Clean replay failed"}
        shape, hints = structure(root, state["changed_paths"])
        stats = git(root, "diff", "--cached", "--numstat", "--no-renames", "HEAD").splitlines()
        lines = sum(int(n) for row in stats for n in row.split(b"\t")[:2])
    return dict(eligible=True, lines=lines, files=len(stats), size=patch.stat().st_size,
                patch=str(patch), suites=sorted(suites), structure=shape, constructs=hints)


def compare(agent, source, task, count):
    if not (agent.isolate and agent.protect_tests) or count not in (2, 3):
        raise ValueError("Comparison requires isolated copies and test protection")
    base = git(source, "rev-parse", "HEAD").decode().strip()
    if git(source, "status", "--porcelain").strip():
        raise ValueError("Alternative comparison needs a clean Git repository")
    rows, seen = [], {}
    strategies = list(STRATEGIES[:count])
    agent.comparison_deadline = time.monotonic() + agent.settings.max_hours * 3600
    try:
        for i, strategy in enumerate(strategies, 1):
            if time.monotonic() >= agent.comparison_deadline:
                break
            if seen:
                used = list(dict.fromkeys(h for row in rows for h in row.get("constructs", [])))
                strategy += (" Previous candidates used these constructs: " + ", ".join(used[:10]) +
                             ". Seek a different algorithm if equally correct. Avoid cosmetic variation.")
            agent.event("score", f"CANDIDATE · {i}/{len(strategies)}")
            agent.candidate = strategy
            agent.candidate_folder = None
            try:
                agent.run_task(task, write_allowed=True, allow_cloud=False)
                folder = agent.candidate_folder
                state = json.loads((folder / "state.json").read_text())
                trusted = state["mode"] != "orchestra" or agent.settings.trust_project_commands
                row = evaluate(source, folder, state, base, agent.settings.privacy_profile, trusted)
            except (ValueError, RuntimeError, OSError) as exc:
                row = {"eligible": False, "reason": redact(str(exc))[:300]}
            finally:
                agent.change_workspace(source)
            row.update(strategy=strategy, run=agent.candidate_folder.name if agent.candidate_folder else None)
            if row.get("structure"):
                prior = seen.setdefault(row["structure"], row["run"])
                if prior != row["run"]:
                    row["duplicate_of"] = prior
                    if i == count and len(seen) == 1 and all(r.get("eligible") for r in rows):
                        strategies.append("Try a distinct algorithm, such as an explicit loop or a different decomposition.")
            rows.append(row)
            if row.get("reason") in ("paused", "aborted"):
                break
    finally:
        agent.candidate = agent.comparison_deadline = agent.comparison_probes = None
    best = min((r for r in rows if r["eligible"]), key=lambda r: (r["lines"], r["files"], r["size"]), default=None)
    summary = {"distinct_structures": len(seen), "base": base, "candidates": rows, "selected": best}
    if agent.candidate_folder:
        path = agent.candidate_folder / "comparison.json"
        summary["report"] = str(path)
        secure_atomic_text(path, json.dumps(summary, ensure_ascii=False, indent=2))
    return summary

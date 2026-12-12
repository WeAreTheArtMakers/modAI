"""Language- and scenario-specific outcomes based on actual project verification."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from statistics import median

from modai.core.project_history import tested_runs, verified
from modai.core.work_plan import language

def capabilities(workspace, runs):
    groups = defaultdict(list)
    for state, paths in tested_runs(workspace, runs):
        plan = state["model_plan"]
        key = (state["model"], language(paths), str(plan.get("category", "other")))
        if len(groups[key]) < 12:
            duration = state.get("elapsed_seconds")
            groups[key].append((verified(state), duration if isinstance(duration, (int, float)) else 0))
    result = []
    for (model, lang, category), rows in sorted(groups.items()):
        times = [elapsed for passed, elapsed in rows if elapsed and passed]
        result.append({"model": model, "language": lang, "category": category,
                       "passed": sum(int(ok) for ok, _ in rows), "attempts": len(rows),
                       "median_success_seconds": round(median(times), 2) if times else None})
    return result


def project_choices(workspace, runs, category, lang, targets):
    """Prefer tested outcomes on the target file, then its non-root directory."""
    from modai.core.project_history import outcomes
    general = outcomes(workspace, runs, category, lang)
    paths = {Path(p) for p in targets}
    folders = {p.parent for p in paths if p.parent != Path(".")}
    exact, nearby = defaultdict(list), defaultdict(list)
    scope = {model: "project" for model in general}
    if paths:
        for state, changes in tested_runs(workspace, runs):
            if state["model_plan"].get("category") != category:
                continue
            if lang != "unknown" and language(changes) != lang:
                continue
            model = state["model"]
            touched = {Path(p) for p in changes if isinstance(p, str)}
            if touched & paths and len(exact[model]) < 12:
                exact[model].append(verified(state))
            if folders & {p.parent for p in touched} and len(nearby[model]) < 12:
                nearby[model].append(verified(state))
        for label, samples in (("directory", nearby), ("file", exact)):
            for model, rows in samples.items():
                if len(rows) >= 2:
                    general[model], scope[model] = rows, label
    return general, scope

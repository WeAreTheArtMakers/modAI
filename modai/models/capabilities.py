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

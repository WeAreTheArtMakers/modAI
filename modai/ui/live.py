"""Read-only observer for another terminal. Never runs tools or loads a model."""
import json
import sys
import time
from pathlib import Path

from modai.security import redact


def _clean(value):
    return "".join(c if c.isprintable() else " " for c in redact(str(value)))[:180]


def panel(state, run_id):
    plan = state.get("model_plan", {})
    usage = state.get("usage", {})
    checks = state.get("verification", {}).get("checks", [])
    activity = state.get("activity", {})
    stages = state.get("orchestra", {})
    lines = [f"MODAI · {run_id} · {state.get('status')} · {state.get('updated_at')}",
             f"{state.get('phase')} · {state.get('mode')} · {state.get('model')}",
             f"review {plan.get('review') or '—'} · fallback {plan.get('fallback') or '—'} · {plan.get('reason', '')}",
             f"turn {activity.get('turn', 0)} · {activity.get('event', '')} · {activity.get('tool', '')}",
             f"tokens · local {usage.get('local_tokens', 0)} · cloud {usage.get('cloud_tokens', 0)}",
             f"context {activity.get('total', '—')}/{activity.get('limit', '—')} · recall {activity.get('hits', 0)}"]
    budget = activity.get("budget")
    if budget:
        lines.append(f"{budget['phase']} · output {budget['output']} · history {budget['history']} · "
                     f"tool {budget['tool_excerpt']} · free {budget['free_percent']}% · "
                     f"last {budget['previous_seconds']} s")
    if state.get("initial_acceptance"):
        details = state["initial_acceptance"]["details"]
        lines.append(f"acceptance · initial {state['initial_acceptance']['verdict']} · "
                     f"cases {details['count']} · agent {details['proposed']}")
    if state.get("work_plan"):
        lines.append(" · ".join(f"{x.get('target',x['kind'])} {x['status']}" for x in state["work_plan"]))
    if state.get("cycles_used") or state.get("cycles_left"):
        lines.append(f"cycles used {state.get('cycles_used',0)} · remaining {state.get('cycles_left',0)}")
    if state.get("checkout"):
        lines.append(state.get("patch") or state["checkout"])
    if stages:
        lines.append(" · ".join(f"{key} {stages[key]}" for key in
                               ("research", "code", "verify", "review", "repair", "final_verify") if key in stages))
    lines.extend(["files · " + ", ".join(state.get("changed_paths", [])[:10]),
                  "checks · " + " · ".join(f"{c['name']} {c['verdict']}" for c in checks[:10])])
    if state.get("rollback"):
        lines.append("rollback · " + str(state["rollback"].get("restored", "conflict")))
    return "\n".join(_clean(line) for line in lines)


def observe(workspace: Path, runs: Path, identifier: str):
    if identifier and Path(identifier).name != identifier:
        raise ValueError("Expected a run ID")
    candidates = [runs / identifier] if identifier else sorted(runs.glob("*"), reverse=True)
    found = []
    for folder in candidates:
        path = folder / "state.json"
        if folder.is_symlink() or path.is_symlink() or not path.is_file():
            continue
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if state.get("workspace") == str(workspace.resolve()) and state.get("engine") == "coding-harness":
            if not found or state.get("status") == "running":
                found = [path]
            if state.get("status") == "running":
                break
    if not found:
        raise ValueError("No matching MODAI run in this project")
    path = found[0]
    interactive = sys.stdout.isatty()
    try:
        while True:
            state = json.loads(path.read_text(encoding="utf-8"))
            print(("\033[2J\033[H" if interactive else "") + panel(state, path.parent.name), flush=True)
            if not interactive or state.get("status") != "running":
                return
            time.sleep(2)
    except KeyboardInterrupt:
        return

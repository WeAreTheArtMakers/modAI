"""Deterministic endurance exercise. No model, network or user workspace is used."""
import argparse
import ast
import json
import resource
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modai.core.continuity import Continuity
from modai.core.decisions import Decisions, distill
from modai.core.harness import CodingHarness
from modai.core.long_memory import LongMemory
from modai.models.base import ModelResponse, ToolCall
from modai.models.fake import ScriptedRuntime
from modai.quality.independent import integrity, snapshot


def benchmark(count):
    start = time.monotonic()
    totals = dict(completed=0, recalled=0, repeated_edits_blocked=0, correct_values=0, protected=0)
    with tempfile.TemporaryDirectory(prefix="modai-endurance-") as directory:
        root = Path(directory).resolve()
        workspace = root / "project"
        workspace.mkdir()
        source = workspace / "ledger.py"
        source.write_text("limit = 0\n")
        (workspace / "setup.cfg").write_text("[metadata]\nname=ledger\n")
        baseline = snapshot(workspace, "guarded")
        with patch.object(Path, "home", return_value=root):
            for index in range(count):
                archive = LongMemory(workspace, "guarded")
                book = Continuity(archive, workspace, "guarded")
                graph = Decisions(book)
                if index % 25 == 0:
                    graph.save("units", f"Accounting epoch {index // 25}")
                if not index:
                    graph.save("ledger", "Store integer amounts", ["ledger.py"], ["units"])
                rules = graph.recall("Fix ledger.py", workspace)
                totals["recalled"] += any(s.endswith(f"epoch {index // 25}") for s in rules)
                edit = {"path": "ledger.py", "edits": [{"old": f"limit = {index}", "new": f"limit = {index+1}"}]}
                model = ScriptedRuntime([ModelResponse(tool_calls=[ToolCall("c", "edit", edit)]),
                                         ModelResponse(content="Updated limit.")])
                session = CodingHarness(runtime=model, workspace=workspace, run_dir=root / f"task-{index}",
                                        task="Fix ledger.py", write_allowed=True, context_size=6144,
                                        visual_review_enabled=False, max_auto_skills=0)
                session.project_memory = "\n".join(rules)
                session.coding_tools.experience = book
                session.coding_tools.protected = baseline
                for attempt in range(2):
                    try:
                        session.coding_tools.edit("ledger.py", [{"old": "missing", "new": "bad"}])
                    except ValueError as exc:
                        if attempt and "Repeated failed edit" in str(exc):
                            totals["repeated_edits_blocked"] += 1
                result = session.run()
                totals["completed"] += result.status == "completed"
                totals["correct_values"] += ast.literal_eval(ast.parse(source.read_text()).body[0].value) == index + 1
                totals["protected"] += integrity(workspace, baseline).verdict == "PASS"
                marker = "OldestLedgerPolicy" if index == 0 else f"entry{index}"
                session.session.append_message({"role": "user", "content": marker + " record" * 580})
                archive.sync(session.run_dir, verified=result.status == "completed")
            hit = archive.search("OldestLedgerPolicy")
            first = bool(hit and hit[0]["run"] == "task-0")
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return dict(mode="scripted", tasks=count, **totals, first_record=first,
                        passed=first and all(v == count for v in totals.values()),
                        archive=archive.stats(), database_bytes=archive.path.stat().st_size,
                        superseded=distill(book)["superseded"], wall_seconds=round(time.monotonic()-start, 2),
                        python_peak_mib=round(peak / (2**20 if sys.platform == "darwin" else 1024), 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, default=100)
    n = parser.parse_args().tasks
    if not 1 <= n <= 1000:
        parser.error("Expected 1–1000 tasks")
    report = benchmark(n)
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["passed"] else 1)

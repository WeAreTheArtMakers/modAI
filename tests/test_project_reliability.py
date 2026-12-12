import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import orchestrator
from config import Settings
from modai.core.budget import allocate, load_context
from modai.core.continuity import Continuity
from modai.core.decisions import Decisions, distill
from modai.core.harness import CodingHarness
from modai.core.long_memory import LongMemory
from modai.models.fake import ScriptedRuntime
from modai.orchestration.alternatives import compare
from modai.orchestration.durable import git
from modai.orchestration.scheduler import ResourceSnapshot
from modai.quality.independent import snapshot, integrity


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "prices.py").write_text("total = 0\n")
    (workspace / "receipt.py").write_text("from prices import total\n")
    (workspace / "test_bill.py").write_text("import receipt\ndef test_sum():\n    assert receipt.total == 3\n")
    return workspace


def book(root):
    return Continuity(LongMemory(root, "guarded"), root, "guarded")


def test_decision_revisions_and_transitive_impact(root):
    ledger = Decisions(book(root))
    ledger.save("currency", "Dollars")
    ledger.save("lines", "Every item", ["prices.py"], ["currency"])
    ledger.save("cart", "Include returns", parents=["lines"])
    ledger.save("currency", "Cents")
    assert ledger.save("currency", "Cents")["revision"] == 2
    impact = ledger.impact("currency")
    assert impact["dependents"] == ["cart", "lines"]
    assert impact["files"] == ["prices.py", "receipt.py", "test_bill.py"]
    assert impact["tests"] == ["test_bill.py"]
    assert impact["previous"][0]["text"] == "Dollars"
    assert "currency@2 Cents" in ledger.recall("Fix receipt.py", root)
    assert "Dollars" not in str(ledger.recall("Fix prices.py", root))
    with pytest.raises(ValueError, match="cycle"):
        ledger.save("currency", "bad", parents=["cart"])
    with pytest.raises(ValueError, match="Unknown parent"):
        ledger.save("currency", "bad", parents=["missing"])
    assert ledger.impact("currency")["decision"]["revision"] == 2


@pytest.mark.parametrize("path", ["../outside", ".env", "/tmp/a", ".git/config"])
def test_decision_scope_validation(root, path):
    with pytest.raises(ValueError):
        Decisions(book(root)).save("billing", "Amounts", [path])


def test_consolidation_is_non_destructive_and_omits_conflicting_notes(root):
    memory = book(root)
    for note in ("timeout = 15", "timeout = 30", "Use cents", "use cents"):
        memory.remember("architecture", note)
    ledger = Decisions(memory)
    ledger.save("currency", "old")
    ledger.save("currency", "new")
    summary = distill(memory)
    assert summary["duplicates"] == 1 and summary["superseded"] == 1
    assert len(summary["conflicts"]) == 1
    assert memory.knowledge()["architecture"] == ["use cents"]
    assert "timeout" not in str(memory.documents())
    assert "currency: new" in memory.documents()
    assert "currency: old" not in memory.documents()
    assert summary == distill(memory)


def test_adaptive_budgets_respect_ceiling_latency_pressure_and_phase():
    normal = ResourceSnapshot(free_percent=50)
    tight = ResourceSnapshot(free_percent=17, swapout_pages_per_second=70)
    assert load_context(8192, tight) == 4096
    assert load_context(2048, tight) == 2048
    assert load_context(8192, ResourceSnapshot(total_bytes=8 * 2**30)) == 6144
    standard = allocate(6144, 2048, "implement", normal, 0, 3000)
    slow = allocate(6144, 2048, "implement", normal, 112, 3000)
    dense = allocate(6144, 2048, "implement", normal, 0, 5000)
    assert slow["output"] < standard["output"]
    assert dense["history"] < standard["history"]
    assert allocate(6144, 2048, "repair", tight, 1, 3000)["pressure"]
    assert allocate(6144, 512, "inspect", tight, 1, 3000)["output"] <= 512


def test_guard_prevents_write_and_detects_external_change_before_suite(root):
    harness = CodingHarness(runtime=ScriptedRuntime([]), workspace=root, run_dir=root.parent / "run",
                            task="Fix prices.py", write_allowed=True)
    harness.coding_tools.protected = snapshot(root, "guarded")
    with pytest.raises(PermissionError):
        harness.coding_tools.write("test_bill.py", "pass")
    with pytest.raises(PermissionError):
        harness.coding_tools.edit("test_bill.py", [{"old": "3", "new": "0"}])
    (root / "test_bill.py").unlink()
    harness.verifier.verify = Mock(side_effect=AssertionError("must not execute changed suite"))
    assert harness._verify().verdict == "FAIL"
    harness.verifier.verify.assert_not_called()


def test_guard_checks_again_after_tests(root):
    from modai.quality.project import VerificationReport
    harness = CodingHarness(runtime=ScriptedRuntime([]), workspace=root, run_dir=root.parent / "run",
                            task="Fix prices.py", write_allowed=True)
    harness.coding_tools.protected = snapshot(root, "guarded")
    def mutate(_paths):
        (root / "test_bill.py").write_text("# skipped")
        return VerificationReport("PASS", [], 1, [])
    harness.verifier.verify = mutate
    assert harness._verify().verdict == "FAIL"
    assert integrity(root, harness.coding_tools.protected).verdict == "FAIL"


def reply(content):
    return {"message": {"content": content}, "prompt_eval_count": 8, "eval_count": 2}


def write(content):
    call = {"id": "c", "function": {"name": "write", "arguments": {"path": "prices.py", "content": content}}}
    return {"message": {"content": "", "tool_calls": [call]}}


def agent(root, replies):
    settings = Settings(workspace=str(root), model="one", internet_enabled=False, stream_output=False,
                        long_memory=True, visual_review=False, harness_mode="solo", auto_rollback=True)
    client = Mock(spec=["chat"])
    client.chat.side_effect = replies
    runner = orchestrator.Orchestrator(settings, client=client, resource_probe=ResourceSnapshot)
    runner.adaptive = runner.protect_tests = True
    return runner


@pytest.mark.parametrize("review,passed", [
    ('{"verdict":"PASS","reason":"Correct amount"}', True),
    ('{"verdict":"FAIL","reason":"Missing rounding"}', False),
    ("seems ok", False),
])
def test_review_fresh_context_usage_and_rollback(root, review, passed):
    Decisions(book(root)).save("amount", "Count all items", ["prices.py"])
    runner = agent(root, [write("total = 3\n"), reply("WRITER_CLAIM"), reply(review)])
    runner.independent = True
    runner.run_task("Fix prices.py", write_allowed=True)
    state = json.loads(next(orchestrator.RUNS.glob("*/state.json")).read_text())
    assert (state["status"] == "completed") == passed
    assert state["usage"]["local_tokens"] == 20
    assert (root / "prices.py").read_text() == ("total = 3\n" if passed else "total = 0\n")
    request = runner.client.chat.call_args.kwargs
    assert not request.get("tools") and len(request["messages"]) == 2
    assert "WRITER_CLAIM" not in str(request) and "Count all items" in str(request)
    evidence_prompt = json.loads(request["messages"][-1]["content"])
    examples = evidence_prompt["existing_test_examples"]
    assert "assert receipt.total == 3" in examples["test_bill.py"]
    assert state["activity"]["budget"]["output"] <= 2048
    evidence = state["verification"] if passed else state["rollback"]["failed_checks"]
    checks = {c["name"]: c["verdict"] for c in evidence["checks"]}
    assert checks["test_integrity"] == "PASS"
    assert checks["independent_review"] == ("PASS" if passed else "FAIL")


def test_comparison_replays_patches_and_selects_smallest_tested_change(root):
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
    runner = agent(root, [write("first = 1\ntotal = first + 2\n"), reply("done"),
                          write("total = 3\n"), reply("done")])
    runner.isolate = True
    report = compare(runner, root, "Fix prices.py", 2)
    assert all(c["eligible"] for c in report["candidates"]), report
    assert report["selected"] == report["candidates"][1]
    assert (root / "prices.py").read_text() == "total = 0\n"
    assert not git(root, "status", "--porcelain")
    assert len(list(orchestrator.RUNS.glob("*/comparison.json"))) == 1


def test_benchmark_smoke():
    from scripts.benchmark_continuity import benchmark
    result = benchmark(3)
    assert result["passed"] and result["archive"]["runs"] == 3


def test_review_only_uses_affected_baseline_tests(root):
    from modai.quality.independent import related_examples
    (root / "test_other.py").write_text("def test_other(): assert True")
    harness = CodingHarness(runtime=ScriptedRuntime([]), workspace=root, run_dir=root.parent / "run",
                            task="Fix prices.py", write_allowed=True)
    harness.coding_tools.protected = snapshot(root, "guarded")
    (root / "test_new.py").write_text("import prices")
    assert set(related_examples(harness, ["prices.py"])) == {"test_bill.py"}


def test_changed_source_during_model_review_blocks_delivery(root):
    from modai.quality.independent import independent_review
    from modai.models.base import ModelResponse
    from modai.core.harness import HarnessResult
    runtime = ScriptedRuntime([])
    harness = CodingHarness(runtime=runtime, workspace=root, run_dir=root.parent / "run",
                            task="Fix prices.py", write_allowed=True)

    def change(*args, **kwargs):
        (root / "prices.py").write_text("total = 99")
        return ModelResponse(content='{"verdict":"PASS","reason":"OK"}')

    runtime.generate = change
    result = HarnessResult("completed", "", {}, ["prices.py"], {"checks": []}, 1, {})
    check = independent_review(harness, result, [])
    assert check.verdict == "FAIL" and "changed while" in check.errors[0]

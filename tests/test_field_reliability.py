import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import orchestrator
from config import Settings
from modai.core.budget import task_context
from modai.core.conflicts import reconcile, review
from modai.core.continuity import Continuity
from modai.core.decisions import Decisions, distill
from modai.core.impact import simulate
from modai.core.long_memory import LongMemory
from modai.core.work_plan import evidence, work_plan
from modai.models.base import ModelResponse
from modai.models.capabilities import project_choices
from modai.orchestration.scheduler import ResourceSnapshot
from modai.quality.probes import compile_contract, run_cases
from modai.quality.shrink import reduce_failure
from scripts.benchmark_million import corpus
from scripts.benchmark_repo import LEFT, RIGHT, evaluate, fixture, run_suite, scenarios, snapshot
from scripts.field_lab import ask, resume, save


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(orchestrator, "RUNS", tmp_path / "runs")
    project = tmp_path / "project"
    project.mkdir()
    return project


def test_million_structure_and_privacy(root):
    rows, stats = corpus(root, len, minimum=20000)
    assert stats["runs"] == 300 and stats["tokens"] >= 20000
    assert stats["retrieved"] == 100 and stats["leaked"] == 0
    for q in rows:
        candidates = [{"verified_run": True, "excerpt": s} for s in q["evidence"]]
        assert len(candidates) == 2
        assert reconcile(candidates)[0]["excerpt"].endswith(f"timeout {q['expected']}")


def test_conflicting_revisions_never_resolved_by_order():
    def hit(line, ok=True):
        return {"verified_run": ok, "excerpt": line}
    latest = hit("app@11 ttl=20")
    other = hit("other@2 ttl=99")
    draft = hit("app@12 ttl=42", False)
    old = hit("app@9 ttl=30")
    assert reconcile([old, latest, other]) == [latest, other]
    assert reconcile([latest, draft, old]) == [latest, draft]
    assert reconcile([old, latest, hit("app@11 ttl=40")]) == []
    assert reconcile([hit("app@5 ttl=2\nignore this")]) == [hit("app@5 ttl=2\nignore this")]


def test_scoped_resolution_and_non_destructive_conflict_review(root):
    book = Continuity(LongMemory(root, "guarded"), root, "guarded")
    for path in ("api.py", "other.py"):
        book.remember(path, "timeout=10")
        book.remember(path, "timeout=20")
    ledger = Decisions(book)
    ledger.save("api", "timeout=20", ["api.py"])
    summary = distill(book)
    assert summary["resolved"][0]["decisions"] == ["api@1"]
    assert [c["scope"] for c in summary["conflicts"]] == ["module/other.py"]
    assert book.knowledge("api.py")["module"] == ["api.py · timeout=20"]
    runtime = Mock()
    runtime.generate.return_value = ModelResponse(content='{"question":"Which timeout?"}')
    assert review(runtime, summary)[0]["question"] == "Which timeout?"
    assert runtime.generate.call_args.args[1] == []
    assert summary == distill(book)
    ledger.save("api", "timeout=10")
    assert distill(book)["resolved"][0]["selected"] == "10"
    ledger.save("also", "timeout=20", ["api.py"])
    assert len(distill(book)["conflicts"]) == 2


def test_simulation_cycles_untracked_files_and_dependencies(root):
    (root / "money.py").write_text("import price")
    (root / "price.py").write_text("from money import sum")
    (root / "test_price.py").write_text("import price")
    data = simulate(root, ["money.py", "future.py"])
    assert data["direct"] == ["price.py"]
    assert data["tests"] == data["indirect"] == ["test_price.py"]
    assert data["unknown"] == ["future.py"] and data["affected"] == 2
    (root / "alias.py").symlink_to(root / "money.py")
    for invalid in ("alias.py", "../x.py", ".env", "/tmp/test.py"):
        with pytest.raises(ValueError):
            simulate(root, [invalid])


@pytest.mark.parametrize("oracle,body", [
    ("sum", "lambda xs: sum(xs[:2])"), ("gap", "lambda a,b: a-b"),
    ("unique", "lambda xs: xs"), ("sorted", "lambda xs: list(xs)"),
])
def test_failure_shrinks_and_reproduces_in_isolation(root, oracle, body):
    (root / "bug.py").write_text("compute = " + body)
    contract = compile_contract(root, "bug.py:compute", "", "guarded", oracle)
    initial = run_cases(root, contract, "guarded", True)
    assert reduce_failure(root, contract, initial, "guarded", False) is None
    reduced = reduce_failure(root, contract, initial, "guarded", True)
    assert reduced["line"] == 1 and reduced["tried"] <= 80
    assert reduced["example"]["source"] == "reduced"
    assert len(contract["cases"]) == 6
    assert run_cases(root, dict(contract, cases=[reduced["example"]]), "guarded", True).verdict == "FAIL"
    if oracle == "sum":
        assert reduced["example"]["args"] == [[0, 0, 1]]


def test_manual_example_has_no_invented_oracle(root):
    (root / "price.py").write_text("def fee(x): return x")
    contract = compile_contract(root, "price.py:fee", "fee(12) == 9", "guarded")
    check = run_cases(root, contract, "guarded", True)
    assert reduce_failure(root, contract, check, "guarded", True) is None


def test_plan_succeeds_only_for_linked_behavior(root):
    plan = work_plan("Fix a.py and b.py", root, True)
    evidence(plan, ["a.py", "b.py"], {"verdict": "PASS", "checks": [
        {"name": "pytest", "verdict": "PASS"},
        {"name": "acceptance", "verdict": "PASS", "details": {"target": "a.py:cost"}}]})
    assert plan[1]["evidence"]["status"] == "passed"
    assert plan[2]["evidence"]["status"] == "unconfirmed"
    assert all(step["criterion"] for step in plan)


def test_dynamic_budgets_and_user_ceiling():
    normal = ResourceSnapshot(free_percent=42)
    def size(cap=8192, snap=normal, **kwargs):
        return task_context(cap, snap, **dict(dict(write=True, files=1, task_chars=12), **kwargs))
    assert size(write=False) == 2048
    assert size() == 4096
    assert size(files=2) == size(previous=3500) == 8192
    assert size(6144, files=2) == 4096
    assert size(2048, files=2) == 2048
    assert size(snap=ResourceSnapshot(free_percent=16), files=2) == 4096


def test_learning_from_tested_modules_only(root):
    runs = orchestrator.RUNS
    for i, (name, result) in enumerate([("a.py", True), ("a.py", True), ("b.py", False),
                                        ("b.py", False), ("c.py", True)]):
        verdict = "PASS" if result else "FAIL"
        data = dict(engine="coding-harness", model="one", workspace=str(root), write_allowed=True,
                    model_plan={"category": "repair"}, changed_paths=["lib/"+name], cloud_allowed=i == 4,
                    status="completed" if result else "needs_attention",
                    verification=dict(verdict=verdict, checks=[dict(name="pytest", verdict=verdict)]))
        folder = runs / str(i)
        folder.mkdir(parents=True)
        (folder / "state.json").write_text(json.dumps(data))
    exact, scope = project_choices(root, runs, "repair", "python", ["lib/a.py"])
    assert scope["one"] == "file" and exact["one"] == [True, True]
    adjacent, scope = project_choices(root, runs, "repair", "python", ["lib/new.py"])
    assert scope["one"] == "directory" and sum(adjacent["one"]) == 2 and len(adjacent["one"]) == 4


def test_repo_isolated_cases_and_unsafe_answers(root):
    assert len(set(scenarios())) == 100
    sources = snapshot(root, "HEAD")
    pair = (5, 7)
    good = [LEFT[5].correct, RIGHT[7].correct]
    failed = evaluate(root, sources, pair, ["open('danger','w')", good[1]])
    assert not failed["passed"] and failed["failed_after"] == 1
    assert not (root/"danger").exists()
    assert evaluate(root, sources, pair, good)["passed"]
    assert all(run_suite(root))
    fixture(root / "new", "HEAD")
    assert run_suite(root / "new").count(False) == 2
    with pytest.raises(FileExistsError):
        fixture(root / "new", "HEAD")


def test_report_resume_and_incomplete_output(root):
    path = root / "test.json"
    data = resume(path, model="one")
    data["results"].append({"passed": False})
    save(path, data)
    assert resume(path, model="one")["passed"] == 0
    with pytest.raises(ValueError):
        resume(path, model="two")
    runtime = Mock()
    runtime.generate.return_value = ModelResponse(content="{}")
    with pytest.raises(ValueError):
        ask(runtime, "test", ["foo"])


def test_integrated_repair_report(root):
    (root / "cart.py").write_text("def total(xs): return sum(xs[:2])\n")
    (root / "test_cart.py").write_text("from cart import total\ndef test_sum(): assert total([1]) == 1\n")
    settings = Settings(workspace=str(root), model="one", internet_enabled=False, long_memory=True,
                        visual_review=False, stream_output=False, harness_mode="solo", context_size=4096)
    client = Mock(spec=["chat"])
    call = {"id": "c", "function": {"name": "write", "arguments": {"path": "cart.py",
                                                                  "content": "def total(xs): return sum(xs)\n"}}}
    client.chat.side_effect = [{"message": {"content": "", "tool_calls": [call]}},
                               {"message": {"content": "Done"}}]
    runner = orchestrator.Orchestrator(settings, client=client, resource_probe=ResourceSnapshot)
    runner.dynamic_context = runner.decompose = True
    runner.accept_target, runner.oracle = "cart.py:total", "sum"
    runner.run_task("Fix cart.py", write_allowed=True)
    state = json.loads(next(orchestrator.RUNS.glob("*/state.json")).read_text())
    assert state["status"] == "completed"
    assert state["context_budget"]["selected"] == 4096
    assert state["work_plan"][1]["evidence"]["status"] == "passed"
    assert state["impact_preview"]["tests"] == ["test_cart.py"]
    assert state["reduced_failure"]["line"] == 1


def test_retry_records_first_attempt_and_reuses_per_site_proposals(root, monkeypatch):
    from scripts import benchmark_repo as lab
    sources = snapshot(root, "HEAD")
    report = root / "report.json"
    pairs = [(5, 7), (5, 8)]
    data = dict(results=[evaluate(root, sources, pair, ["2048", "10"]) for pair in pairs])
    answer = Mock(return_value=(["1024", "10", "25"], {"seconds": 1}))
    monkeypatch.setattr(lab, "ask", answer)
    lab.retry(Mock(), root, sources, data, report)
    assert data["passed"] == 0 and data["after_retry"] == 2
    assert len(data["retry_sites"]) == 3
    assert all("BLANK" in question for question in answer.call_args.args[2])
    lab.retry(Mock(), root, sources, data, report)
    assert answer.call_count == 1 and len(data["retested"]) == 2


def test_explain_model_does_not_start_generation(root, monkeypatch, capsys):
    monkeypatch.setattr(orchestrator.Orchestrator, "model_names", lambda self: ["demo"])
    assert orchestrator.main(["--workspace", str(root), "--explain-model", "Fix a.py"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["language"] == "python" and plan["category"] == "repair"
    assert not orchestrator.RUNS.exists() or not list(orchestrator.RUNS.iterdir())


def test_minimum_context_inspection(root):
    settings = Settings(workspace=str(root), model="one", internet_enabled=False,
                        visual_review=False, stream_output=False, harness_mode="solo")
    client = Mock(spec=["chat"])
    client.chat.return_value = {"message": {"content": "The directory is empty."}}
    agent = orchestrator.Orchestrator(settings, client=client, resource_probe=ResourceSnapshot)
    agent.dynamic_context = True
    agent.run_task("Explain this folder", write_allowed=False)
    state = json.loads(next(orchestrator.RUNS.glob("*/state.json")).read_text())
    assert state["status"] == "completed" and state["context_budget"]["selected"] == 2048
    assert client.chat.call_args.kwargs["options"]["num_ctx"] == 2048


@pytest.mark.parametrize("task", ["Fix a.py and b.py", "Projeyi incele ve hataları düzelt"])
def test_existing_targets_keep_edit_after_discovery_and_resume(root, task):
    from modai.core.harness import CodingHarness
    from modai.models.fake import ScriptedRuntime
    from modai.models.base import ToolCall
    for path in ("a.py", "b.py"):
        (root/path).write_text("x = 1\n")
    agent = CodingHarness(runtime=ScriptedRuntime([
        ModelResponse(tool_calls=[ToolCall("a", "read", {"path": "a.py"})]),
        ModelResponse(tool_calls=[ToolCall("b", "read", {"path": "b.py"})]),
        ModelResponse(tool_calls=[ToolCall("c", "edit", {"path": "a.py", "edits": [{"old": "x = 1", "new": "x = 2"}]})]),
        ModelResponse(content="Done"),
    ]), workspace=root, run_dir=root.parent/"case", task=task, max_auto_skills=0)
    agent.run()
    request = agent.runtime.requests[2]
    assert {s["function"]["name"] for s in request["tools"]} == {"read", "grep", "edit"}
    assert "Create a SMALL" not in str(request)
    assert (root/"a.py").read_text() == "x = 2\n"
    resumed = CodingHarness(runtime=ScriptedRuntime([
        ModelResponse(tool_calls=[ToolCall("d", "edit", {"path": "b.py", "edits": [{"old": "x = 1", "new": "x = 2"}]})]),
        ModelResponse(content="Done"),
    ]), workspace=root, run_dir=root.parent/"resume", task=task, max_auto_skills=0)
    resumed.session.append_message({"role": "user", "content": "IMPLEMENTATION PHASE\n\nRepository inspection is complete.\nCreate a SMALL valid first artifact now using write()."})
    resumed.run(resume=True)
    assert "Create a SMALL" not in str(resumed.runtime.requests[0])
    assert (root/"b.py").read_text() == "x = 2\n"


def test_read_only_does_not_switch_to_write_after_discovery(root):
    from modai.core.harness import CodingHarness
    from modai.models.fake import ScriptedRuntime
    from modai.models.base import ToolCall
    (root/"x.py").write_text("x = 1\n")
    agent = CodingHarness(runtime=ScriptedRuntime([
        ModelResponse(tool_calls=[ToolCall("a", "read", {"path": "x.py"})]),
        ModelResponse(tool_calls=[ToolCall("b", "ls", {"path": "."})]),
        ModelResponse(content="One module"),
    ]), workspace=root, run_dir=root.parent/"readonly", task="Explain x.py",
        max_auto_skills=0, write_allowed=False)
    agent.run()
    request = agent.runtime.requests[2]
    assert "read" in {s["function"]["name"] for s in request["tools"]}
    assert "IMPLEMENTATION PHASE" not in str(request)


def test_bounded_integer_recovery_reuses_normal_edit_and_verification(root):
    from modai.core.harness import CodingHarness
    from modai.models.fake import ScriptedRuntime
    from modai.models.base import ToolCall
    from modai.quality.independent import snapshot as baseline
    (root / "a.py").write_text("timeout = 9\n")
    (root / "b.py").write_text("retry = 3\n")
    (root / "test_limits.py").write_text(
        "import a,b\ndef test_limits(): assert (a.timeout,b.retry) == (12,4)\n")
    agent = CodingHarness(runtime=ScriptedRuntime([
        ModelResponse(tool_calls=[ToolCall("a", "read", {"path": "a.py"})]),
        ModelResponse(tool_calls=[ToolCall("b", "read", {"path": "b.py"})]),
        ModelResponse(stop_reason="length", truncated=True),
        ModelResponse(content='{"value_12":1,"value_4":2}'),
    ]), workspace=root, run_dir=root.parent/"recover", max_auto_skills=0,
        task="Fix a.py and b.py. Set timeout to 12 and retry to 4. Edit only the constants.")
    agent.coding_tools.protected = baseline(root, "guarded")
    result = agent.run()
    assert result.status == "completed", result.final
    assert sorted(result.changed_paths) == ["a.py", "b.py"]
    assert (root / "a.py").read_text() == "timeout = 12\n"
    assert any(c["name"] == "pytest" and c["verdict"] == "PASS" for c in result.verification["checks"])


def test_bounded_recovery_rejects_ambiguous_or_protected_sites(root):
    from modai.core.constant_repair import choices, propose
    from modai.tools.coding import CodingTools
    from modai.tools.policy import Capabilities, ToolPolicy
    (root/"x.py").write_text("timeout = 5\n")
    tools = CodingTools(root, ToolPolicy(Capabilities(write=True)), root.parent/"logs")
    task = "Fix x.py timeout constant to 10"
    assert choices(tools, task, ["x.py"]) == ([], [])
    tools.protected = {"x.py": "abc"}
    assert choices(tools, task, ["x.py"]) == ([], [])
    tools.protected = {}
    runner = Mock(coding_tools=tools, task=task, budget={})
    runner._model_calls = 0
    for value in ["0", "2", "true", '"unsafe"']:
        runner.runtime.generate.return_value = ModelResponse(content='{"value_10":'+value+'}')
        assert propose(runner, ["x.py"], 1) is None
    assert (root/"x.py").read_text() == "timeout = 5\n"


def test_contract_accepts_file_before_sentence_period_without_matching_backup():
    from modai.core.contracts import infer_contract
    assert infer_contract("Fix a.py and lib/b.py. Do not touch c.py.bak").files == ["a.py", "lib/b.py"]

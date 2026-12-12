import fcntl
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import orchestrator
from config import Settings
from modai.core.code_map import code_map
from modai.core.continuity import Continuity
from modai.core.decisions import Decisions
from modai.core.long_memory import LongMemory
from modai.core.reliability import report, score
from modai.models.base import ModelResponse, Usage
from modai.orchestration.alternatives import compare
from modai.orchestration.diversity import structure
from modai.orchestration.durable import git
from modai.orchestration.scheduler import ResourceSnapshot
from modai.orchestration.task_queue import TaskQueue
from modai.quality.probes import challenge, compile_contract, run_cases
from scripts.benchmark_live import grade, run


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(orchestrator, "RUNS", tmp_path / "runs")
    root = tmp_path / "repo"
    root.mkdir()
    (root / "billing.py").write_text("def total(items):\n    return sum(items[:2])\n")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
    return root


def agent(repo, replies):
    settings = Settings(workspace=str(repo), model="one", internet_enabled=False, cloud_enabled=False,
                        visual_review=False, stream_output=False, long_memory=True, harness_mode="solo")
    client = Mock(spec=["chat"])
    client.chat.side_effect = replies
    runner = orchestrator.Orchestrator(settings, client=client, resource_probe=ResourceSnapshot)
    runner.isolate = runner.protect_tests = True
    return runner


def write(expr="sum(items)", doc=""):
    content = "def total(items):\n" + doc + f"    return {expr}\n"
    call = {"id": "c", "function": {"name": "write", "arguments": {"path": "billing.py", "content": content}}}
    return {"message": {"content": "", "tool_calls": [call]}}


DONE = {"message": {"content": "Finished"}}


def test_explicit_cases_preserve_types_and_no_execution_of_instructions(repo):
    data = compile_contract(repo, "billing.py:total", "Fix\nassert total([3,4,5]) == 12", "guarded")
    assert run_cases(repo, data, "guarded", True).verdict == "FAIL"
    assert run_cases(repo, data, "guarded", False).verdict == "FAIL"
    (repo / "billing.py").write_text("def total(items): return sum(items)\n")
    assert run_cases(repo, data, "guarded", True).verdict == "PASS"
    for value in ["total(open('bad')) == 0", "total([1]) == 1+2", "total([1]) == 2"]:
        with pytest.raises(ValueError):
            compile_contract(repo, "billing.py:total", value, "guarded", "sum")
    with pytest.raises(ValueError):
        compile_contract(repo, "../other.py:total", "", "guarded", "sum")


@pytest.mark.parametrize("name,body", [
    ("sum", "lambda xs: sum(xs)"), ("sorted", "lambda xs: sorted(xs)"),
    ("gap", "lambda a,b: abs(a-b)"), ("reverse", "lambda xs: xs[::-1]"),
    ("unique", "lambda xs: list(dict.fromkeys(xs))")])
def test_generated_boundaries(repo, name, body):
    (repo / "billing.py").write_text("total = " + body)
    data = compile_contract(repo, "billing.py:total", "", "guarded", name)
    result = run_cases(repo, data, "guarded", True)
    assert result.verdict == "PASS" and result.details["count"] == 6


def test_agent_can_only_supply_inputs(repo):
    data = compile_contract(repo, "billing.py:total", "", "guarded", "sum", True)
    runtime = Mock()
    runtime.generate.return_value = ModelResponse(content='{"inputs":[1,2,3,4],"expected":3}')
    challenge(runtime, data, repo, "guarded", Mock())
    assert runtime.generate.call_args.args[1] == []
    result = run_cases(repo, data, "guarded", True)
    assert result.details["failures"][-1] == dict(args=[[1,2,3,4]], source="agent", actual="3", expected=10)
    for invalid in ('{"inputs":[]}', '{"inputs":[true]}', '{"inputs":["code"]}', '{"inputs":[0]}'):
        runtime.generate.return_value = ModelResponse(content=invalid)
        with pytest.raises(ValueError):
            challenge(runtime, data, repo, "guarded", Mock())


def test_end_to_end_frozen_acceptance_and_learning(repo):
    runner = agent(repo, [{"message": {"content": '{"inputs":[5,2,-3]}'}}, write(), DONE])
    runner.accept_target, runner.oracle, runner.counterexamples = "billing.py:total", "sum", True
    runner.run_task("Fix billing.py", write_allowed=True)
    folder = next(orchestrator.RUNS.iterdir())
    state = json.loads((folder / "state.json").read_text())
    assert state["status"] == "completed"
    assert state["initial_acceptance"]["verdict"] == "FAIL"
    assert any(c["name"] == "acceptance" and c["verdict"] == "PASS" for c in state["verification"]["checks"])
    assert json.loads((folder / "acceptance.json").read_text()) == state["probes"]
    assert not git(repo, "status", "--porcelain")
    book = Continuity(LongMemory(repo, "guarded"), repo, "guarded")
    assert report(book, root=folder / "checkout")["repairs"][0]["valid"]
    assert not report(book)["repairs"][0]["valid"]
    assert not book.knowledge("billing.py")["lessons"]


def test_memory_trust_and_recurring_failure_links(repo):
    book = Continuity(LongMemory(repo, "guarded"), repo, "guarded")
    graph = Decisions(book)
    graph.save("money", "Integer amounts")
    for i in range(3):
        book.record(str(i), dict(status="completed", changed_paths=["billing.py"], write_allowed=True,
                    decision_rules=["money@1 Integer amounts"], model="one", failed_suites=["pytest"],
                    verification=dict(verdict="PASS", checks=[dict(name="pytest", verdict="PASS")]),
                    last_failure=f"AssertionError on line {i}", repair_examples={"billing.py":"remove slice"}))
    data = report(book)
    assert data["clusters"][0]["count"] == 3
    assert data["repairs"][0]["observed"] == 3
    assert data["decisions"][0]["tested_runs"] == 3
    assert data["repairs"][0]["score"] > score("2001-01-01", 1, True)
    graph.save("money", "Updated amounts")
    assert report(book)["decisions"][0]["tested_runs"] == 0
    (repo / "billing.py").write_text("new = 3")
    assert report(book)["repairs"][0]["score"] <= 20
    assert not book.knowledge("billing.py")["lessons"]


def test_semantic_map_and_local_fallback(repo, monkeypatch):
    (repo/"other.py").write_text("def greet(): return 'hi'")
    (repo/"linked.py").symlink_to(repo / "billing.py")
    (repo/".env").write_text("hidden")
    def semantic(settings, query, docs, event, slot):
        assert len(docs) == 2
        return [{"text":next(d for d in docs if "total" in d), "score":0.85}]
    monkeypatch.setattr("modai.core.code_map.semantic_search", semantic)
    results = code_map(repo, "shopping basket", "guarded", Mock())
    assert results["mode"] == "embedding" and results["matches"][0]["path"] == "billing.py"
    monkeypatch.setattr("modai.core.code_map.semantic_search", Mock(side_effect=ValueError("unavailable")))
    local = code_map(repo, "tutar", "guarded", Mock())
    assert local["mode"] == "lexical" and local["matches"][0]["symbol"] == "total"


def test_structural_deduplication_and_bounded_diversification(repo):
    runner = agent(repo, [write(), DONE, write(doc='    """Sum."""\n'), DONE,
                          write("sum(x for x in items)"), DONE])
    runner.accept_target, runner.oracle = "billing.py:total", "sum"
    result = compare(runner, repo, "Fix billing.py", 2)
    assert result["distinct_structures"] == 2
    assert len(result["candidates"]) == 3
    assert result["candidates"][1]["duplicate_of"] == result["candidates"][0]["run"]
    assert "different algorithm" in str(runner.client.chat.call_args_list[-2].kwargs["messages"])
    assert not git(repo, "status", "--porcelain")
    assert structure(repo, ["missing.py"]) == (None, [])


def test_fifo_single_worker_and_preserved_run_id(repo):
    queue = TaskQueue(repo,"guarded",orchestrator.RUNS)
    first = queue.add("Fix billing.py", dict(target="billing.py:total", oracle="sum"))
    second = queue.add("Fix billing.py too", {})
    runner = agent(repo, [write(), DONE])
    with (queue.folder/"worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(ValueError, match="active"):
            queue.drain(runner, 1)
    completed = queue.drain(runner, 1)[0]
    assert completed["id"] == first["id"] and completed["status"] == "completed"
    completed["status"] = "running"
    queue.save(completed)
    restarted = TaskQueue(repo, "guarded", orchestrator.RUNS)
    assert restarted.drain(runner, 1)[0]["run"] == completed["run"]
    assert len(list(orchestrator.RUNS.glob("*/state.json"))) == 1
    assert restarted.skip(second["id"])["status"] == "aborted"
    assert not restarted.drain(runner, 1)


def test_lab_rejects_unsafe_or_wrong_answers_and_resumes(repo):
    assert grade(0, "a+2")
    assert not grade(0, "open('file')")
    assert not grade(0, "100**100")
    path = repo / "results.json"
    runtime = Mock(model="demo")
    answers = ["a+2","b-2","a*2","abs(a-2)","max(b,2)","min(a,2)","b//2","a%2","(a+b)*2","abs(a-b)+2"]
    runtime.generate.return_value = ModelResponse(content=json.dumps({f"t{i}":v for i,v in enumerate(answers)}),
                                                  usage=Usage(11, 25))
    assert run(runtime,path,10)["milestones"]["10"] == 10
    run(runtime,path,10)
    assert runtime.generate.call_count == 1


def test_queue_after_real_keyboard_interrupt(repo):
    queue = TaskQueue(repo, "guarded", orchestrator.RUNS)
    queue.add("Fix billing.py", dict(target="billing.py:total", oracle="sum"))
    runner = agent(repo, [KeyboardInterrupt()])
    with pytest.raises(KeyboardInterrupt):
        queue.drain(runner, 1)
    saved = next(queue.jobs())
    assert saved["status"] == "interrupted" and saved["run"]
    fresh = agent(repo, [write(), DONE])
    jobs = TaskQueue(repo, "guarded", orchestrator.RUNS).drain(fresh, 1)
    assert jobs[0]["status"] == "completed" and jobs[0]["run"] == saved["run"]
    assert Path(jobs[0]["patch"]).is_file()


def test_queue_checks_original_commit(repo):
    queue = TaskQueue(repo, "guarded", orchestrator.RUNS)
    queue.add("Fix billing.py", {})
    git(repo, "-c", "user.name=Demo", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "new")
    with pytest.raises(ValueError, match="HEAD changed"):
        queue.drain(agent(repo, []), 1)


def test_probe_cases_identical_across_candidate_replays(repo):
    runner = agent(repo, [{"message": {"content": '{"inputs":[5,2,-3]}'}}, write(), DONE,
                          write("sum(x for x in items)"), DONE])
    runner.accept_target, runner.oracle, runner.counterexamples = "billing.py:total", "sum", True
    result = compare(runner, repo, "Fix billing.py", 2)
    assert all(row["eligible"] for row in result["candidates"])
    contracts = [f.read_text() for f in orchestrator.RUNS.glob("*/acceptance.json")]
    assert len(contracts) == 2 and contracts[0] == contracts[1]


def test_failure_graph_finds_shared_dependency(repo):
    (repo/"a.py").write_text("import billing")
    (repo/"b.py").write_text("from billing import total")
    memory = Continuity(LongMemory(repo, "guarded"), repo, "guarded")
    for i, name in enumerate(("a.py", "b.py")):
        memory.record(str(i), dict(status="needs_attention", write_allowed=True, changed_paths=[name],
                                  last_failure=f"TypeError in {name}", model="demo",
                                  verification=dict(verdict="FAIL", checks=[])))
    group = report(memory, "TypeError", dependencies=True)["clusters"][0]
    assert group["count"] == 2 and group["shared_dependencies"] == ["billing.py"]


def test_exact_numbered_edit_from_small_model(repo):
    from modai.tools.coding import CodingTools
    from modai.tools.policy import Capabilities, ToolPolicy
    tools = CodingTools(repo, ToolPolicy(Capabilities(write=True)), repo.parent / "logs")
    old = tools.read("billing.py")["content"]
    new = old.replace("items[:2]", "items")
    for bad in (old.replace("1 |", "3 |"), old.replace("[:2]", "[:4]")):
        with pytest.raises(ValueError, match="match exactly"):
            tools.edit("billing.py", [{"old":bad, "new":new}])
    tools.edit("billing.py", [{"old":old, "new":new}])
    assert (repo / "billing.py").read_text() == "def total(items):\n    return sum(items)\n"
    (repo / "billing.py").write_text("x = 1\nx = 1\n")
    with pytest.raises(ValueError, match="match exactly"):
        tools.edit("billing.py", [{"old":"    1 | x = 1", "new":"    1 | x = 2"}])


def test_acceptance_cannot_pass_on_stale_bytecode(repo):
    import os
    import py_compile
    path = repo / "billing.py"
    path.write_text("def total(x): return 1\n")
    stamp = path.stat()
    py_compile.compile(str(path), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
    path.write_text("def total(x): return 2\n")
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    data = compile_contract(repo, "billing.py:total", "total(0) == 1", "guarded")
    assert run_cases(repo, data, "guarded", True).verdict == "FAIL"

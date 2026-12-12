import json
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

import orchestrator
from config import Settings
from modai.core.continuity import Continuity
from modai.core.long_memory import LongMemory
from modai.core.work_plan import task_language, advance, focus, missing_targets, work_plan
from modai.models.capabilities import capabilities
from modai.models.semantic import rank
from modai.orchestration.durable import continuation, git, isolated_copy
from modai.orchestration.scheduler import ResourceSnapshot
from modai.tools.coding import CodingTools
from modai.tools.policy import Capabilities, ToolPolicy


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(orchestrator, "RUNS", tmp_path / "runs")
    workspace = tmp_path / "project"
    workspace.mkdir()
    return workspace


def memory(workspace, profile="guarded"):
    return Continuity(LongMemory(workspace, profile), workspace, profile)


def agent_for(workspace, replies):
    settings = Settings(workspace=str(workspace), model="one", internet_enabled=False, long_memory=True,
                        visual_review=False, stream_output=False, harness_mode="solo")
    client = Mock(spec=["chat"])
    client.chat.side_effect = replies
    agent = orchestrator.Orchestrator(settings, client=client, resource_probe=ResourceSnapshot)
    agent.decompose = True
    return agent


def write(content, name="prices.py"):
    call = {"id": "c", "function": {"name": "write", "arguments": {"path": name, "content": content}}}
    return {"message": {"content": "", "tool_calls": [call]}}


DONE = {"message": {"content": "Verified.", "tool_calls": []}}


def read_state():
    return json.loads(next(orchestrator.RUNS.glob("*/state.json")).read_text())


def test_hierarchy_and_scope(project):
    book = memory(project)
    book.remember("architecture", "No network")
    book.remember("src/billing.py", "Use integer cents")
    book.remember("admin.py", "Separate roles")
    summary = book.knowledge("Fix src/billing.py")
    assert summary["architecture"] == ["No network"]
    assert summary["module"] == ["src/billing.py · Use integer cents"]
    assert not memory(project.parent).knowledge()["module"]
    assert not memory(project, "legacy").knowledge()["module"]
    for scope in ("../elsewhere", ".env", "/tmp/x"):
        with pytest.raises(ValueError):
            book.remember(scope, "No")


def test_same_rejected_edit_only_until_file_or_edits_change(project):
    path = project / "a.py"
    path.write_text("a = 1")
    edits = [{"old": "b = 1", "new": "b = 2"}]
    for message in ("match exactly", "Repeated failed"):
        tools = CodingTools(project, ToolPolicy(Capabilities(write=True)), project.parent / "logs")
        tools.experience = memory(project)
        with pytest.raises(ValueError, match=message):
            tools.edit("a.py", edits)
    assert tools.experience.knowledge()["failures"]
    tools.edit("a.py", [{"old": "a", "new": "b"}])
    tools.edit("a.py", edits)
    assert path.read_text() == "b = 2"


def test_plan_tracks_targets_without_forcing_unnecessary_changes(project):
    plan = work_plan("Fix app.py. Keep config.py unchanged. Yeni b.py dosyasını oluştur.", project, True)
    assert len(plan) == 4
    advance(plan, ["app.py"])
    assert "b.py" in focus(plan) and plan[1]["status"] == "changed"
    assert missing_targets(plan, ["app.py"]) == ["b.py"]
    advance(plan, ["b.py"], verdict="PASS")
    assert plan[1]["status"] == "unconfirmed" and plan[-1]["status"] == "passed"
    assert len(work_plan("Create a.py", project, False)) == 2
    assert len(work_plan("Create " + " ".join(f"a{i}.py" for i in range(30)), project, True)) == 14


def test_missing_explicit_target_fails_gate(project):
    agent = agent_for(project, [write("x=1"), DONE, DONE, DONE, DONE, DONE])
    agent.run_task("Create prices.py and receipt.py", write_allowed=True)
    state = read_state()
    assert state["status"] != "completed"
    assert any(c["name"] == "work_plan" and c["verdict"] == "FAIL" for c in state["verification"]["checks"])


def test_tested_fix_is_recalled_in_next_session(project):
    (project / "test_prices.py").write_text("import prices\ndef test_price():\n    assert prices.amount == 45\n")
    repair = {"id": "e", "function": {"name": "edit", "arguments": {
        "path": "prices.py", "edits": [{"old": "12", "new": "45"}]}}}
    agent = agent_for(project, [write("amount = 12\n"), DONE,
                                {"message": {"content": "", "tool_calls": [repair]}}, DONE])
    agent.run_task("Fix prices.py", write_allowed=True)
    state = read_state()
    assert state["status"] == "completed"
    assert state["work_plan"][-1]["status"] == "passed"
    knowledge = memory(project).knowledge("prices.py")
    assert "amount = 45" in knowledge["lessons"][0]
    assert next(iter(knowledge["daily"].values()))["tested"] == 1
    stats = capabilities(project, orchestrator.RUNS)
    assert stats[0]["passed"] == stats[0]["attempts"] == 1
    assert stats[0]["language"] == "python"
    assert task_language("Fix index.tsx") == "typescript"
    state["verification"]["checks"] = [{"name": "npm test", "verdict": "PASS"}]
    memory(project).record("second", state)
    assert len(memory(project).knowledge()["lessons"]) == 1
    other = agent_for(project, [DONE])
    other.run_task("Explain prices.py", write_allowed=False)
    assert "lessons" in str(other.client.chat.call_args.kwargs["messages"])


def test_semantic_ranking_reorders_batch_and_rejects_invalid_vectors():
    client = Mock()
    response = client.http.post.return_value
    response.json.return_value = {"data": [
        {"index": 2, "embedding": [4, 0]}, {"index": 0, "embedding": [1, 0]},
        {"index": 1, "embedding": [0, 1]}]}
    assert rank(client, "local", "time", ["x", "timeout"])[0] == {"text": "timeout", "score": 1.0}
    response.json.return_value["data"][0]["embedding"] = [0, 0]
    with pytest.raises(ValueError):
        rank(client, "local", "time", ["x", "timeout"])


def init(project):
    git(project, "init", "-q")
    (project / ".gitignore").write_text("private.log\n")
    (project / "private.log").write_text("ignored")
    (project / "prices.py").write_text("v=1\n")
    git(project, "add", ".")
    git(project, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "initial")


def test_git_isolation_preserves_source_and_exports_applicable_patch(project):
    init(project)
    agent = agent_for(project, [write("v=2\n"), write("ok", "doc.md"), DONE])
    agent.isolate = True
    agent.run_task("Fix prices.py. Create doc.md.", write_allowed=True)
    state = read_state()
    assert state["status"] == "completed"
    assert orchestrator.get_workspace() == project
    assert not git(project, "status", "--porcelain")
    checkout = isolated_copy(project, Path(state["checkout"]).parent, state)
    assert not (checkout / "private.log").exists()
    assert (checkout / "prices.py").read_text() == "v=2\n"
    assert (project / "prices.py").read_text() == "v=1\n"
    assert "doc.md" in Path(state["patch"]).read_text()
    git(project, "apply", "--check", state["patch"])
    (project / "untracked").touch()
    with pytest.raises(ValueError, match="clean Git"):
        isolated_copy(project, project.parent / "other", {})


def test_progress_retries_are_bounded_by_time_budget_and_new_content(project):
    path = project / "file"
    path.write_text("1")
    state = dict(cycles_left=2, status="needs_attention", changed_paths=["file"], metrics={"handoff_reason": "turn_limit"})
    deadline = time.monotonic() + 100
    assert continuation(state, project, deadline) == "progress"
    assert not continuation(state, project, deadline)
    path.write_text("2")
    assert continuation(state, project, deadline) == "progress"
    path.write_text("1")
    assert not continuation(state, project, deadline)
    state.update(status="paused", final="measured free memory 5% below 12%")
    assert continuation(state, project, deadline) == "pressure"
    assert not continuation(state, project, time.monotonic() - 1)
    state["cycles_left"] = 0
    assert not continuation(state, project, deadline)


def test_autonomous_restarts_only_after_progress(project):
    agent = agent_for(project, [write("total=3\n"), DONE])
    agent.settings.harness_max_turns = 1
    agent.autonomous = 2
    agent.run_task("Fix prices.py", write_allowed=True)
    state = read_state()
    assert state["cycles_used"] == 1 and state["cycles_left"] == 1
    assert state["status"] == "completed" and state["offline"]
    assert state["work_plan"][-1]["status"] == "passed"


def test_archived_module_beats_more_recent_unrelated_notes(project):
    book = memory(project)
    book.remember("a.py", "Assert integer amounts")
    for i in range(205):
        book.remember(f"folder/b{i}.py", "Fallback")
    assert book.knowledge("Fix a.py")["module"] == ["a.py · Assert integer amounts"]


def test_non_file_objectives_are_kept_visible(project):
    plan = work_plan("Döviz desteğini ekle. Ardından yeni testleri yaz.", project, True)
    assert len(plan) == 4
    advance(plan, ["prices.py"])
    assert "testleri yaz" in focus(plan)
    assert plan[1]["status"] == "unconfirmed"


def test_automatic_choice_prefers_same_language_evidence(project, monkeypatch):
    agent = agent_for(project, [])
    agent.settings.auto_model = True
    monkeypatch.setattr(agent, "model_names", lambda: ["one", "two"])
    for model in ("one", "two"):
        for i in range(9):
            py = i < 2
            passed = py == (model == "two")
            verdict = "PASS" if passed else "FAIL"
            state = dict(model=model, workspace=str(project), engine="coding-harness",
                         status="completed" if passed else "needs_attention", write_allowed=True,
                         model_plan={"category": "repair"}, changed_paths=["a.py" if py else "a.ts"],
                         verification={"verdict": verdict, "checks": [{"name": "pytest", "verdict": verdict}]})
            folder = orchestrator.RUNS / f"{model}-{i}"
            folder.mkdir(parents=True)
            (folder / "state.json").write_text(json.dumps(state))
    assert agent._model_plan("Fix a.py", True)["primary"] == "two"
    assert agent._model_plan("Fix a.ts", True)["primary"] == "one"


def test_semantic_failure_keeps_local_memory(project, monkeypatch, capsys):
    memory(project).remember("architecture", "Keep integer cents")
    monkeypatch.setattr(orchestrator, "semantic_search", Mock(side_effect=RuntimeError("model unavailable")))
    assert orchestrator.main(["--workspace", str(project), "--semantic", "--knowledge", "cents"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["architecture"] == ["Keep integer cents"]
    assert "unavailable" in summary["semantic_warning"]

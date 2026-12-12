import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import orchestrator
from config import Settings
from modai.core.checkpoints import Checkpoints
from modai.core.context import estimated_tokens
from modai.core.graph import project_graph
from modai.core.harness import CodingHarness
from modai.core.long_memory import LongMemory
from modai.core.project_history import outcomes
from modai.core.session import SessionStore
from modai.models.fake import ScriptedRuntime
from modai.models.residency import ModelSlot
from modai.models.scores import ranked_models, save_score
from modai.orchestration.scheduler import InferencePaused, LocalInferenceScheduler, ResourceSnapshot
from modai.models.base import ModelResponse
from modai.tools.coding import CodingTools
from modai.tools.policy import Capabilities, ToolPolicy
from modai.ui.live import observe


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(orchestrator, "RUNS", tmp_path / "runs")
    monkeypatch.setattr("modai.models.residency.shutil.which", lambda _: "/usr/bin/lms")
    root = tmp_path / "workspace"
    root.mkdir()
    return root


def test_dynamic_model_switch_releases_only_owned_instances(home):
    slot = ModelSlot("http://localhost:1234", 60, Mock())
    commands = []
    client = Mock()
    client.show.return_value = {"loaded": True}
    def run(*args):
        commands.append(args)
        if args[0] == "load":
            client.list.return_value = {"models": [
                {"model": "lmstudio:" + args[3], "loaded": True},
                {"model": "lmstudio:b" if args[1] == "a" else "lmstudio:a", "loaded": False}]}
    slot._run = run
    client.list.return_value = {"models": [{"model": "lmstudio:a", "loaded": False}]}
    slot.activate(client, "lmstudio:a", 6144)
    slot.activate(client, "lmstudio:a", 6144)
    assert client.instance.startswith("lmstudio:modai-")
    slot.activate(client, "lmstudio:b", 6144)
    slot.activate(client, "lmstudio:a", 6144)
    slot.close()
    assert [c[0] for c in commands] == ["load", "unload"] * 3
    assert commands[0][4:8] == ("-c", "6144", "--parallel", "1")
    assert commands[1][1] == commands[0][3]
    client.list.return_value = {"models": [{"model": "lmstudio:existing", "loaded": True}]}
    slot.activate(client, "lmstudio:existing", 6144)
    with pytest.raises(InferencePaused):
        slot.activate(client, "lmstudio:b", 6144)
    slot.close()
    assert len(commands) == 6


def test_dynamic_pressure_retry_and_lock(home, monkeypatch):
    a = ModelSlot("http://localhost:1234", 60, Mock())
    b = ModelSlot("http://localhost:1234", 60, Mock())
    client = Mock()
    client.list.return_value = {"models": [{"model": "lmstudio:a", "loaded": True}]}
    a.activate(client, "lmstudio:a", 8192)
    with pytest.raises(InferencePaused, match="Another"):
        b.activate(client, "lmstudio:a", 8192)
    a.close()
    probe = Mock(side_effect=[ResourceSnapshot(free_percent=5), ResourceSnapshot(free_percent=55)])
    runtime = ScriptedRuntime([ModelResponse(content="ok")])
    scheduler = LocalInferenceScheduler(runtime, prepare=Mock(), probe=probe)
    monkeypatch.setattr(scheduler._condition, "wait_for", Mock())
    assert scheduler.generate([], []).content == "ok"
    assert probe.call_count == 2 and len(runtime.requests) == 1


def test_rollback_preserves_bytes_mode_and_verified_changes(home):
    path = home / "src.py"
    path.write_bytes(b"# initial\r\n")
    path.chmod(0o755)
    folder = home.parent / "run"
    tools = CodingTools(home, ToolPolicy(Capabilities(write=True)), folder / "logs")
    tools.checkpoints = Checkpoints(home, folder, "guarded")
    tools.write("src.py", "# passed\n")
    tools.checkpoints.verified(tools.mutated_paths)
    tools.edit("src.py", [{"old": "passed", "new": "broken"}])
    tools.append("src.py", "# broken again\n")
    tools.write("new.py", "# temporary\n")
    resumed = Checkpoints(home, folder, "guarded")
    assert resumed.restore() == ["src.py", "new.py"]
    assert not (home / "new.py").exists()
    assert path.read_bytes() == b"# passed\n" and path.stat().st_mode & 0o777 == 0o755


def test_rollback_refuses_external_change_before_any_restore(home):
    tools = CodingTools(home, ToolPolicy(Capabilities(write=True)), home / ".run/logs")
    journal = tools.checkpoints = Checkpoints(home, home / ".run", "guarded")
    tools.write("first", "generated")
    tools.write("second", "generated")
    (home / "second").write_text("user")
    with pytest.raises(ValueError, match="external"):
        journal.restore()
    assert (home / "first").read_text() == "generated"
    assert (home / "second").read_text() == "user"


def test_rollback_after_exhausted_verification_only(home):
    src = home / "total.py"
    src.write_bytes(b"def total(): return 1\r\n")
    client = Mock(spec=["chat"])
    client.chat.side_effect = [
        {"message": {"content": "", "tool_calls": [{"id": "t", "function": {
            "name": "write", "arguments": {"path": "total.py", "content": "def broken("}}}]}},
        {"message": {"content": "Done"}}]
    agent = orchestrator.Orchestrator(Settings(model="mock", workspace=str(home), stream_output=False,
        repair_rounds=0, internet_enabled=False, auto_rollback=True, long_memory=True), client=client)
    answer = agent.run_task("Fix total.py", write_allowed=True)
    assert "ROLLBACK" in answer
    state = json.loads(next((home.parent / "runs").glob("*/state.json")).read_text())
    assert state["status"] == "needs_attention"
    assert state["rollback"]["failed_checks"]["verdict"] == "FAIL"
    assert state["verification"]["verdict"] == "MISSING" and state["changed_paths"] == []
    assert src.read_bytes() == b"def total(): return 1\r\n"


def test_graph_python_js_reverse_edges_and_exclusions(home):
    (home / "lib.py").write_text("def calculate_tax(): pass")
    (home / "use.py").write_text("from lib import calculate_tax")
    (home / "view.tsx").write_text("import {sum} from './price'")
    (home / "price.ts").write_text("export const sum = () => 3")
    (home / "alias.py").symlink_to(home / "use.py")
    (home / "node_modules").mkdir()
    (home / "node_modules" / "dependency.js").touch()
    assert project_graph(home, "calculate_tax")["matches"][0]["used_by"] == ["use.py"]
    assert project_graph(home, "price.ts")["matches"][0]["used_by"] == ["view.tsx"]
    assert project_graph(home, "")["files"] == 4


def test_project_results_beat_old_benchmark_and_ignore_cloud_and_unverified(home):
    runs = home.parent / "runs"
    for i, (name, status) in enumerate([("a", "needs_attention"), ("a", "needs_attention"),
                                        ("b", "completed"), ("b", "completed"), ("c", "completed")]):
        run = runs / str(i)
        run.mkdir(parents=True)
        state = {"model": name, "engine": "coding-harness", "workspace": str(home.resolve()),
                 "status": status, "write_allowed": True, "model_plan": {"category": "repair"},
                 "cloud_allowed": name == "c", "verification": {
                     "verdict": "PASS" if status == "completed" else "FAIL", "checks": [{"name": "pytest"}]}}
        (run / "state.json").write_text(json.dumps(state))
    save_score("repair", dict(model="a", passed=1, attempts=1, median_wall_seconds=1, median_local_tokens=10))
    project = outcomes(home, runs, "repair")
    assert project == {"a": [False, False], "b": [True, True]}
    assert ranked_models(["a", "b", "c"], "repair", project) == ["b", "a"]
    assert not outcomes(home, runs, "multi")


def test_million_token_estimate_retrieval_is_incremental_bounded_and_scoped(home):
    first = SessionStore(home.parent / "first")
    first.append_message({"role": "user", "content": "VATPolicy uses basis points. api_key=secretvalue"})
    with first.path.open("a") as f:
        for i in range(1024):
            text = f"module{i} " + ("ordinary unrelated code text " * 140)
            f.write(json.dumps({"type": "message", "message": {"role": "tool", "content": text}}) + "\n")
    archive = LongMemory(home, "guarded")
    archive.sync(first.run_dir)
    assert archive.stats()["estimated_tokens"] > 1_000_000
    assert not archive.search("VATPolicy")
    assert "secretvalue" not in str(archive.search("VATPolicy", "first"))
    archive.sync(first.run_dir, verified=True)
    before = archive.stats()
    archive.sync(first.run_dir, verified=True)
    assert archive.stats() == before
    assert not LongMemory(home.parent, "guarded").search("VATPolicy")
    assert not LongMemory(home, "strict").search("VATPolicy")
    harness = CodingHarness(workspace=home, run_dir=home.parent / "next",
                            runtime=ScriptedRuntime([]), task="Implement VATPolicy", context_size=8192)
    harness.archive = archive
    harness._messages = harness._initial_messages()
    harness._recall()
    prompt = harness._prompt([])
    assert "basis points" in str(prompt)
    assert "secretvalue" not in str(prompt)
    assert estimated_tokens(prompt) <= 8192 - 2048


def test_live_panel_includes_only_selected_workspace(home, capsys):
    runs = home.parent / "runs"
    for name, path in (("a", home), ("b", home.parent)):
        folder = runs / name
        folder.mkdir(parents=True)
        (folder / "state.json").write_text(json.dumps({
            "engine": "coding-harness", "status": "completed", "workspace": str(path),
            "model": name, "activity": {"turn": 3}, "changed_paths": [name + ".py"]}))
    observe(home, runs, "")
    output = capsys.readouterr().out
    assert "turn 3" in output and "a.py" in output and "b.py" not in output
    with pytest.raises(ValueError):
        observe(home, runs, "b")


def test_compaction_retrieves_deleted_history_and_limits_search_budget(home):
    harness = CodingHarness(workspace=home, run_dir=home.parent / "task",
                            runtime=ScriptedRuntime([]), task="Find vatdecision", context_size=6144)
    harness.archive = LongMemory(home, "guarded")
    harness._messages = harness._initial_messages()
    for content in ["vatdecision persisted as 7 percent"] + ["unused data " * 500] * 22:
        item = {"role": "assistant", "content": content}
        harness.session.append_message(item)
        harness._messages.append(item)
    harness.compact(400)
    assert "7 percent" not in str(harness._messages)
    assert "7 percent" in str(harness._prompt([]))
    assert estimated_tokens(harness._prompt([])) + 400 < 6144


def test_dynamic_loading_rejects_incompatible_model_before_writes(home):
    agent = orchestrator.Orchestrator(Settings(workspace=str(home), model="ollama", dynamic_load=True),
                                      client=Mock(spec=["chat"]))
    with pytest.raises(ValueError, match="LM Studio"):
        agent.run_task("Build note.md")
    assert not (home / "note.md").exists()


def test_auto_rollback_keeps_paused_work(home):
    agent = orchestrator.Orchestrator(Settings(workspace=str(home), model="test", auto_rollback=True),
                                      client=Mock(spec=["chat"]))
    folder = home.parent / "run"
    folder.mkdir()
    state = {"model": "test", "status": "paused", "verification": {"verdict": "FAIL"},
             "write_allowed": True, "auto_rollback": True}
    agent._execute_attempt = Mock(return_value="paused")
    agent._rollback_failed = Mock()
    assert agent._execute_harness(folder, state, False) == "paused"
    agent._rollback_failed.assert_not_called()

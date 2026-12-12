import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import orchestrator
from config import Settings
from modai.core.context import ContextManager
from modai.core.harness import CodingHarness
from modai.core.project_history import decisions, performance, project_memory
from modai.models.base import ModelResponse
from modai.models.scores import ranked_models, save_score, task_category
from modai.orchestration.scheduler import LocalInferenceScheduler, ResourceSnapshot
from modai.quality.project import CheckResult, ProjectVerifier, VerificationReport, project_snapshot


def test_task_selection_prefers_success_then_samples_then_speed(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for model, passed, attempts, duration in (
            ("fast", 2, 4, 1), ("single", 1, 1, 1), ("best", 3, 3, 5), ("slow", 3, 3, 9)):
        save_score("multi", dict(model=model, passed=passed, attempts=attempts,
                                 median_wall_seconds=duration, median_local_tokens=100))
    assert task_category("Fix a.py and b.py") == "multi"
    assert task_category("Geriye uyumlu olacak şekilde hatayı düzelt") == "compat"
    assert task_category("Hata düzelt") == "repair"
    assert task_category("Explain this") == "other"
    assert ranked_models(["fast", "best", "slow", "single", "new"], "multi") == [
        "best", "slow", "single", "fast"]
    assert not ranked_models(["best"], "repair")


def test_quality_detects_shadowed_stubs_and_syntax_but_skips_overloads(tmp_path):
    target = tmp_path / "receipt.py"
    target.write_text("import os\ndef render(): pass\ndef render(): return 5\n")
    verifier = ProjectVerifier(tmp_path, "Fix receipt.py", lambda *_: {})
    result = verifier.verify(["receipt.py"])
    assert result.verdict == "FAIL"
    assert "duplicate def render" in str(result.errors)
    assert "unused import os" in str(result.as_dict())
    target.write_text("from typing import overload\n@overload\ndef render(a:int): ...\n"
                      "def render(a): return a\n")
    assert verifier.verify(["receipt.py"]).verdict == "PASS"
    target.write_text("def broken(")
    assert verifier.verify(["receipt.py"]).verdict == "FAIL"


def test_history_is_local_and_uses_only_verified_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    workspace = tmp_path / "project"
    workspace.mkdir()
    runs = tmp_path / "runs"
    decisions(workspace, "Use src/ for services")
    decisions(workspace, "api_key=private")
    (workspace / "package.json").write_text('{"dependencies":{"react":"internal_url"}}')
    assert not decisions(tmp_path)
    for i, (key, status, verdict, name) in enumerate([
            (workspace, "completed", "PASS", "a.py"),
            (tmp_path, "completed", "PASS", "b.py"),
            (workspace, "needs_attention", "PASS", "c.py"),
            (workspace, "completed", "FAIL", "d.py")]):
        path = runs / str(i)
        path.mkdir(parents=True)
        (path / "state.json").write_text(json.dumps(dict(
            workspace=str(key.resolve()), engine="coding-harness", status=status, model="a",
            verification=dict(verdict=verdict), changed_paths=[name, ".env"],
            elapsed_seconds=i+1, usage=dict(local_tokens=10))))
    text = project_memory(workspace, runs, "guarded")
    assert "react" in text and "Use src/" in text and "a.py" in text
    assert all(value not in text for value in ("b.py", "c.py", "d.py", "private", "internal_url", ".env"))
    lines = performance(workspace, runs, ResourceSnapshot(2**30, 42), "en")
    assert "1/3 · 3.0 s · 30" in lines[1] and "42%" in lines[-1]


def test_compaction_keeps_objective_criteria_and_current_failure(tmp_path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / ".env").touch()
    (tmp_path / "aaa.txt").touch()
    (tmp_path / "zzz.py").touch()
    assert project_snapshot(tmp_path, limit=1, task="repair zzz.py").splitlines()[0] == "zzz.py"
    assert ".env" not in project_snapshot(tmp_path)
    messages = [{"role": "user", "content": text} for text in (
        "ACCEPTANCE CHECKLIST", "OBJECTIVE\nfix it\n\nCURRENT PROJECT TREE\nstale\n\nPROJECT CHECKS",
        "STEERING UPDATE\nKeep API", '{"mode": "REPAIR", "errors": ["boom"]}')]
    messages += [{"role": "assistant", "content": "x" * 1000}] * 20
    compact = str(ContextManager(1000, 200).compact(messages))
    assert "stale" not in compact
    assert all(key in compact for key in ("CHECKLIST", "fix it", "Keep API", "boom", "PROJECT CHECKS"))


def raw(text="", call=None):
    calls = [{"id": "c", "function": {"name": "write", "arguments": call}}] if call else []
    return {"message": {"content": text, "tool_calls": calls}, "prompt_eval_count": 4, "eval_count": 3}


def agent_for(tmp_path, monkeypatch, replies, **options):
    monkeypatch.setattr(orchestrator, "RUNS", tmp_path / "runs")
    folder = tmp_path / "project"
    folder.mkdir()
    settings = Settings(workspace=str(folder), model="one", internet_enabled=False,
                        visual_review=False, stream_output=False, **options)
    client = Mock(spec=["chat"])
    client.chat.side_effect = replies
    agent = orchestrator.Orchestrator(settings, client=client, resource_probe=ResourceSnapshot)
    monkeypatch.setattr(agent, "model_names", lambda: ["one", "two", "three"])
    return agent, client


def state_for(tmp_path):
    return json.loads(next((tmp_path / "runs").glob("*/state.json")).read_text())


def test_fallback_preserves_files_context_usage_and_model_preference(tmp_path, monkeypatch):
    agent, client = agent_for(tmp_path, monkeypatch, [
        raw(call={"path": "note.md", "content": "done"}), raw(), raw(), raw("Verified")],
        fallback_model="two")
    agent.run_task("Build note.md", write_allowed=True)
    state = state_for(tmp_path)
    assert state["status"] == "completed"
    assert state["model"] == "two" and state["model_plan"]["reason"] == "empty_replies"
    assert state["usage"]["local_tokens"] == 28 and state["changed_paths"] == ["note.md"]
    assert agent.settings.model == "one"
    assert client.chat.call_args.kwargs["model"] == "two"
    assert "CHECKPOINT" in str(client.chat.call_args.kwargs["messages"])


def test_fallback_is_bounded(tmp_path, monkeypatch):
    agent, client = agent_for(tmp_path, monkeypatch, [raw()] * 4, fallback_model="two")
    agent.run_task("Build note.md", write_allowed=True)
    assert state_for(tmp_path)["status"] == "needs_attention"
    assert [c.kwargs["model"] for c in client.chat.call_args_list] == ["one", "one", "two", "two"]


def test_independent_review_uses_only_other_model_without_tools(tmp_path, monkeypatch):
    agent, client = agent_for(tmp_path, monkeypatch, [
        raw("Local requirement: note.md"), raw(call={"path": "note.md", "content": "ready"}),
        raw("Done")], review_model="two")
    reviewer = Mock(spec=["chat", "_client"])
    reviewer.chat.return_value = raw(json.dumps(dict(
        reviewed_files=["note.md"], summary="Reviewed note and checks.", findings=[])))
    monkeypatch.setattr(orchestrator, "local_client", lambda *_: reviewer)
    agent.run_task("Build note.md", write_allowed=True)
    assert state_for(tmp_path)["status"] == "completed"
    assert client.chat.call_count == 3
    request = reviewer.chat.call_args.kwargs
    assert request["model"] == "two" and not request["tools"] and "ready" in str(request["messages"])
    reviewer._client.close.assert_called_once()
    agent.settings.review_model = "one"
    with pytest.raises(ValueError, match="different"):
        agent.run_task("Build note.md", write_allowed=True)


def test_visual_review_tracks_rendered_content_and_forgets_stale_pass(tmp_path):
    runtime = Mock(provider="local", model="vision", supports_native_tools=True)
    runtime.client.show.return_value = {"capabilities": ["vision"]}
    runtime.generate.side_effect = [
        ModelResponse(content='{"verdict":"FAIL","blocking_changes":["Move button"]}'),
        ModelResponse(content='{"verdict":"PASS","blocking_changes":[]}')]
    harness = CodingHarness(runtime=LocalInferenceScheduler(runtime, probe=ResourceSnapshot),
                            workspace=tmp_path, run_dir=tmp_path / ".run", task="Edit page",
                            visual_review_enabled=True)
    harness.verifier.verify = lambda _: VerificationReport("PASS", [CheckResult("browser_quality", "PASS")], 1, [])
    folder = tmp_path / ".modai/browser"
    folder.mkdir(parents=True)
    (folder / "mobile.png").write_bytes(b"mobile")
    desktop = folder / "desktop.png"
    desktop.write_bytes(b"before")
    report = harness._verify()
    assert report.verdict == "FAIL" and "Move button" in harness._build_repair_context(report)
    assert harness._verify().verdict == "FAIL"
    desktop.write_bytes(b"after")
    assert harness._verify().checks[-1].verdict == "PASS"
    desktop.write_bytes(b"new")
    assert harness._verify().checks[-1].verdict == "UNAVAILABLE"
    assert runtime.generate.call_count == 2


def test_auto_select_and_backup_are_scoped_to_workspace_task(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for name, duration in [("two", 2), ("three", 1)]:
        save_score("repair", dict(model=name, passed=2, attempts=2,
                                  median_wall_seconds=duration, median_local_tokens=100))
    agent, client = agent_for(tmp_path, monkeypatch, [
        raw(call={"path": "note.md", "content": "ready"}), raw("Done")], auto_model=True)
    agent.run_task("Fix note.md", write_allowed=True)
    state = state_for(tmp_path)
    assert state["model_plan"]["fallback"] == "two"
    assert state["model"] == "three" and client.chat.call_args.kwargs["model"] == "three"
    assert agent.settings.model == "one"
    assert agent._model_plan("Explain this file", False)["primary"] == "one"


def test_no_handoff_when_project_commands_need_permission(tmp_path, monkeypatch):
    agent, client = agent_for(tmp_path, monkeypatch, [
        raw("Local requirements"), raw(call={"path": "note.md", "content": "ready"}), raw("Done")],
        harness_mode="orchestra", fallback_model="two", repair_rounds=0)
    (tmp_path / "project" / "test_ok.py").write_text("def test_ok(): pass\n")
    agent.run_task("Build note.md", write_allowed=True)
    state = state_for(tmp_path)
    assert state["status"] == "needs_attention"
    assert not state["model_plan"]["switched"]
    assert client.chat.call_count == 3


def test_visual_request_uses_schema_and_counts_unavailable_response(tmp_path):
    from modai.quality.visual import review
    from modai.models.ollama import OllamaRuntime
    folder = tmp_path / ".modai/browser"
    folder.mkdir(parents=True)
    for name in ("mobile", "desktop"):
        (folder / (name + ".png")).write_bytes(b"abc")
    client = Mock(spec=["show", "chat"])
    client.show.return_value = {"capabilities": ["vision"]}
    client.chat.return_value = raw('{"verdict":"PASS", "blocking_changes":[')
    verdict, response = review(OllamaRuntime(client, "vision"), tmp_path, "Check page")
    assert verdict["verdict"] == "UNAVAILABLE" and response.usage.output_tokens == 3
    request = client.chat.call_args.kwargs
    assert "blocking_changes" in request["format"]["required"]
    assert not request["stream"] and not request["tools"]
    assert len(request["messages"][-1]["images"]) == 2

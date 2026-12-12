import json

import httpx
import pytest

from config import Settings
from modai.models.lmstudio import LMStudioClient, LMStudioError
from modai.models.ollama import OllamaRuntime
from orchestrator import Orchestrator


def client_for(handler):
    return LMStudioClient("http://127.0.0.1:1234", 5, transport=httpx.MockTransport(handler))


def test_loaded_instance_ids_and_downloaded_llms():
    catalog = [
        {"key": "disk", "type": "llm", "loaded_instances": []},
        {"key": "embed", "type": "embedding", "loaded_instances": []},
        {"key": "gemma", "type": "llm", "capabilities": {"trained_for_tool_use": True},
         "loaded_instances": [{"id": "custom", "config": {"context_length": 4096}}]},
    ]
    def handler(request):
        assert request.url.path == "/api/v1/models"
        return httpx.Response(200, json={"models": catalog})
    client = client_for(handler)
    rows = client.list()["models"]
    assert [r["model"] for r in rows] == ["lmstudio:custom", "lmstudio:disk"]
    assert client.show("lmstudio:custom") == {
        "model": "lmstudio:custom", "context": 4096, "loaded": True, "capabilities": ["tools"]}
    assert rows[1]["loaded"] is False


def test_stream_tools_followup_and_usage():
    def handler(request):
        payload = json.loads(request.content)
        assert request.url.path == "/v1/chat/completions"
        assert payload["model"] == "alias"
        if not payload["stream"]:
            call = payload["messages"][-2]["tool_calls"][0]
            assert json.loads(call["function"]["arguments"]) == {"path": "x"}
            assert call["id"] == payload["messages"][-1]["tool_call_id"] == "call_1"
            assert payload["response_format"]["json_schema"]["schema"] == {"type": "object"}
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})
        chunks = [
            {"choices": [{"delta": {"content": "Reading"}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1",
                "function": {"name": "read", "arguments": '{"path":'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"x"}'}}]},
                          "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 4}},
        ]
        return httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n")
    runtime = OllamaRuntime(client_for(handler), "lmstudio:alias")
    chunks = []
    result = runtime.generate([], [], on_text=chunks.append)
    call, = result.tool_calls
    assert (call.name, call.arguments, result.usage.total_tokens, chunks) == ("read", {"path": "x"}, 14, ["Reading"])
    history = [{"role": "assistant", "tool_calls": [{"id": call.id, "function": {
        "name": call.name, "arguments": call.arguments}}]},
        {"role": "tool", "name": "read", "tool_call_id": call.id, "content": "ok"}]
    assert runtime.generate(history, [], stream_override=False, response_format={"type": "object"}).content == "{}"


def test_partial_stream_never_delivers_a_tool():
    chunk = {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "id", "function": {
        "name": "write", "arguments": '{"path":"x","content":"x"}'}}]}}]}
    client = client_for(lambda _: httpx.Response(200, text=f"data: {json.dumps(chunk)}\n"))
    chunks = client.chat(model="lmstudio:one", messages=[], options={}, stream=True)
    with pytest.raises(LMStudioError):
        next(chunks)


def test_catalog_works_when_ollama_is_offline_and_session_switches(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(200, json={"models": [{"type": "llm", "key": "local", "loaded_instances": []}]})
    agent = Orchestrator(Settings(workspace=str(tmp_path)))
    def factory(settings, name, **kwargs):
        if name.startswith("lmstudio:"):
            return client_for(handler)
        raise ConnectionError("Ollama offline")
    monkeypatch.setattr("orchestrator.local_client", factory)
    monkeypatch.setattr("orchestrator.ollama_client", lambda *args, **kwargs: factory(None, ""))
    monkeypatch.setattr("orchestrator.LMStudioClient", lambda *args, **kwargs: client_for(handler))
    assert agent.model_names() == ["lmstudio:local"]
    agent.native_tools = False
    agent.select_model("lmstudio:local")
    assert agent._harness_runtime().client is agent.client
    assert agent.settings.model == "lmstudio:local" and agent.native_tools


def test_only_loopback_lmstudio_endpoint_allowed():
    with pytest.raises(ValueError, match="lmstudio_host"):
        Settings(lmstudio_host="https://other.example").validate()


def test_legacy_truncation_refuses_complete_looking_write(tmp_path):
    class ShortReply:
        def chat(self, **kwargs):
            return {"message": {"tool_calls": [{"function": {"name": "write_file",
                "arguments": {"path": "bad.py", "content": "x"}}}]}, "done_reason": "length"}
    agent = Orchestrator(Settings(workspace=str(tmp_path)), client=ShortReply())
    with pytest.raises(RuntimeError, match="truncated"):
        agent.chat_agent("coder", "Create bad.py")
    assert not (tmp_path / "bad.py").exists()


def test_save_selection_preserves_existing_settings(monkeypatch, tmp_path):
    from config import load_settings
    from orchestrator import save_model_settings
    path = tmp_path / "config.json"
    path.write_text('{"model": "old", "temperature": 0.6}')
    monkeypatch.setattr("orchestrator.DEFAULT_CONFIG", path)
    save_model_settings({"model": "lmstudio:alias"})
    settings = load_settings(path)
    assert (settings.model, settings.temperature) == ("lmstudio:alias", 0.6)


@pytest.mark.parametrize(("detail", "retryable"), [
    ("Engine protocol predict request failed: fetch failed", True),
    ("Invalid tool schema", False),
])
def test_in_stream_engine_errors_preserve_retry_classification(detail, retryable):
    from modai.core.harness import CodingHarness
    event = json.dumps({"error": {"message": detail}})
    client = client_for(lambda _: httpx.Response(200, text=f"data: {event}\n\n"))
    with pytest.raises(LMStudioError) as caught:
        list(client.chat(model="lmstudio:test", messages=[], options={}, stream=True))
    assert CodingHarness._transient_model_error(caught.value) is retryable

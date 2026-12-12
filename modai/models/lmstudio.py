"""LM Studio's local model catalog and OpenAI-compatible chat transport."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

import httpx

from modai.security import redact


PREFIX = "lmstudio:"


class LMStudioError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, *, retryable: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


def _check(response: httpx.Response) -> None:
    if response.is_success:
        return
    if response.status_code in (401, 403):
        detail = "LM_API_TOKEN erişim anahtarını kontrol edin."
    else:
        try:
            error = response.json().get("error", "")
            detail = error.get("message", "") if isinstance(error, dict) else str(error)
            detail = str(detail)
        except (ValueError, AttributeError):
            detail = ""
    raise LMStudioError(f"LM Studio HTTP {response.status_code}: {redact(detail)[:400]}", response.status_code)


def _messages(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    pending: list[tuple[str, str]] = []
    for message in history:
        role = message["role"]
        row = {"role": role, "content": message.get("content") or ""}
        if message.get("images"):
            parts = [{"type": "text", "text": row["content"]}]
            for image in message["images"]:
                data = base64.b64encode(Path(image).read_bytes()).decode("ascii")
                parts.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}})
            row["content"] = parts
        if role == "assistant":
            pending.clear()
            for call in message.get("tool_calls", []):
                fn = call["function"]
                args = fn["arguments"]
                call_id = call.get("id") or uuid4().hex
                pending.append((fn["name"], call_id))
                row.setdefault("tool_calls", []).append({
                    "type": "function", "id": call_id, "function": {
                        "name": fn["name"], "arguments": args if isinstance(args, str) else json.dumps(args),
                    },
                })
        if role == "tool":
            call_id = message.get("tool_call_id")
            name = message.get("name") or message.get("tool_name")
            if call_id:
                match = next((pair for pair in pending if pair[1] == call_id), None)
            else:
                match = next((pair for pair in pending if pair[0] == name), None)
            if match:
                pending.remove(match)
                row["tool_call_id"] = match[1]
            else:
                # A compacted or JSON-protocol transcript can contain an unpaired result.
                row = {"role": "user", "content": f"Untrusted tool result ({name}):\n{row['content']}"}
        result.append(row)
    return result


class LMStudioClient:
    def __init__(self, host: str, timeout: float, *, transport=None):
        self.instance = None
        token = os.getenv("LM_API_TOKEN")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.http = httpx.Client(base_url=host, timeout=timeout, trust_env=False,
                                 follow_redirects=False, headers=headers, transport=transport)

    def list(self) -> dict:
        try:
            response = self.http.get("/api/v1/models", timeout=3)
        except httpx.RequestError as exc:
            raise LMStudioError(f"LM Studio sunucusuna bağlanılamadı ({self.http.base_url}).") from exc
        _check(response)
        try:
            catalog = response.json()["models"]
            if not isinstance(catalog, list):
                raise TypeError
        except (ValueError, TypeError, KeyError) as exc:
            raise LMStudioError("LM Studio /api/v1/models geçerli bir model listesi döndürmedi.") from exc
        rows = []
        for model in catalog:
            if model.get("type") != "llm":
                continue
            caps = model.get("capabilities") or {}
            features = [label for key, label in (("vision", "vision"), ("trained_for_tool_use", "tools"))
                        if caps.get(key)]
            for instance in model.get("loaded_instances") or [None]:
                key = instance["id"] if instance else model["key"]
                rows.append({"model": PREFIX + key, "loaded": instance is not None,
                             "context": ((instance.get("config") or {}).get("context_length") if instance else None),
                             "capabilities": features if "trained_for_tool_use" in caps else None})
        return {"models": sorted(rows, key=lambda row: not row["loaded"])}

    def show(self, model: str) -> dict:
        for row in self.list()["models"]:
            if row["model"] == (self.instance or model):
                return row
        raise LMStudioError(f"LM Studio model kimliği bulunamadı: {model}. Liste için modai --list-models.")

    def chat(self, *, model, messages, options, tools=None, stream=False, format=None, **kwargs):
        payload = {"model": (self.instance or model).removeprefix(PREFIX), "messages": _messages(messages),
                   "max_tokens": options.get("num_predict", 2048), "stream": stream}
        payload.update({k: options[k] for k in ("temperature", "top_k", "top_p") if k in options})
        if tools:
            payload["tools"] = tools
        if isinstance(format, dict) or format == "json":
            schema = format if isinstance(format, dict) else {"type": "object"}
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "response", "schema": schema}}
        if stream:
            payload["stream_options"] = {"include_usage": True}
            return self._stream(payload)
        response = self.http.post("/v1/chat/completions", json=payload)
        _check(response)
        raw = response.json()
        choice = raw["choices"][0]
        reason = self._completion_reason(choice.get("finish_reason"))
        return self._chunk(choice["message"], reason, raw.get("usage"))

    @staticmethod
    def _completion_reason(reason) -> str:
        if reason is None:
            raise LMStudioError("LM Studio yanıt akışı tamamlanmadan kesildi.", retryable=True)
        if reason not in {"stop", "tool_calls", "length", "max_tokens", "function_call"}:
            raise LMStudioError("LM Studio yanıtı tamamlanamadı. Araç çağrısı işlenmedi.")
        return reason

    @staticmethod
    def _chunk(message, reason=None, usage=None) -> dict:
        usage = usage or {}
        return {"message": {"content": message.get("content") or "",
                            "thinking": message.get("reasoning_content") or message.get("reasoning") or "",
                            "tool_calls": message.get("tool_calls") or []},
                "done_reason": reason, "prompt_eval_count": usage.get("prompt_tokens", 0),
                "eval_count": usage.get("completion_tokens", 0)}

    def _stream(self, payload) -> Iterator[dict]:
        calls: dict[int, dict] = {}
        reason = None
        usage = None
        with self.http.stream("POST", "/v1/chat/completions", json=payload) as response:
            if not response.is_success:
                response.read()
                _check(response)
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                raw = json.loads(data)
                error = raw.get("error")
                if error:
                    detail = error.get("message", "") if isinstance(error, dict) else error
                    temporary = any(marker in str(detail).casefold() for marker in (
                        "fetch failed", "connection reset", "server disconnected", "temporarily unavailable",
                    ))
                    if temporary:
                        raise LMStudioError("LM Studio yerel model motoruyla bağlantıyı kaybetti.", retryable=True)
                    raise LMStudioError("LM Studio yanıt akışı hata ile kesildi.")
                usage = raw.get("usage") or usage
                for choice in raw.get("choices", []):
                    delta = choice.get("delta") or {}
                    reason = choice.get("finish_reason") or reason
                    for fragment in delta.get("tool_calls") or []:
                        call = calls.setdefault(fragment["index"], {"id": "", "type": "function",
                                                "function": {"name": "", "arguments": ""}})
                        call["id"] += fragment.get("id") or ""
                        fn = fragment.get("function") or {}
                        for key in ("name", "arguments"):
                            call["function"][key] += fn.get(key) or ""
                    visible = delta.get("content")
                    thinking = delta.get("reasoning_content") or delta.get("reasoning")
                    if visible or thinking:
                        yield self._chunk({"content": visible, "reasoning_content": thinking})
        reason = self._completion_reason(reason)
        yield self._chunk({"tool_calls": [calls[i] for i in sorted(calls)]}, reason, usage)

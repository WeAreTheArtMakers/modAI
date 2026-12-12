"""Read-only runtime diagnostics, including two real local model probes."""
from __future__ import annotations

import importlib.metadata
import shutil
import sys
from pathlib import Path
from typing import Any

from modai.models.residency import ModelSlot
from modai.models.local import local_client, local_http
from modai.models.lmstudio import PREFIX
from modai.models.ollama import OllamaRuntime


def diagnose(settings: Any, client: Any = None) -> dict[str, Any]:
    checks: list[dict[str, str]] = []
    def add(name: str, verdict: str, detail: str = "") -> None:
        checks.append({"name": name, "verdict": verdict, "detail": detail})
    add("Python", "PASS" if sys.version_info >= (3, 10) else "FAIL", sys.executable)
    add("Virtual environment", "PASS" if sys.prefix != sys.base_prefix else "WARN", sys.prefix)
    lmstudio = settings.model.startswith(PREFIX)
    package = "httpx" if lmstudio else "ollama"
    server = "LM Studio server" if lmstudio else "Ollama server"
    owned = client is None
    slot = None
    try:
        add(package, "PASS", importlib.metadata.version(package))
        if owned:
            client = local_client(settings, settings.model, timeout=min(settings.model_timeout_seconds, 90))
        client.list()
        add(server, "PASS", settings.lmstudio_host if lmstudio else settings.host)
        if lmstudio and owned and getattr(settings, "dynamic_load", False):
            slot = ModelSlot(settings.lmstudio_host, settings.model_timeout_seconds,
                             lambda level, text: add("Model slot", "WARN", text) if level == "warn" else None)
            slot.activate(client, settings.model, settings.context_size)
            add("Model slot", "PASS", "managed" if slot.owned else "borrowed")
        client.show(settings.model)
        add("Model available", "PASS", settings.model)
        runtime = OllamaRuntime(client, settings.model, options={"think": False, "num_ctx": 2048,
                                "num_predict": 512 if lmstudio else 96, "temperature": 0}, keep_alive=settings.keep_alive)
        chunks: list[str] = []
        result = runtime.generate([{"role": "user", "content": "Reply exactly: MODAI_OK"}], [], on_text=chunks.append)
        add("Streaming", "PASS" if chunks else "FAIL", f"{len(chunks)} visible chunks")
        add("Visible response", "PASS" if "MODAI_OK" in result.content else "FAIL",
            result.error_code or result.content[:120])
        if not lmstudio:
            add("think=false", "PASS" if not result.thinking else "FAIL",
                "explicit top-level think=False; thinking characters=" + str(len(result.thinking)))
        schema = {"type": "function", "function": {"name": "doctor_echo",
            "description": "Test-only echo; never executes commands or writes files.",
            "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}
        result = runtime.generate([{"role": "user", "content": 'Call doctor_echo with text="MODAI_OK". No prose.'}], [schema])
        ok = any(c.name == "doctor_echo" and c.arguments == {"text": "MODAI_OK"} for c in result.tool_calls)
        add("Tool calling", "PASS" if ok else "FAIL",
            "native" if runtime.supports_native_tools else "JSON compatibility mode")
    except Exception as exc:
        add("Runtime probe", "FAIL", f"{type(exc).__name__}: {exc}")
    finally:
        if slot:
            slot.close()
        if owned and client is not None:
            local_http(client).close()
    required = [package, server, "Model available", "Streaming", "Visible response", "Tool calling"]
    if not lmstudio:
        required.append("think=false")
    for name in required:
        if not any(c["name"] == name for c in checks):
            add(name, "FAIL", "not reached because a prerequisite failed")
    workspace = Path(settings.workspace).expanduser().resolve()
    add("Workspace", "PASS" if workspace.is_dir() else "FAIL", str(workspace))
    for name, executable in (("Git", "git"), ("ripgrep", "rg")):
        found = shutil.which(executable)
        add(name, "PASS" if found else "WARN", found or "not installed")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
        add("Browser validator", "PASS", "Chromium launched")
    except Exception as exc:
        add("Browser validator", "WARN", str(exc)[:250])
    return {"verdict": "FAIL" if any(c["verdict"] == "FAIL" for c in checks) else "PASS",
            "model": settings.model, "context": settings.context_size, "checks": checks}


def render(report: dict[str, Any]) -> str:
    return "MODAI DOCTOR\n\n" + "\n".join(
        f"{c['name']:<22} {c['verdict']:<5} {c['detail']}" for c in report["checks"])

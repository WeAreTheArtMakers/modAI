"""Select a local transport from the model identifier used in config and the UI."""
from __future__ import annotations

from config import Settings
from .lmstudio import LMStudioClient, PREFIX


def ollama_client(settings: Settings, timeout: float):
    try:
        from ollama import Client
    except ImportError as exc:
        raise RuntimeError("Ollama Python paketi yok. Önce ./setup.sh çalıştırın.") from exc
    return Client(host=settings.host, trust_env=False, timeout=timeout)


def local_client(settings: Settings, model: str, *, timeout: float | None = None):
    timeout = settings.model_timeout_seconds if timeout is None else timeout
    if model.startswith(PREFIX):
        if not model[len(PREFIX):].strip():
            raise ValueError("lmstudio: önekinden sonra model kimliği gerekli.")
        return LMStudioClient(settings.lmstudio_host, timeout)
    return ollama_client(settings, timeout)


def local_http(client):
    return client.http if isinstance(client, LMStudioClient) else client._client

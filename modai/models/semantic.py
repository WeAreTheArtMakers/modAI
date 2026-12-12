"""Rank a bounded set of project decisions locally before loading a coding model."""
from __future__ import annotations

import math
from uuid import uuid4
from modai.models.residency import ModelSlot
from modai.models.lmstudio import LMStudioClient

DEFAULT_EMBEDDING = "text-embedding-nomic-embed-text-v1.5"


def normalized(vector):
    norm = math.sqrt(sum(float(x) ** 2 for x in vector))
    if not math.isfinite(norm) or not norm:
        raise ValueError("Invalid embedding")
    return [float(x)/norm for x in vector]


def rank(client, model, query, documents):
    rows = ["search_query: " + query[:800]] + ["search_document: " + d[:600] for d in documents[:32]]
    vectors = []
    for i in range(0, len(rows), 8):
        batch = rows[i:i+8]
        response = client.http.post("/v1/embeddings", json={"model": model, "input": batch})
        response.raise_for_status()
        data = sorted(response.json()["data"], key=lambda item: item["index"])
        if [r["index"] for r in data] != list(range(len(batch))):
            raise ValueError("Incomplete embeddings")
        vectors.extend(normalized(r["embedding"]) for r in data)
    matches = []
    for text, vector in zip(documents, vectors[1:]):
        score = sum(a*b for a,b in zip(vectors[0], vector, strict=True))
        matches.append({"score": round(score, 4), "text": text[:600]})
    return sorted(matches, key=lambda item: -item["score"])[:3]


def semantic_search(settings, query, documents, event, slot=None):
    if not documents:
        return []
    owner = slot is None
    slot = slot or ModelSlot(settings.lmstudio_host, 120, event)
    client = LMStudioClient(settings.lmstudio_host, 90)
    try:
        slot.acquire()
        response = client.http.get("/api/v1/models", timeout=5)
        response.raise_for_status()
        models = response.json()["models"]
        candidate = next((m for m in models if m.get("type") == "embedding" and m.get("key") == DEFAULT_EMBEDDING), None)
        if not candidate:
            raise ValueError(f"Embedding model not installed: {DEFAULT_EMBEDDING}")
        loaded = candidate.get("loaded_instances") or []
        if loaded:
            return rank(client, loaded[0]["id"], query, documents)
        if any(m.get("loaded_instances") for m in models):
            raise ValueError("Model already loaded, skipping additional memory load")
        alias = "modai-embedding-" + uuid4().hex
        slot.active, slot.owned = DEFAULT_EMBEDDING, alias
        try:
            slot._run("load", DEFAULT_EMBEDDING, "--identifier", alias, "--ttl", "180", "-y")
            return rank(client, alias, query, documents)
        finally:
            slot._release()
    finally:
        client.http.close()
        if owner:
            slot.close()

"""Shared single-slot inference and atomic checkpoints for the local experiments."""
import json
import time
from contextlib import contextmanager
from pathlib import Path

from modai.models.lmstudio import LMStudioClient
from modai.models.ollama import OllamaRuntime
from modai.models.residency import ModelSlot
from modai.orchestration.scheduler import LocalInferenceScheduler
from modai.security import secure_atomic_text


def options(parser, require_report=True):
    parser.add_argument("--model", default="lmstudio:google/gemma-4-e2b")
    parser.add_argument("--report", type=Path, required=require_report)
    parser.add_argument("--tasks", type=int, choices=(10, 25, 50, 100), default=100)


@contextmanager
def live(model, context):
    if not model.startswith("lmstudio:"):
        raise ValueError("Use a local lmstudio:MODEL")
    host = "http://127.0.0.1:1234"
    slot = ModelSlot(host, 720, lambda *s: print(*s, flush=True))
    client = LMStudioClient(host, 720)
    try:
        runtime = OllamaRuntime(client, model, options={"temperature": 0, "num_ctx": context}, stream=False)
        yield LocalInferenceScheduler(runtime, prepare=lambda: slot.activate(client, model, context))
    finally:
        slot.close()
        client.http.close()


def resume(path, **identity):
    if path.exists():
        data = json.loads(path.read_text())
        if data.get("identity") != identity:
            raise ValueError("Incompatible report. Choose a different path.")
        return data
    return dict(identity=identity, results=[], batches=[])


def ask(runtime, instruction, requests, kind="integer", vocabulary=None):
    labels = [f"q{i}" for i in range(len(requests))]
    spec = {"type": kind}
    if vocabulary:
        spec["enum"] = vocabulary
    schema = {"type": "object", "properties": {k: spec for k in labels},
              "required": labels, "additionalProperties": False}
    text = instruction + "\n" + "\n".join(f"{k}: {v}" for k, v in zip(labels, requests))
    start = time.monotonic()
    response = runtime.generate([{"role": "user", "content": text}], [], max_output_tokens=384,
                                response_format=schema, stream_override=False, think_override=False)
    if response.truncated:
        raise ValueError("Truncated batch. Resume with the same report or use a smaller batch if supported.")
    try:
        output = json.loads(response.content)
    except json.JSONDecodeError as exc:
        raise ValueError("Malformed model response. Resume with the same report file.") from exc
    if not isinstance(output, dict) or set(output) != set(labels):
        raise ValueError("Incomplete batch. Resume with the same report file.")
    elapsed = round(time.monotonic()-start, 2)
    return [output[k] for k in labels], dict(seconds=elapsed, tokens=response.usage.total_tokens,
                                            loaded_context=runtime.client.show(runtime.model).get("context"))


def save(path, data):
    rows = data["results"]
    data["passed"] = sum(r["passed"] for r in rows)
    data["milestones"] = {str(n): sum(r["passed"] for r in rows[:n]) for n in (10, 25, 50, 100) if n <= len(rows)}
    secure_atomic_text(path, json.dumps(data, indent=2))
    print(f'{len(rows)} tasks · {data["passed"]} passed · {data["milestones"]}', flush=True)

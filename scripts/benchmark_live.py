"""Resumable small-model coding lab. Parse arithmetic expressions, never eval model text."""
from __future__ import annotations

import argparse
import ast
import json
import operator
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modai.models.lmstudio import LMStudioClient
from modai.models.ollama import OllamaRuntime
from modai.models.residency import ModelSlot
from modai.orchestration.scheduler import LocalInferenceScheduler
from modai.security import secure_atomic_text

OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
CASES = [(-13, 3), (0, 1), (7, 7), (9, -4), (23, 5), (-8, -11)]
MILESTONES = (10, 25, 50, 100)
def problem(index):
    n, kind = divmod(index, 10)
    c = n + 2
    return [
        (f"add {c} to a", lambda a, b: a+c),
        (f"subtract {c} from b", lambda a, b: b-c),
        (f"multiply a by {c}", lambda a, b: a*c),
        (f"absolute distance from a to {c}", lambda a, b: abs(a-c)),
        (f"larger of b and {c}", lambda a, b: max(b,c)),
        (f"smaller of a and {c}", lambda a, b: min(a,c)),
        (f"floor division of b by {c}", lambda a, b: b//c),
        (f"Python remainder of a modulo {c}", lambda a, b: a%c),
        (f"multiply sum of a and b by {c}", lambda a, b: (a+b)*c),
        (f"add {c} to the absolute difference of a and b", lambda a, b: abs(a-b)+c),
    ][kind]


def calculate(node, a, b):
    if isinstance(node, ast.Name) and node.id in {"a", "b"}:
        return a if node.id == "a" else b
    if isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= 1000:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -calculate(node.operand, a, b)
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        return OPERATORS[type(node.op)](calculate(node.left, a, b), calculate(node.right, a, b))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        fn = {"abs": abs, "min": min, "max": max}.get(node.func.id)
        if fn:
            return fn(*(calculate(item, a, b) for item in node.args))
    raise ValueError("Unsupported expression")


def grade(index, answer):
    if not isinstance(answer, str) or not 0 < len(answer) <= 80:
        return False
    try:
        expr = ast.parse(answer.strip(), mode="eval").body
        return all(calculate(expr, a, b) == problem(index)[1](a, b) for a, b in CASES)
    except (SyntaxError, TypeError, ValueError, ArithmeticError, RecursionError):
        return False


def run(runtime, path, count):
    data = json.loads(path.read_text()) if path.exists() else {
        "format": "expressions-v1", "model": runtime.model, "batches": [], "results": []}
    if data.get("model") != runtime.model or data.get("format") != "expressions-v1":
        raise ValueError("Report belongs to a different model or exercise")
    results = data["results"]
    if len(results) > count:
        raise ValueError("Choose a larger target or a new report")
    while len(results) < count:
        start = len(results)
        end = min(start+10, count, next(k for k in MILESTONES if k > start))
        tasks = [problem(i)[0] for i in range(start, end)]
        labels = [f"t{j}" for j in range(len(tasks))]
        schema = {"type": "object", "properties": {k: {"type": "string"} for k in labels},
                  "required": labels, "additionalProperties": False}
        prompt = ("Python. Return one expression string per task ID as a JSON object. "
                  "Use a,b, integers, + - * // % abs min max. No explanations.\n" + "\n".join(f"{k}: {v}" for k, v in zip(labels, tasks)))
        t = time.monotonic()
        response = runtime.generate([{"role": "user", "content": prompt}], [],
                                    max_output_tokens=384, response_format=schema,
                                    stream_override=False, think_override=False)
        payload = json.loads(response.content)
        if response.truncated or not isinstance(payload, dict) or set(payload) != set(labels):
            raise ValueError("Incomplete batch. Resume with the same report file")
        answers = [payload[k] for k in labels]
        for j, task in enumerate(tasks):
            answer = answers[j] if j < len(answers) else None
            results.append(dict(id=start+j, task=task, expression=str(answer)[:80], passed=grade(start+j, answer)))
        data["batches"].append(dict(end=end, seconds=round(time.monotonic()-t, 2),
                                    tokens=response.usage.total_tokens, returned=len(answers)))
        data["milestones"] = {str(n): sum(r["passed"] for r in results[:n]) for n in MILESTONES if n <= end}
        secure_atomic_text(path, json.dumps(data, indent=2))
        print(f"{end}/{count} · {data['batches'][-1]} · {data['milestones']}", flush=True)
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, choices=MILESTONES, default=10)
    parser.add_argument("--model", default="lmstudio:google/gemma-4-e2b")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    host = "http://127.0.0.1:1234"
    slot = ModelSlot(host, 720, lambda *s: print(*s, flush=True))
    client = LMStudioClient(host, 720)
    try:
        runtime = OllamaRuntime(client, args.model, options={"temperature": 0, "num_ctx": 4096}, stream=False)
        scheduled = LocalInferenceScheduler(runtime, prepare=lambda: slot.activate(client, args.model, 4096))
        run(scheduled, args.report, args.tasks)
    finally:
        slot.close()
        client.http.close()


if __name__ == "__main__":
    main()

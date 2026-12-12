"""Local, per-model summaries of the last benchmark batch for each task."""
import hashlib
import json
import math
import re
from pathlib import Path

from modai.security import secure_atomic_text

TASKS = {
    "repair": ("Hata onarımı", "Bug repair"),
    "multi": ("Çok dosyalı", "Multiple files"),
    "compat": ("Geriye uyumluluk", "Compatibility"),
}


def score_path(model: str, task: str) -> Path:
    key = hashlib.sha256(model.encode()).hexdigest()
    return Path.home() / ".modai" / "benchmarks" / f"{key}-{task}.json"


def save_score(task: str, result: dict) -> None:
    path = score_path(result["model"], task)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fields = ("passed", "attempts", "median_wall_seconds", "median_local_tokens")
    secure_atomic_text(path, json.dumps({key: result[key] for key in fields}))


def score_lines(model: str, language: str) -> list[str]:
    lines = []
    for task, labels in TASKS.items():
        try:
            data = json.loads(score_path(model, task).read_text(encoding="utf-8"))
            passed, attempts = int(data["passed"]), int(data["attempts"])
            if not 0 <= passed <= attempts or attempts < 1:
                continue
            line = f"{labels[language == 'en']}  {passed}/{attempts}"
            if passed:
                line += f" · {data['median_wall_seconds']:.1f} s"
                if data.get("median_local_tokens") is not None:
                    line += f" · {data['median_local_tokens']:,.0f} token"
            lines.append(line)
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            continue
    return lines


def task_category(task: str) -> str:
    text = task.casefold()
    if any(term in text for term in ("compatib", "geriye uyum", "eski api", "backward", "legacy api")):
        return "compat"
    files = set(re.findall(r"[\w/-]+\.(?:py|js|ts|tsx|jsx|go|rs|html|css|java)\b", text))
    if len(files) > 1 or any(term in text for term in (
            "multi-file", "multiple files", "across files", "çok dosya", "birden fazla dosya", "iki dosya")):
        return "multi"
    if any(term in text for term in ("bug", "fix", "repair", "fail", "hata", "düzelt", "onar")):
        return "repair"
    return "other"


def ranked_models(models: list[str], category: str, recent=None) -> list[str]:
    """Only compare successful batches from the requested scenario."""
    if category not in TASKS and (category != "other" or not recent):
        return []
    ranked = []
    for model in set(models):
        try:
            data = json.loads(score_path(model, category).read_text(encoding="utf-8"))
            passed, attempts = int(data["passed"]), int(data["attempts"])
            seconds = float(data["median_wall_seconds"])
            if not (0 <= passed <= attempts and math.isfinite(seconds) and seconds >= 0):
                raise ValueError("Invalid score")
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            passed, attempts, seconds = 0, 0, math.inf
        results = (recent or {}).get(model, [])
        if not passed and (len(results) < 2 or not any(results)):
            continue
        # Cap the influence of an old benchmark batch. Project outcomes count twice.
        weight = min(attempts, 6)
        wins = (weight * passed / attempts if attempts else 0) + 2 * sum(results)
        total = weight + 2 * len(results)
        ranked.append((-wins / total, -total, seconds, model))
    return [item[-1] for item in sorted(ranked)]

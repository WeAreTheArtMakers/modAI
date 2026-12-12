"""Local, per-model summaries of the last benchmark batch for each task."""
import hashlib
import json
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

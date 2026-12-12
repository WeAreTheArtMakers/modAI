"""Two-file mutation lab on committed MODAI modules. Never execute arbitrary model text."""
import argparse
import difflib
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.field_lab import ask, live, options, resume, save


class Fault(NamedTuple):
    path: str
    template: str
    correct: str
    broken: str
    test: str

    def apply(self, source, value):
        original = self.template.replace("?", self.correct)
        if source.count(original) != 1:
            raise ValueError(f"Baseline changed in {self.path}: {original}")
        return source.replace(original, self.template.replace("?", value))

    def prompt(self):
        return f"{self.template.replace('?', '[' + self.broken + ']')} | {self.test}"


A, B = "core/budget.py", "core/work_plan.py"
C, D = "models/scores.py", "core/reliability.py"
LEFT = [
    Fault(A, 'free < ?:', '18', '14', 'load_context(8192, ram(17)) == 4096; threshold immediately above 17'),
    Fault(A, 'return min(?, requested)', '4096', '1024', 'load_context(8192, ram(10)) == 4096'),
    Fault(A, 'free < ?) or', '30', '45', 'load_context(8192, ram(30)) == 8192; threshold exactly 30'),
    Fault(A, 'return min(?, requested)', '6144', '5120', 'load_context(8192, ram(22)) == 6144'),
    Fault(A, '"inspect": ?,', '768', '384', 'budget("inspect")["output"] == 768'),
    Fault(A, '"repair": ?}', '1024', '2048', 'budget("repair")["output"] == 1024'),
    Fault(B, '"tsx": "?"', 'typescript', 'javascript', 'language(["App.tsx"]) == "typescript"'),
    Fault(B, '"py": "?"', 'python', 'ruby', 'language(["db.py"]) == "python"'),
    Fault(B, '"rs": "?"', 'rust', 'go', 'language(["lib.rs"]) == "rust"'),
    Fault(B, 'else "?" if found', 'mixed', 'unknown', 'language(["x.py","a.ts"]) == "mixed"'),
]
RIGHT = [
    Fault(C, 'return "?"', 'repair', 'other', 'task_category("fix error") == "repair"'),
    Fault(C, 'return "?"', 'compat', 'multi', 'task_category("legacy api") == "compat"'),
    Fault(C, 'return "?"', 'multi', 'compat', 'task_category("a.ts b.ts") == "multi"'),
    Fault(C, 'return "?"', 'other', 'multi', 'task_category("hello") == "other"'),
    Fault(C, 'len(files) > ?', '1', '2', 'task_category("a.ts b.py") == "multi"; allow two or more'),
    Fault(D, '? if valid else 0', '35', '10', 'score(None,0,True) == 35'),
    Fault(D, 'min(?, observations', '40', '20', 'score(None,9,False) == 40'),
    Fault(D, 'observations * ?', '10', '5', 'score(None,1,False) == 10'),
    Fault(D, 'max(0, ? - age', '25', '10', 'score(today,0,False) == 25'),
    Fault(D, 'age // ?', '7', '14', 'score(last_week,0,False) == 24; weekly decay'),
]
VOCABULARY = sorted({v for f in LEFT + RIGHT for v in (f.correct, f.broken)} | {"512", "60", "12", "8192", "java"})
FILES = (A, B, C, D, "security.py", "core/graph.py", "core/decisions.py", "__init__.py",
         "core/__init__.py", "models/__init__.py")
SETUP = """
import sys, json
from datetime import date, timedelta
from types import SimpleNamespace
sys.path.insert(0, '.')
from modai.core.work_plan import language
from modai.core.budget import load_context, allocate
from modai.core.reliability import score
from modai.models.scores import task_category
today = date.today().isoformat()
last_week = (date.today()-timedelta(days=7)).isoformat()
def ram(free): return SimpleNamespace(free_percent=free,total_bytes=16*2**30)
def budget(phase): return allocate(8192,2048,phase,ram(50),0,0)
"""
# Fixed test expressions authored above, never derived from model responses.
SUITE = SETUP + "print(json.dumps([" + ",\n".join(f.test.split(";")[0] for f in LEFT+RIGHT) + "]))"


def run_suite(root):
    result = subprocess.run([sys.executable, "-I", "-B", "-c", SUITE], cwd=root,
                            capture_output=True, text=True, timeout=15, check=True)
    return json.loads(result.stdout)


def snapshot(root, revision):
    sources = {}
    paths = list(FILES)
    if subprocess.check_output(["git", "ls-tree", "--name-only", revision, "modai/core/conflicts.py"], cwd=ROOT):
        paths.append("core/conflicts.py")
    for path in paths:
        raw = subprocess.check_output(["git", "show", f"{revision}:modai/{path}"], cwd=ROOT).decode()
        p = root / "modai" / path
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(raw)
        sources[path] = raw
    if not all(run_suite(root)):
        raise ValueError("Unmodified baseline failed")
    return sources


def scenarios():
    pairs = [(i, j) for i in range(len(LEFT)) for j in range(len(RIGHT))]
    random.Random(127).shuffle(pairs)
    return pairs


def evaluate(root, sources, pair, answers):
    faults = [LEFT[pair[0]], RIGHT[pair[1]]]
    files, patch = {}, []
    try:
        for fault in faults:
            damaged = fault.apply(sources[fault.path], fault.broken)
            path = root / "modai" / fault.path
            path.write_text(damaged)
            files[fault.path] = damaged
        before = run_suite(root)
        if before[pair[0]] or before[len(LEFT)+pair[1]]:
            raise ValueError("Mutation not detected")
        for fault, answer in zip(faults, answers, strict=True):
            if (not isinstance(answer, str) or answer.strip() not in VOCABULARY
                    or answer.strip().isdigit() != fault.correct.isdigit() or answer.strip() == fault.broken):
                continue
            path = root / "modai" / fault.path
            repaired = fault.apply(sources[fault.path], answer.strip())
            patch.extend(difflib.unified_diff(files[fault.path].splitlines(True), repaired.splitlines(True),
                                              "a/modai/"+fault.path, "b/modai/"+fault.path, n=0))
            path.write_text(repaired)
        after = run_suite(root)
        return dict(pair=pair, files=list(files), answers=answers, failed_before=before.count(False),
                    failed_after=after.count(False), patch="".join(patch), passed=all(after))
    finally:
        for name in files:
            (root / "modai" / name).write_text(sources[name])


def fixture(folder, revision):
    """Build one independent two-file task for an unconstrained coding agent."""
    from modai.orchestration.durable import git
    folder.mkdir(mode=0o700)
    sources = snapshot(folder, revision)
    for fault in (LEFT[5], RIGHT[7]):
        (folder / "modai" / fault.path).write_text(fault.apply(sources[fault.path], fault.broken))
    checks = SETUP.replace("sys.path.insert(0, '.')", "")
    for i, fault in enumerate(LEFT+RIGHT):
        checks += f"\n\ndef test_requirement_{i}():\n    assert {fault.test.split(';')[0]}\n"
    (folder / "test_limits.py").write_text(checks)
    if run_suite(folder).count(False) != 2:
        raise ValueError("Expected exactly two failures")
    git(folder, "init", "-q")
    git(folder, "add", "modai", "test_limits.py")
    git(folder, "-c", "user.name=MODAI Lab", "-c", "user.email=lab@example.invalid",
        "commit", "-qm", "Two seeded regressions from " + revision)


def retry(runtime, root, sources, data, path):
    """Reframe failed sites, cache a proposal per site, then test every pair afresh."""
    answers = data.setdefault("retry_sites", {})
    failures = {j*10+i for row in data["results"] if not row["passed"] for j, i in enumerate(row["pair"])}
    remaining = sorted(i for i in failures if str(i) not in answers)
    for n in range(0, len(remaining), 5):
        group = remaining[n:n+5]
        questions = []
        for i in group:
            fault = (LEFT+RIGHT)[i]
            questions.append(f"Test: {fault.test}. Fill BLANK in: {fault.template.replace('?', 'BLANK')}")
        outputs, meta = ask(runtime, "Complete the Python code to pass each test. Replace BLANK with "
                            "one token. JSON string values only.", questions, "string", VOCABULARY)
        data.setdefault("retry_batches", []).append(meta)
        answers.update({str(i): value for i, value in zip(group, outputs)})
        save(path, data)
    retries = data.setdefault("retested", [])
    for row in data["results"][len(retries):]:
        i, j = row["pair"]
        if row["passed"]:
            retries.append(row)
        else:
            retries.append(evaluate(root, sources, (i, j), [answers[str(i)], answers[str(j+10)]]))
        if len(retries) % 10 == 0:
            save(path, data)
    data["after_retry"] = sum(row["passed"] for row in retries)
    save(path, data)
    print(f'{data["after_retry"]}/{len(retries)} after reusing {len(answers)} site proposals')


def main():
    parser = argparse.ArgumentParser()
    options(parser, require_report=False)
    parser.add_argument("--retry", action="store_true", help="Retest failed sites with the broken token hidden")
    parser.add_argument("--revision", help="Full trusted MODAI Git commit hash, defaults to HEAD")
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--batch", type=int, choices=(1, 2, 5, 10), default=10)
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if args.revision:
        if not re.fullmatch("[0-9a-f]{40}", args.revision):
            parser.error("Use a full commit hash")
        revision = args.revision
    if args.fixture:
        fixture(args.fixture.resolve(), revision)
        return
    if not args.report:
        parser.error("Use --report FILE or --fixture NEW_DIRECTORY")
    data = resume(args.report, lab="repo-v1", revision=revision, model=args.model, context=4096)
    pairs = scenarios()
    if len(data["results"]) > args.tasks:
        parser.error("Choose a larger target or a new report")
    with tempfile.TemporaryDirectory() as tmp, live(args.model, 4096) as runtime:
        root = Path(tmp)
        sources = snapshot(root, revision)
        while len(data["results"]) < args.tasks:
            n = len(data["results"])
            batch = pairs[n:min(n+args.batch, args.tasks)]
            prompts = [f.prompt() for i, j in batch for f in (LEFT[i], RIGHT[j])]
            outputs, meta = ask(runtime, "Fix Python regressions. Each line has one broken token in [brackets] "
                                "then a required test after |. Return JSON with just replacement tokens as strings. "
                                "No brackets, code or explanations.", prompts, "string", VOCABULARY)
            rows = [evaluate(root, sources, pair, outputs[i*2:i*2+2]) for i, pair in enumerate(batch)]
            data["results"].extend(rows)
            data["batches"].append(meta)
            save(args.report, data)
        if args.retry:
            retry(runtime, root, sources, data, args.report)


if __name__ == "__main__":
    main()

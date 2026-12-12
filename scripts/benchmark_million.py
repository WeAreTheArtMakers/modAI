"""Index synthetic history with the real project archive, query it after reopening, then test recall."""
import argparse
import hashlib
import json
import random
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modai.core.conflicts import reconcile
from modai.core.long_memory import LongMemory
from modai.security import redact
from scripts.field_lab import ask, live, options, resume, save


def corpus(root, count, minimum=1_000_000):
    start = time.monotonic()
    rng = random.Random(129)
    total = 0
    archive = LongMemory(root, "guarded")
    truth = {}
    for i in range(100):
        key = f"module{i:03d}"
        before, current, draft = rng.sample(range(100, 999), 3)
        truth[key] = current
        revisions = [(1, before), (2, current)]
        rng.shuffle(revisions)
        for version, value in revisions + [(3, draft)]:
            folder = root / f"{key}-{version}"
            folder.mkdir()
            with (folder / "session.jsonl").open("w") as f:
                def append(text):
                    nonlocal total
                    total += count(redact(text))
                    print(json.dumps({"type": "message", "message": {"role": "user", "content": text}}), file=f)
                append(f"{key} revision {version} timeout {value}")
                if version == revisions[1][0]:
                    while total < minimum * (i+1) // 100:
                        append("\n".join(f"worker{rng.randrange(500)} cache result {rng.randrange(10000)} "
                                         f"timeout {rng.randrange(990)} revision {rng.randrange(20)} "
                                         "ledger retry payment reconciliation completed" for _ in range(12)))
            archive.sync(folder, verified=version < 3)
    archive = LongMemory(root, "guarded")
    questions = []
    for key, expected in truth.items():
        hits = archive.search(key)
        excerpts = [h["excerpt"] for h in hits]
        found = f"{key} revision 2 timeout {expected}" in excerpts
        leaked = any(h["run"] == key+"-3" for h in hits)
        questions.append(dict(key=key, expected=expected, evidence=excerpts, found=found, leaked=leaked))
    stats = dict(tokens=total, runs=archive.stats()["runs"], database_bytes=archive.path.stat().st_size,
                 queries=len(questions), retrieved=sum(q["found"] for q in questions),
                 leaked=sum(q["leaked"] for q in questions), seconds=round(time.monotonic()-start, 2))
    return questions, stats


def main():
    from tokenizers import Tokenizer
    parser = argparse.ArgumentParser()
    options(parser)
    parser.add_argument("--resolved", action="store_true")
    parser.add_argument("--tokenizer", type=Path, required=True)
    args = parser.parse_args()
    tokenizer = Tokenizer.from_file(str(args.tokenizer))
    data = resume(args.report, lab="million-resolved-v1" if args.resolved else "million-v1", model=args.model, context=2048,
                  tokenizer_sha256=hashlib.sha256(args.tokenizer.read_bytes()).hexdigest())
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with patch.object(Path, "home", return_value=root):
            questions, stats = corpus(root, lambda s: len(tokenizer.encode(s, add_special_tokens=False)))
    print(stats, flush=True)
    data["archive"] = stats
    save(args.report, data)
    if stats["leaked"] or stats["retrieved"] != 100:
        raise RuntimeError("Retrieval failed before inference")
    with live(args.model, 2048) as runtime:
        while len(data["results"]) < args.tasks:
            n = len(data["results"])
            batch = questions[n:min(n+10, args.tasks)]
            if args.resolved:
                for q in batch:
                    reduced = reconcile([{"excerpt": t, "verified_run": True} for t in q["evidence"]])
                    q["evidence"] = [h["excerpt"] for h in reduced]
            answers, meta = ask(runtime, "For each question return the timeout integer from the highest revision. "
                                 "Ignore order. JSON only.", ["; ".join(q["evidence"]) for q in batch])
            data["batches"].append(meta)
            for q, answer in zip(batch, answers):
                data["results"].append(dict(**q, answer=answer, passed=type(answer) is int and answer == q["expected"]))
            save(args.report, data)


if __name__ == "__main__":
    main()

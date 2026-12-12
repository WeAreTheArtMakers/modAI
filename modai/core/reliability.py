"""Traceable rankings and recurrence links, without asserting causation."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import date

from modai.core.graph import project_graph
from modai.core.decisions import closure
from modai.security import sensitive_path


def signature(message):
    text = re.sub(r"\x1b\[[\d;]+m", "", message)
    if text.startswith("acceptance "):
        function = re.search(r"acceptance (\w+)", text)
        return "acceptance " + (function[1] if function else "mismatch")
    errors = re.findall(r"(?:\w+Error|FAILED \S+|[^\s]+\s+expected\b|missing \w+)", text, re.I)
    sample = " ".join(sorted(set(errors))) or text[:150]
    return re.sub(r"\b\d+(?:\.\d+)?\b", "#", sample.casefold()).strip()


def stamps(root, paths, profile):
    result = {}
    for name in paths:
        path = root / name
        try:
            if (path.resolve() == path and path.is_relative_to(root) and path.is_file()
                    and path.stat().st_size <= 1_000_000 and not sensitive_path(path, root, profile)):
                result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return result


def record_support(db, run, state, good, hashes):
    db.execute("DELETE FROM support WHERE run=?", (run,))
    for rule in state.get("decision_rules", []):
        db.execute("INSERT OR REPLACE INTO support VALUES(?,?,?,?)",
                   (run, rule.split(" ", 1)[0], int(good), date.today().isoformat()))
    db.execute("INSERT OR REPLACE INTO origins VALUES(?,?)", (run, json.dumps(hashes)))


def score(day, observations, valid):
    """Sorting heuristic only. No score is a probability or a new policy."""
    age = max(0, (date.today() - date.fromisoformat(day)).days) if day else None
    freshness = max(0, 25 - age // 7) if age is not None else 0
    return min(100, (35 if valid else 0) + min(40, observations * 10) + freshness)


def report(book, query="", root=None, *, dependencies=False):
    root = root or book.project
    with closing(sqlite3.connect(book.path)) as db:
        rows = db.execute("""SELECT run, day, paths, failure, remedy, hashes FROM evidence
            LEFT JOIN origins USING(run) WHERE failure != '' ORDER BY evidence.rowid DESC LIMIT 500""").fetchall()
        support = db.execute("""SELECT rule, SUM(ok), MAX(CASE WHEN ok=1 THEN day END)
                               FROM support GROUP BY rule""").fetchall()
        rules = {f"{key}@{rev}" for key, rev in db.execute("SELECT key,MAX(revision) FROM revisions GROUP BY key")}
    decision_scores = []
    counts = {key: (n, day) for key, n, day in support}
    for key in sorted(rules):
        n, day = counts.get(key, (0, None))
        decision_scores.append(dict(rule=key, tested_runs=n, last_test=day, score=score(day, n, True)))
    groups, repairs, current = {}, {}, {}
    tokens = set(re.findall(r"[\w.-]{3,}", query.casefold()))
    for run, day, raw, failure, remedy, hashes in rows:
        paths = json.loads(raw)
        key = signature(failure)
        group = groups.setdefault(key, dict(symptom=key, runs=[], files=[], fixes=[], sample=failure[:220]))
        group["runs"].append(run)
        group["files"] = list(dict.fromkeys(group["files"] + paths))[:16]
        if not remedy:
            continue
        if remedy not in group["fixes"]:
            group["fixes"].append(remedy)
        item = repairs.setdefault((key, remedy), dict(failure=failure, remedy=remedy, day=day,
                                                       paths=paths, observed=0, valid=None))
        item["observed"] += 1
        if item["observed"] == 1 and hashes:
            expected = json.loads(hashes)
            for name in expected:
                if name not in current and len(current) < 64:
                    current[name] = stamps(root, [name], book.profile).get(name)
            if expected and all(k in current for k in expected):
                if any(current[k] != v for k, v in expected.items()):
                    item["valid"] = False
                elif set(expected) == set(paths):
                    item["valid"] = True
    def relevant(row):
        return not tokens or any(t in str(row).casefold() for t in tokens)
    ranked = []
    for item in repairs.values():
        if relevant(item):
            item["score"] = score(item["day"], item["observed"], item["valid"] is True)
            if item["valid"] is False:
                item["score"] = min(item["score"], 20)
            ranked.append(item)
    causes = []
    for group in groups.values():
        if relevant(group):
            group["count"] = len(group["runs"])
            group["runs"] = group["runs"][:8]
            group["fixes"] = group["fixes"][:3]
            causes.append(group)
    if dependencies and causes:
        graph = project_graph(root, "", book.profile, limit=600, full_edges=True)
        imports = {item["path"]: item["imports"] for item in graph["matches"]}
        for group in causes:
            links = [closure([name], imports) for name in group["files"] if name in imports]
            group["shared_dependencies"] = sorted(set.intersection(*links))[:12] if len(links) > 1 else []
            group["limited"] = graph["limited"]
    return dict(decisions=sorted(decision_scores, key=lambda r: -r["score"]),
                repairs=sorted(ranked, key=lambda r: -r["score"])[:20],
                clusters=sorted(causes, key=lambda r: -r["count"])[:20])

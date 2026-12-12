"""Small explicit decisions and evidence-based summaries scoped by project and privacy profile."""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from modai.core.project_history import TESTS, decisions
from modai.core.work_plan import FILE
from modai.core.decisions import Decisions, distill
from modai.core.reliability import record_support, report, stamps
from modai.security import redact, sensitive_path


def fingerprint(path, raw, edits):
    payload = json.dumps(edits, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(path.encode() + b"\0" + hashlib.sha256(raw).digest() + payload.encode()).hexdigest()


def words(text):
    return set(re.findall(r"\w{3,}", text.casefold()))


class Continuity:
    def __init__(self, archive, project: Path, profile: str):
        self.path, self.project, self.profile = archive.path, project, profile
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS origins(run TEXT PRIMARY KEY, hashes TEXT);
            CREATE TABLE IF NOT EXISTS support(run TEXT, rule TEXT, ok INTEGER, day TEXT, PRIMARY KEY(run,rule));
            CREATE TABLE IF NOT EXISTS notes(scope TEXT, note TEXT, UNIQUE(scope, note));
            CREATE TABLE IF NOT EXISTS rejected(signature TEXT PRIMARY KEY, path TEXT, reason TEXT);
            CREATE TABLE IF NOT EXISTS evidence(
              run TEXT PRIMARY KEY, day TEXT, model TEXT, paths TEXT, checks TEXT, result TEXT,
              failure TEXT, remedy TEXT);
            """)
        Decisions(self)

    def remember(self, scope, note):
        note = redact(" ".join(note.split()))
        if not 1 <= len(note) <= 400:
            raise ValueError("Decision must have 1–400 characters")
        if scope != "architecture":
            path = self.project / scope
            if (not scope or Path(scope).is_absolute() or ".." in Path(scope).parts
                    or not path.resolve().is_relative_to(self.project.resolve())
                    or sensitive_path(path, self.project, self.profile)):
                raise ValueError("Select a module inside the current project")
            scope = "module/" + Path(scope).as_posix()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO notes VALUES (?,?)", (scope, note))
        return note

    def rejected(self, key):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT 1 FROM rejected WHERE signature=?", (key,)).fetchone() is not None

    def reject(self, key, name, reason):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO rejected VALUES (?,?,?)", (key, name, redact(reason)[:160]))
            db.execute("DELETE FROM rejected WHERE rowid NOT IN (SELECT rowid FROM rejected ORDER BY rowid DESC LIMIT 500)")

    def record(self, run, state, root=None):
        checks = state.get("verification", {}).get("checks", [])
        good = (state.get("status") == "completed" and state["verification"]["verdict"] == "PASS"
                and any(c["name"] in TESTS and c["verdict"] == "PASS" for c in checks))
        paths = [p for p in state.get("changed_paths", []) if isinstance(p, str) and
                 not sensitive_path(self.project / p, self.project, self.profile)][:16]
        if not state.get("write_allowed") or not paths:
            return
        failure = state.get("last_failure", "")
        changes = state.get("repair_examples", {})
        passed = {c["name"] for c in checks if c.get("verdict") == "PASS"}
        # A skipped suite or unrelated passing check cannot certify a previous failure.
        learned = good and failure and set(state.get("failed_suites", [])) <= passed
        remedy = " | ".join(f"{p} {v}" for p, v in changes.items() if p in paths)[:500] if learned else ""
        with closing(sqlite3.connect(self.path)) as db, db:
            record_support(db, run, state, good, stamps(root or self.project, paths, self.profile))
            db.execute("INSERT OR REPLACE INTO evidence VALUES (?,?,?,?,?,?,?,?)",
                       (run, date.today().isoformat(), state["model"], json.dumps(paths),
                        ", ".join(c["name"] for c in checks if c["name"] in TESTS),
                        "tested" if good else state["status"], redact(failure)[:320], redact(remedy)))

    def documents(self, summary=None):
        summary = summary or distill(self)
        current = [f"{v['key']}: {v['text']}" for v in summary["current"]]
        trust = report(self)
        fixes = [f"{v['failure']} → {v['remedy']}" for v in trust["repairs"] if v["valid"] is not False]
        return (current[:8] + [f"{k}: {v}" for k, v in summary["notes"][:16]]
                + fixes[:6] + decisions(self.project)[::-1])[:32]

    def knowledge(self, query="", summary=None, reliability=None):
        summary_view = summary or distill(self)
        trust = reliability or report(self, query)
        targets = set(FILE.findall(query))
        keys = words(query) - {"fix", "repair", "create", "update", "edit", "hata", "düzelt", "the", "and", "for"}
        def rank(value):
            exact = any(target in value.split(" · ", 1)[0].split(", ") for target in targets)
            return 100 * exact + len(words(value) & keys)
        with closing(sqlite3.connect(self.path)) as db:
            notes = summary_view["notes"]
            records = db.execute("SELECT day,paths,checks,result,failure,remedy FROM evidence ORDER BY rowid DESC LIMIT 100").fetchall()
            rejected = db.execute("SELECT path,reason FROM rejected ORDER BY rowid DESC LIMIT 50").fetchall()
        daily, lessons, failures, modules = {}, [], [], {}
        for day, raw, tests, result, failure, fix in records:
            paths = json.loads(raw)
            summary = daily.setdefault(day, {"tested": 0, "other": 0, "files": []})
            summary["tested" if result == "tested" else "other"] += 1
            summary["files"] = list(dict.fromkeys(summary["files"] + paths))[:8]
            for path in paths:
                modules.setdefault(path, f"{day} {result} {tests}")
            if failure:
                item = f"{', '.join(paths[:3])} · {failure}"
                if not fix and result != "tested":
                    failures.append(item)
        for item in trust["repairs"]:
            if item["valid"] is not False:
                lessons.append(f"{', '.join(item['paths'][:3])} · {item['failure']} → {item['remedy']} · "
                               f"tested {item['observed']} · score {item['score']}")
        failures.extend(f"{path} · {reason}" for path, reason in rejected)
        def pick(items, n, targeted=False):
            if targeted and query:
                items = [item for item in items if rank(item)]
            return list(dict.fromkeys(sorted(items, key=rank, reverse=True)))[:n]
        return {"conflicts": summary_view["conflicts"][:12],
                "decisions": pick([f"{v['key']}@{v['revision']} {v['text']}" for v in summary_view["current"]], 8),
                "project": pick(decisions(self.project)[::-1], 5),
                "architecture": pick([v for k, v in notes if k == "architecture"], 5),
                "module": pick([f"{k[7:]} · {v}" for k, v in notes if k.startswith("module/")]
                               + [f"{k} · {v}" for k, v in modules.items()], 6, targeted=True),
                "daily": dict(list(daily.items())[:7]), "lessons": pick(lessons, 3, targeted=True), "failures": pick(failures, 4, targeted=True)}


def change_example(before, after):
    """Retain a short observed edit, never execute it as a recipe."""
    if max(len(before), len(after)) > 64_000:
        return ""
    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), n=0)
    return redact(" ".join(line.strip() for line in lines if line.startswith(("-", "+"))
                           and not line.startswith(("---", "+++"))))[:220]

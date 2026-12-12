"""Versioned decisions, file impact and bounded local recall. Never rewrite original notes."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from modai.core.conflicts import adjudicate
from modai.core.graph import project_graph
from modai.core.work_plan import FILE
from modai.security import redact, sensitive_path


def closure(seeds, edges):
    found, todo = set(seeds), list(seeds)
    while todo:
        for name in edges.get(todo.pop(), ()):
            if name not in found:
                found.add(name)
                todo.append(name)
    return found


def reverse(edges):
    result = {}
    for a, values in edges.items():
        for b in values:
            result.setdefault(b, set()).add(a)
    return result


def test_file(name):
    path = Path(name)
    return (any(p in {"tests", "test", "__tests__", "spec"} for p in path.parts)
            or bool(re.search(r"(^test|_test\.|[.](test|spec)[.]|^conftest\.py$)", path.name, re.I)))


class Decisions:
    def __init__(self, book):
        self.book = book
        with closing(sqlite3.connect(book.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS revisions(
                key TEXT, revision INTEGER, text TEXT, paths TEXT, parents TEXT,
                PRIMARY KEY(key, revision))""")

    @staticmethod
    def current(db):
        rows = db.execute("""SELECT key,revision,text,paths,parents FROM revisions AS a
            WHERE revision = (SELECT MAX(revision) FROM revisions WHERE key=a.key)""")
        return {key: dict(key=key, revision=n, text=text, paths=json.loads(paths),
                          parents=json.loads(parents)) for key, n, text, paths, parents in rows}

    def save(self, key, text, paths=None, parents=None):
        text = redact(" ".join(text.split()))
        if not re.fullmatch(r"[\w.-]{1,64}", key) or not 1 <= len(text) <= 400:
            raise ValueError("Expected a decision key and 1–400 characters")
        root = self.book.project.resolve()
        with closing(sqlite3.connect(self.book.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = self.current(db)
            prev = rows.get(key, {})
            paths = prev.get("paths", []) if paths is None else sorted(set(paths))
            parents = prev.get("parents", []) if parents is None else sorted(set(parents))
            for name in paths:
                path = root / name
                if (not name or Path(name).is_absolute() or ".." in Path(name).parts
                        or path.resolve() != path or ".git" in Path(name).parts
                        or sensitive_path(path, root, self.book.profile)):
                    raise ValueError("Expected a project-relative path")
            paths = [Path(name).as_posix() for name in paths]
            if set(parents) - rows.keys():
                raise ValueError("Unknown parent decision")
            if key in closure(parents, {k: v["parents"] for k, v in rows.items()}):
                raise ValueError("Decision dependency cycle")
            if (text, paths, parents) == (prev.get("text"), prev.get("paths"), prev.get("parents")):
                return prev
            n = prev.get("revision", 0) + 1
            db.execute("INSERT INTO revisions VALUES(?,?,?,?,?)",
                       (key, n, text, json.dumps(paths), json.dumps(parents)))
            return dict(key=key, revision=n, text=text, paths=paths, parents=parents)

    def impact(self, key, workspace=None):
        with closing(sqlite3.connect(self.book.path)) as db:
            rows = self.current(db)
            if key not in rows:
                raise ValueError("Unknown decision")
            old = db.execute("SELECT revision,text,paths FROM revisions WHERE key=? ORDER BY revision DESC LIMIT 6",
                             (key,)).fetchall()[1:]
        edges = {k: v["parents"] for k, v in rows.items()}
        affected = closure([key], reverse(edges))
        paths = {p for k in affected for p in rows[k]["paths"]}
        if old:
            paths.update(json.loads(old[0][2]))
        graph = project_graph(workspace or self.book.project, "", self.book.profile, limit=600, full_edges=True)
        uses = {v["path"]: v["used_by"] for v in graph["matches"]}
        direct = {f for f in uses if any(Path(f).is_relative_to(p) for p in paths)}
        files = closure(paths | direct, uses)
        return dict(decision=rows[key], previous=[dict(revision=n, text=t) for n, t, _ in old],
                    dependents=sorted(affected - {key}), files=sorted(files),
                    tests=sorted(f for f in files if test_file(f)), limited=graph["limited"])

    def recall(self, task, workspace):
        with closing(sqlite3.connect(self.book.path)) as db:
            rows = self.current(db)
        if not rows:
            return []
        targets = set(FILE.findall(task))
        if targets:
            graph = project_graph(workspace, "", self.book.profile, limit=600, full_edges=True)
            targets = closure(targets, {v["path"]: v["imports"] for v in graph["matches"]})
        terms = {s.rstrip(".") for s in re.findall(r"[\w.-]+", task)}
        keys = {k for k, row in rows.items() if k in terms or
                any(Path(f).is_relative_to(p) for f in targets for p in row["paths"])}
        selected = closure(keys, {k: v["parents"] for k, v in rows.items()})
        return [f"{k}@{rows[k]['revision']} {rows[k]['text']}" for k in
                sorted(selected, key=lambda name: (name not in keys, name))[:6]]


def distill(book):
    """Compute a lossless view over raw notes. Disagreeing assignments need a human."""
    Decisions(book)
    with closing(sqlite3.connect(book.path)) as db:
        notes = db.execute("SELECT scope,note FROM notes ORDER BY rowid DESC")
        unique, values, count = {}, {}, 0
        for scope, note in notes:
            count += 1
            key = (scope, " ".join(note.split()).casefold())
            unique.setdefault(key, (scope, note))
            match = re.fullmatch(r"([\w.-]+)\s*[:=]\s*(.+)", note)
            if match:
                topic = (scope, match[1].casefold())
                values.setdefault(topic, {}).setdefault(match[2].strip(), set()).add(key)
        repeated = db.execute("""SELECT failure,remedy,count(*) FROM evidence
             WHERE remedy != '' AND result='tested' GROUP BY failure,remedy
             ORDER BY count(*) DESC, MAX(rowid) DESC LIMIT 12""").fetchall()
        rules = Decisions.current(db)
        versions = db.execute("SELECT count(*) FROM revisions").fetchone()[0]
    duplicates = count - len(unique)
    conflicts, resolved = [], []
    for (scope, field), assignments in values.items():
        if len(assignments) > 1:
            row = {"scope": scope, "field": field, "values": list(assignments)[:6]}
            resolution = adjudicate(row, rules.values()) if len(assignments) <= 6 else None
            if resolution:
                resolved.append(resolution)
                unique[scope, field, "resolved"] = (scope, f"{field}={resolution['selected']}")
            else:
                conflicts.append(row)
            for group in assignments.values():
                for key in group:
                    unique.pop(key, None)
    return dict(notes=list(unique.values()), conflicts=conflicts, resolved=resolved, duplicates=duplicates,
        current=list(rules.values()), superseded=versions-len(rules),
        remedies=[{"failure": f, "repair": r, "observations": n} for f, r, n in repeated])

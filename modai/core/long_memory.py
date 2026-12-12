"""Incremental local search over append-only transcripts; no embedding model required."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from modai.core.project_history import _notes_path
from modai.security import PRIVACY_PROFILES, redact


class LongMemory:
    def __init__(self, workspace: Path, profile: str):
        if profile not in PRIVACY_PROFILES:
            raise ValueError("Unknown privacy profile")
        self.path = _notes_path(workspace).with_suffix(f".{profile}.sqlite3")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError("Invalid memory path")
        self.path.touch(mode=0o600, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    run TEXT PRIMARY KEY, position INTEGER, verified INTEGER, chars INTEGER
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
                    run UNINDEXED, pos UNINDEXED, body, tokenize='unicode61'
                );
            """)

    @staticmethod
    def _text(record):
        if record.get("type") == "message":
            msg = record.get("message", {})
            if msg.get("role") in ("tool", "user", "assistant"):
                return str(msg.get("content", "")).partition("\n\nCURRENT PROJECT TREE\n")[0]
        if record.get("type") == "verification":
            report = record.get("report", {})
            return json.dumps({"verdict": report.get("verdict"), "paths": report.get("changed_paths"),
                               "failures": [c.get("errors") for c in report.get("checks", [])
                                            if c.get("verdict") == "FAIL"]}, ensure_ascii=False)
        return ""

    def sync(self, run_dir: Path, verified=False):
        path = run_dir / "session.jsonl"
        if path.is_symlink() or not path.is_file():
            return
        run = run_dir.name
        with closing(sqlite3.connect(self.path)) as db, db, path.open("rb") as log:
            db.execute("BEGIN IMMEDIATE")
            position, chars = db.execute("SELECT position, chars FROM runs WHERE run=?", (run,)).fetchone() or (0, 0)
            if position > path.stat().st_size:
                db.execute("DELETE FROM pages WHERE run=?", (run,))
                position, chars = 0, 0
            log.seek(position)
            while line := log.readline():
                if not line.endswith(b"\n"):
                    break  # a concurrent append is not complete yet
                try:
                    text = redact(self._text(json.loads(line)))
                except (ValueError, AttributeError, TypeError):
                    text = ""
                for i in range(0, len(text), 1800):
                    db.execute("INSERT INTO pages VALUES (?, ?, ?)", (run, position, text[i:i+1900]))
                chars += len(text)
                position = log.tell()
            db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)", (run, position, int(verified), chars))

    def search(self, query: str, current: str = "", *, include_incomplete=False, limit=4):
        terms = list(dict.fromkeys(re.findall(r"[\w]{3,64}", query.casefold())))[:20]
        if not terms:
            return []
        match = " OR ".join(f'"{term}"' for term in terms)
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("""
                SELECT pages.run, pos, verified, snippet(pages, 2, '', '', ' … ', 40)
                FROM pages JOIN runs ON pages.run = runs.run
                WHERE pages MATCH ? AND (verified = 1 OR pages.run = ? OR ?)
                ORDER BY rank, pages.rowid DESC LIMIT ?
            """, (match, current, int(include_incomplete), limit))
            return [{"run": run, "offset": pos, "verified_run": bool(ok), "excerpt": body[:540]}
                    for run, pos, ok, body in rows]

    def stats(self):
        with closing(sqlite3.connect(self.path)) as db:
            runs, chars = db.execute("SELECT count(*), coalesce(sum(chars),0) FROM runs").fetchone()
            return {"runs": runs, "indexed_chars": chars, "estimated_tokens": chars // 4}

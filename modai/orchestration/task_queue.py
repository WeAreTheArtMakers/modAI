"""Explicit foreground FIFO with durable run IDs and one worker per project/profile."""
from __future__ import annotations

import fcntl
import json
import time
from pathlib import Path
from uuid import uuid4

from modai.core.project_history import _notes_path
from modai.orchestration.durable import git
from modai.security import secure_atomic_text


class TaskQueue:
    def __init__(self, root, profile, runs):
        self.root = root.resolve()
        self.runs = runs
        self.folder = _notes_path(root).with_suffix(f".{profile}.queue")
        self.folder.mkdir(exist_ok=True, parents=True, mode=0o700)
        if self.folder.is_symlink():
            raise ValueError("Invalid queue folder")

    def save(self, job):
        secure_atomic_text(self.folder / (job["id"] + ".json"), json.dumps(job, ensure_ascii=False))

    def jobs(self):
        for path in sorted(self.folder.glob("*.json")):
            if path.is_symlink():
                raise ValueError("Invalid queue entry")
            job = json.loads(path.read_text())
            if job["id"] != path.stem or job["workspace"] != str(self.root):
                raise ValueError("Queue entry does not belong to this project")
            yield job

    def add(self, task, options):
        if not task.strip():
            raise ValueError("Expected task")
        if not (self.root / ".git").exists():
            raise ValueError("Enqueue from the Git project root")
        job = dict(id=f"{time.time_ns()}-{uuid4().hex[:8]}", status="pending",
                   workspace=str(self.root), task=task, options=options,
                   head=git(self.root, "rev-parse", "HEAD").decode().strip(), run=None)
        self.save(job)
        return job

    def skip(self, identifier):
        with (self.folder / "worker.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for job in self.jobs():
                if job["id"] == identifier and job["status"] != "completed":
                    job["status"] = "aborted"
                    self.save(job)
                    return job
            raise ValueError("No matching unfinished task")

    def drain(self, agent, limit):
        if not agent.isolate or agent.settings.internet_enabled or agent.settings.cloud_enabled:
            raise ValueError("The queue requires offline isolated execution")
        requested_review = agent.independent
        with (self.folder / "worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("A queue worker is already active") from exc
            processed = []
            for job in self.jobs():
                if len(processed) >= limit:
                    break
                if job["status"] in {"completed", "aborted"}:
                    continue
                if git(self.root, "rev-parse", "HEAD").decode().strip() != job["head"]:
                    raise ValueError(f"HEAD changed for queued task {job['id']}. Review the queue before retrying.")
                def bind(folder):
                    job.update(run=folder.name, status="running")
                    self.save(job)
                agent.queue_bind = bind
                agent.independent = requested_review or job["options"].get("independent", False)
                try:
                    if job["run"]:
                        run = job["run"]
                        if Path(run).name != run or run in (".", ".."):
                            raise ValueError("Invalid queued run")
                        folder = self.runs / run
                        state = json.loads((folder / "state.json").read_text())
                        if (state.get("workspace") != job["workspace"] or state.get("task") != job["task"]
                                or not state.get("isolated") or folder.is_symlink()):
                            raise ValueError("Run does not match queue entry")
                        if state["status"] not in {"completed", "aborted"}:
                            agent.resume(run)
                    else:
                        opts = job["options"]
                        agent.accept_target = opts.get("target")
                        agent.oracle = opts.get("oracle")
                        agent.counterexamples = opts.get("counterexamples", False)
                        agent.run_task(job["task"], write_allowed=True, allow_cloud=False)
                    state = json.loads((self.runs / job["run"] / "state.json").read_text())
                    job.update(status=state["status"], patch=state.get("patch"))
                    self.save(job)
                except (KeyboardInterrupt, OSError, ValueError, RuntimeError):
                    job["status"] = "interrupted"
                    self.save(job)
                    raise
                finally:
                    agent.independent = requested_review
                    agent.queue_bind = None
                processed.append(job)
                if job["status"] != "completed":
                    break
            return processed

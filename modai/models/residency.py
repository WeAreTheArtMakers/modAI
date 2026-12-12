"""One local LM Studio slot shared by a run's writer, fallback and reviewer."""
from __future__ import annotations

import fcntl
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from modai.models.lmstudio import LMStudioClient, PREFIX
from modai.orchestration.scheduler import InferencePaused


class ModelSlot:
    def __init__(self, host, timeout, event):
        if host.rstrip("/") not in ("http://127.0.0.1:1234", "http://localhost:1234"):
            raise ValueError("Dynamic loading requires the local LM Studio CLI and default port 1234")
        self.cli = shutil.which("lms")
        if not self.cli:
            raise ValueError("Dynamic loading requires lms on PATH")
        self.event = event
        self.timeout = timeout
        self.owned = None
        self.active = None
        self.lock = None

    def _run(self, *args):
        try:
            result = subprocess.run([self.cli, *args], timeout=self.timeout, check=False,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise InferencePaused(f"lms {args[0]} failed: {exc}") from exc
        if result.returncode:
            raise InferencePaused(f"lms {args[0]} failed. Check lms ps and LM Studio memory settings.")

    def _release(self):
        if self.owned:
            self._run("unload", self.owned)
            self.event("detail", f"UNLOAD · {self.active}")
        self.active = self.owned = None

    def activate(self, client: LMStudioClient, name: str, context: int):
        if self.lock is None:
            directory = Path.home() / ".modai"
            directory.mkdir(mode=0o700, exist_ok=True)
            self.lock = (directory / "lmstudio.lock").open("a")
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                self.lock.close()
                self.lock = None
                raise InferencePaused("Another MODAI run is using LM Studio. Resume when it finishes.") from exc
        catalog = client.list()["models"]
        loaded = {row["model"] for row in catalog if row["loaded"]}
        if self.owned and PREFIX + self.owned not in loaded:
            self.active = self.owned = None  # idle TTL expired
        if self.active != name and self.owned:
            previous = PREFIX + self.owned
            self._release()
            loaded.discard(previous)
        if self.owned:
            client.instance = PREFIX + self.owned
            return
        client.instance = None
        if loaded - {name}:
            raise InferencePaused("LM Studio already has another model loaded. Eject it manually, then resume.")
        if name in loaded:
            self.active = name  # borrowed, never unload a user's instance
            return
        if name not in {row["model"] for row in catalog} or name.removeprefix(PREFIX).startswith("-"):
            raise InferencePaused(f"Model is not installed: {name}")
        alias = "modai-" + uuid4().hex
        self.event("score", f"LOAD · {name} · CTX {context} · LOCAL 1")
        self.owned, self.active = alias, name
        self._run("load", name.removeprefix(PREFIX), "--identifier", alias, "-c", str(context),
                  "--parallel", "1", "--ttl", "900", "-y")
        client.instance = PREFIX + alias
        row = client.show(name)
        if not row.get("loaded"):
            raise InferencePaused(f"Could not confirm LM Studio instance for {name}")

    def close(self):
        try:
            self._release()
        except InferencePaused as exc:
            self.event("warn", f"{exc} · {self.owned}")
        finally:
            if self.lock:
                self.lock.close()
                self.lock = None

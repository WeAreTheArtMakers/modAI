"""One-process FIFO gate for MODAI-owned local inference (not an Ollama server lock)."""
from __future__ import annotations

import re
import inspect
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from modai.models.base import ModelRuntime


class InferencePaused(RuntimeError):
    """No new inference may start until resource pressure or cancellation clears."""


@dataclass(frozen=True)
class ResourceSnapshot:
    total_bytes: int | None = None
    free_percent: int | None = None
    source: str = "unavailable"
    swap_used_bytes: int | None = None  # allocation only; never a pause criterion by itself
    swapout_pages_per_second: int | None = None  # recent activity, not cumulative swap use


def mac_resource_snapshot() -> ResourceSnapshot:
    """Best-effort macOS telemetry; no model load or global Ollama changes."""
    if sys.platform != "darwin":
        return ResourceSnapshot()
    total = None
    free = None
    swap_used = None
    swapouts = None
    try:
        result = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                                text=True, timeout=2, check=False)
        if result.returncode == 0:
            total = int(result.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    try:
        result = subprocess.run(["memory_pressure", "-Q"], capture_output=True,
                                text=True, timeout=3, check=False)
        match = re.search(r"System-wide(?: memory)? free percentage:\s*(\d+)%", result.stdout)
        if result.returncode == 0 and match:
            free = max(0, min(int(match.group(1)), 100))
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        result = subprocess.run(["sysctl", "vm.swapusage"], capture_output=True,
                                text=True, timeout=2, check=False)
        match = re.search(r"\bused\s*=\s*([\d.]+)([MG])", result.stdout)
        if result.returncode == 0 and match:
            swap_used = int(float(match.group(1)) * (1024**2 if match.group(2) == "M" else 1024**3))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    # A one-second sample is only useful near pressure; cumulative swap
    # allocation can remain high long after the active paging has stopped.
    if free is not None and 5 <= free < 25:
        try:
            result = subprocess.run(["vm_stat", "-c", "2", "1"], capture_output=True,
                                    text=True, timeout=3, check=False)
            lines = [line.split() for line in result.stdout.splitlines() if line.strip()]
            header = next((parts for parts in lines if "swapouts" in parts), None)
            if result.returncode == 0 and header is not None:
                samples = [parts for parts in lines[lines.index(header) + 1:]
                           if len(parts) == len(header)]
                if len(samples) >= 2:
                    token = samples[-1][header.index("swapouts")]
                    if re.fullmatch(r"\d+", token):
                        swapouts = int(token)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return ResourceSnapshot(total, free,
                            "macOS memory_pressure" + (" + vm_stat" if swapouts is not None else "")
                            if free is not None else "unavailable", swap_used, swapouts)


def effective_context(requested: int, profile: str, snapshot: ResourceSnapshot) -> tuple[int, str | None]:
    """Conservative token-context target, not an estimate of KV-cache bytes."""
    if profile == "fast":
        return min(requested, 8192), None
    if profile == "balanced":
        if requested > 8192 and (snapshot.total_bytes or 0) >= 16 * 1024**3 and (snapshot.free_percent or 0) >= 35:
            return min(requested, 16384), "16K context depends on observed headroom; monitor memory pressure"
        return min(requested, 8192), "Context capped at 8192 without measured headroom" if requested > 8192 else None
    if profile == "extended":
        if (snapshot.total_bytes or 0) >= 24 * 1024**3 and (snapshot.free_percent or 0) >= 35:
            return min(requested, 32768), "Experimental extended context; memory use is model-dependent"
        return min(requested, 8192), "Extended context unavailable without >24 GB and measured headroom"
    raise ValueError("resource profile must be fast, balanced or extended")


class LocalInferenceScheduler:
    """Serialize only MODAI's model generations, preserving streaming callbacks."""

    def __init__(self, runtime: ModelRuntime, *, max_waiters: int = 8,
                 wait_timeout: float = 720.0,
                 probe: Callable[[], ResourceSnapshot] = mac_resource_snapshot,
                 minimum_free_percent: int = 12, prepare: Callable[[], None] | None = None) -> None:
        self.prepare = prepare
        self.runtime = runtime
        self.provider = runtime.provider
        self.client = getattr(runtime, "client", None)
        self.model = runtime.model
        self.supports_native_tools = runtime.supports_native_tools
        self.max_waiters = max(1, max_waiters)
        self.wait_timeout = max(0.01, wait_timeout)
        self.probe = probe
        self.minimum_free_percent = minimum_free_percent
        self._condition = threading.Condition()
        self._queue: deque[object] = deque()
        self._active = False
        self._owner: int | None = None
        self._cancelled = False
        self.paused_reason: str | None = None
        self.max_observed_concurrency = 0
        try:
            self._reduced_context = "_reduced_context" in inspect.signature(runtime.generate).parameters
        except (TypeError, ValueError):
            self._reduced_context = False

    def cancel(self) -> None:
        with self._condition:
            self._cancelled = True
            self._condition.notify_all()

    def generate(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *,
                 on_text: Any = None, max_output_tokens: int | None = None,
                 _reduced_context: bool = False,
                 response_format: dict[str, Any] | None = None,
                 stream_override: bool | None = None,
                 think_override: bool | None = None):
        owner = threading.get_ident()
        ticket = object()
        deadline = time.monotonic() + self.wait_timeout
        with self._condition:
            if self._owner == owner:
                raise RuntimeError("reentrant local inference is not allowed")
            if self._cancelled:
                raise InferencePaused("local inference was cancelled")
            if len(self._queue) >= self.max_waiters:
                raise InferencePaused("local inference queue is full")
            self._queue.append(ticket)
            try:
                while self._queue[0] is not ticket or self._active:
                    if self._cancelled:
                        raise InferencePaused("local inference was cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise InferencePaused("local inference queue wait timed out")
                    self._condition.wait(min(remaining, 0.25))
                if self._cancelled:
                    raise InferencePaused("local inference was cancelled")
                self._active = True
                self._owner = owner
                self._queue.popleft()
                self.max_observed_concurrency = max(self.max_observed_concurrency, 1)
            except BaseException:
                if ticket in self._queue:
                    self._queue.remove(ticket)
                self._condition.notify_all()
                raise
        try:
            if self.prepare:
                try:
                    self.prepare()
                except RuntimeError as exc:
                    self.paused_reason = str(exc)
                    raise InferencePaused(str(exc)) from exc
            # Dynamic loads can cause a short burst of paging. Wait without generating,
            # then checkpoint if pressure persists. Existing schedules still pause immediately.
            retries = 3 if self.prepare else 0
            for attempt in range(retries + 1):
                snapshot = self.probe()
                free, rate = snapshot.free_percent, snapshot.swapout_pages_per_second
                if free is not None and free < self.minimum_free_percent:
                    reason = f"measured free memory {free}% below {self.minimum_free_percent}%"
                elif free is not None and free < 25 and rate is not None and rate >= 64:
                    reason = f"active swap pressure: {rate} pages/s at {free}% free memory"
                else:
                    break
                if attempt == retries:
                    self.paused_reason = reason
                    raise InferencePaused(reason)
                with self._condition:
                    self._condition.wait_for(lambda: self._cancelled, timeout=2 ** (attempt + 1))
                    if self._cancelled:
                        raise InferencePaused("local inference was cancelled")
            kwargs = {"on_text": on_text, "max_output_tokens": max_output_tokens}
            if self._reduced_context:
                kwargs["_reduced_context"] = _reduced_context
            try:
                parameters = inspect.signature(self.runtime.generate).parameters
            except (TypeError, ValueError):
                parameters = {}
            for key, value in (("response_format", response_format),
                               ("stream_override", stream_override),
                               ("think_override", think_override)):
                if key in parameters and value is not None:
                    kwargs[key] = value
            return self.runtime.generate(messages, tools, **kwargs)
        finally:
            with self._condition:
                self._active = False
                self._owner = None
                self._condition.notify_all()

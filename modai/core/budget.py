"""Adjust context before loading, then rebalance evidence and generation at each turn."""
from __future__ import annotations


def load_context(requested, snapshot):
    free = snapshot.free_percent
    if free is not None and free < 18:
        return min(4096, requested)
    if (free is not None and free < 30) or (snapshot.total_bytes and snapshot.total_bytes <= 8 * 2**30):
        return min(6144, requested)
    return requested


def allocate(context, maximum, phase, snapshot, latency, used):
    free = snapshot.free_percent
    pressure = free is not None and (free < 20 or (free < 30 and (snapshot.swapout_pages_per_second or 0) >= 64))
    slow = latency > 90
    dense = used >= context * 0.7
    target = {"inspect": 768, "implement": 2048, "repair": 1024}[phase]
    output = min(maximum, target, context // 3, 768 if pressure else 1024 if slow else 2048)
    history = min(context // 8, 400 if phase == "inspect" else 200 if phase == "implement" else 128)
    evidence = min(context // 3, 1800 if phase == "inspect" else 1300 if phase == "repair" else 1000)
    if dense or pressure:
        history //= 2
        evidence //= 2
    return dict(phase=phase, output=output, history=history, tool_excerpt=evidence,
                reserve=min(context // 2, output + 384), free_percent=free, pressure=pressure,
                previous_seconds=round(latency, 2), dense=dense)


def task_context(cap, snapshot, *, write, files, task_chars, previous=0, review=False):
    """Select a discrete prompt budget. Never exceed the configured or loaded cap."""
    pressure = snapshot.free_percent is not None and snapshot.free_percent < 30
    complex_task = files > 1 or task_chars > 700 or previous >= 3400 or review
    desired = 8192 if complex_task else 4096 if write or previous or task_chars > 200 else 2048
    if pressure or snapshot.total_bytes and snapshot.total_bytes <= 8 * 2**30:
        desired = min(desired, 4096)
    for n in (8192, 4096, 2048):
        if n <= min(cap, desired):
            return n
    return cap

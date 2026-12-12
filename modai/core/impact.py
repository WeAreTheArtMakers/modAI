"""Bounded static reverse-import analysis before making a change."""
from pathlib import Path

from modai.core.decisions import closure, test_file
from modai.core.graph import project_graph
from modai.security import sensitive_path


def simulate(root, targets, profile="guarded"):
    root = root.resolve()
    seeds = set()
    for target in targets:
        path = Path(target)
        if (not path.parts or path.is_absolute() or ".." in path.parts or ".git" in path.parts
                or (root/path).resolve() != root/path or sensitive_path(root/path, root, profile)):
            raise ValueError("Expected project-relative source files")
        seeds.add(path.as_posix())
    graph = project_graph(root, "", profile, limit=600, full_edges=True)
    links = {node["path"]: node["used_by"] for node in graph["matches"]}
    direct = {p for name in seeds for p in links.get(name, [])} - seeds
    affected = closure(seeds, links)
    tests = sorted(name for name in affected if test_file(name))
    return dict(targets=sorted(seeds), unknown=sorted(seeds-links.keys()), direct=sorted(direct)[:40],
                indirect=sorted(affected-direct-seeds)[:40], tests=tests[:40], affected=len(affected-seeds),
                limited=graph["limited"] or len(tests)>40 or len(direct)>40 or len(affected-direct-seeds)>40)

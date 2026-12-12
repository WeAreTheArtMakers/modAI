"""Small, bounded graph of Python and JS/TS definitions and local imports."""
from __future__ import annotations

import ast
import os
import posixpath
import re
from pathlib import Path

from modai.security import sensitive_path

SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs")
SKIP = {"node_modules", "vendor", "dist", "coverage", "build", "__pycache__", "venv"}


def _parse(name, text):
    if name.endswith(".py"):
        root = ast.parse(text)
        symbols, imports = [], []
        for node in ast.walk(root):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.append(f"{node.name}@{node.lineno}")
            elif isinstance(node, ast.Import):
                imports.extend(alias.name.replace(".", "/") for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                prefix = ""
                if node.level:
                    prefix = posixpath.dirname(name) + "/" if "/" in name else ""
                    prefix += "../" * (node.level - 1)
                module = prefix + (node.module or "").replace(".", "/")
                imports.append(module)
                imports.extend(posixpath.join(module, alias.name) for alias in node.names)
        return symbols, imports
    symbols = []
    for number, line in enumerate(text.splitlines(), 1):
        found = re.match(r"\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:class|function|const|interface|type)\s+(\w+)", line)
        if found:
            symbols.append(f"{found[1]}@{number}")
    imports = [posixpath.join(posixpath.dirname(name), item) for item in
               re.findall(r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?|\brequire\(\s*)['"](\.[^'"]+)['"]""", text)]
    return symbols, imports


def project_graph(workspace: Path, query: str, profile="guarded", *, limit=20, full_edges=False):
    nodes = {}
    budget = 8_000_000
    scanned = 0
    skipped = 0
    for directory, dirs, files in os.walk(workspace):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP and not (base / d).is_symlink())
        for filename in sorted(files):
            path = base / filename
            if path.suffix not in SUFFIXES or path.is_symlink() or sensitive_path(path, workspace, profile):
                continue
            scanned += 1
            if scanned > 600:
                break
            name = path.relative_to(workspace).as_posix()
            try:
                size = path.stat().st_size
                if size > min(256000, budget) or not path.is_file():
                    skipped += 1
                    continue
                budget -= size
                symbols, imports = _parse(name, path.read_text(encoding="utf-8"))
                nodes[name] = {"path": name, "symbols": symbols[:100], "imports": imports[:150], "used_by": []}
            except (OSError, SyntaxError, ValueError, RecursionError):
                skipped += 1
        if scanned > 600:
            break
    for name, node in nodes.items():
        edges = set()
        for target in node["imports"]:
            target = posixpath.normpath(target)
            choices = [target, target + ".py", target + "/__init__.py", "src/" + target + ".py"]
            choices += [target + part + ext for ext in SUFFIXES[1:] for part in ("", "/index")]
            match = next((x for x in choices if x in nodes and x != name), None)
            if match:
                edges.add(match)
        node["imports"] = sorted(edges)
        for edge in edges:
            nodes[edge]["used_by"].append(name)
    words = {w.strip(".") for w in re.findall(r"[\w./-]+", query.casefold())}
    def priority(name):
        node = nodes[name]
        terms = {name.casefold(), Path(name).name.casefold(), Path(name).stem.casefold()}
        symbols = {s.partition("@")[0].casefold() for s in node["symbols"]}
        return (-(2 * len(terms & words) + len(symbols & words)), -len(node["used_by"]), name)

    selected = []
    for name in sorted(nodes, key=priority):
        if query and priority(name)[0] == 0:
            continue
        row = nodes[name]
        if query:
            row["symbols"].sort(key=lambda s: s.partition("@")[0].casefold() not in words)
        selected.append(row if full_edges else {"path": name, "imports": row["imports"][:10],
                         "used_by": row["used_by"][:10], "symbols": row["symbols"][:16]})
        if len(selected) >= limit:
            break
    return {"files": len(nodes), "limited": scanned > 600 or bool(skipped), "matches": selected}

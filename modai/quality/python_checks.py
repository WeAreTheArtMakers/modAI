"""Bounded source checks on changed Python files, without importing project code."""
import ast
from pathlib import Path

from modai.security import sensitive_path


def inspect_python(workspace: Path, paths: list[str], profile: str) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    for name in paths:
        path = workspace / name
        if path.suffix != ".py" or path.is_symlink() or not path.is_file():
            continue
        if not path.resolve().is_relative_to(workspace.resolve()) or sensitive_path(path, workspace, profile):
            continue
        try:
            if path.stat().st_size > 512_000:
                warnings.append(f"{name}: skipped large file")
                continue
            source = path.read_bytes()
            tree = ast.parse(source, name)
            compile(tree, name, "exec")
        except SyntaxError as exc:
            errors.append(f"{name}:{exc.lineno}: {exc.msg}")
            continue
        except (OSError, ValueError, RecursionError) as exc:
            errors.append(f"{name}: {type(exc).__name__}")
            continue
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        for scope in ast.walk(tree):
            if not isinstance(scope, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            seen = {}
            for node in scope.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if node.decorator_list:
                        seen.pop(node.name, None)
                        continue
                    if node.name in seen:
                        errors.append(f"{name}:{node.lineno}: duplicate def {node.name} shadows line "
                                      f"{seen[node.name]}. Keep a single implementation.")
                    seen[node.name] = node.lineno
                elif isinstance(node, (ast.Return, ast.Raise)) and node is not scope.body[-1]:
                    warnings.append(f"{name}:{node.lineno}: unreachable statements follow")
                elif (scope is tree and isinstance(node, (ast.Import, ast.ImportFrom))
                      and path.name != "__init__.py" and getattr(node, "module", "") != "__future__"):
                    for alias in node.names:
                        ident = alias.asname or alias.name.split(".")[0]
                        if ident not in used and ident != "*" and alias.asname != alias.name:
                            warnings.append(f"{name}:{node.lineno}: possibly unused import {ident}")
    return errors[:25], warnings[:25]

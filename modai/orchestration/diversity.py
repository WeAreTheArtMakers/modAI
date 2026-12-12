"""Conservative structural duplicate detection. Never claim semantic equivalence."""
import ast
import hashlib
from pathlib import Path


class Structure(ast.NodeTransformer):
    def strip_doc(self, node):
        if ast.get_docstring(node, clean=False) is not None:
            node.body = node.body[1:]
        return self.generic_visit(node)

    visit_Module = visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = strip_doc


def structure(root, files):
    digest = hashlib.sha256()
    hints = []
    for name in sorted(files):
        path = root / name
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 512000:
            return None, []
        raw = path.read_bytes()
        if Path(name).suffix == ".py":
            try:
                tree = Structure().visit(ast.parse(raw))
                raw = ast.dump(tree).encode()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                        hints.append(node.func.id[:48] + "()")
                    if isinstance(node, (ast.For, ast.If, ast.ListComp, ast.BinOp)):
                        hints.append(type(node).__name__)
            except (SyntaxError, ValueError, RecursionError):
                pass
        digest.update(name.encode() + b"\0" + hashlib.sha256(raw).digest())
    return digest.hexdigest(), list(dict.fromkeys(hints))[:8]

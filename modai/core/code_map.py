"""Search local definitions by intent, with a lexical fallback and optional local embeddings."""
import ast
import re
import httpx

from modai.core.graph import project_graph
from modai.models.semantic import semantic_search
from modai.security import redact, sensitive_path

CONCEPTS = (
    ("sum", "total", "subtotal", "amount", "topla", "tutar", "toplam", "fiyat", "calculate", "price"),
    ("auth", "login", "authenticate", "session", "signin", "oturum", "giriş", "kimlik"),
    ("save", "persist", "write", "store", "kaydet", "sakla", "yaz"),
    ("load", "read", "retrieve", "oku", "getir", "yükle"),
    ("check", "validate", "verify", "test", "assert", "doğrula", "denetle"),
    ("sort", "sorted", "order", "sırala"),
    ("remove", "delete", "clear", "sil", "temizle"),
)


def terms(text):
    words = set(re.findall(r"[^\W_]+", re.sub("([a-z])([A-Z])", r"\1 \2", text).casefold()))
    for i, group in enumerate(CONCEPTS):
        if any(word.startswith(k) for k in group for word in words):
            words.add(f"concept{i}")
    return words


def code_map(root, query, profile, settings=None, event=None, slot=None):
    graph = project_graph(root, "", profile, limit=600, full_edges=True)
    records = []
    keys = terms(query)
    for item in graph["matches"]:
        path = root / item["path"]
        if path.is_symlink() or sensitive_path(path, root, profile):
            continue
        try:
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            docs = {}
            if path.suffix == ".py":
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        docs[node.lineno] = (ast.get_docstring(node) or "")[:220]
            for symbol in item["symbols"]:
                name, pos = symbol.rsplit("@", 1)
                line = int(pos)
                body = " ".join(lines[line-1:line+4])[:320]
                doc = redact(f"{symbol} {item['path']} {docs.get(line, '')} {body}")
                weight = 3*len(keys & terms(name)) + len(keys & terms(doc))
                records.append((weight, doc, dict(path=item["path"], line=line, symbol=name,
                                                 description=redact(docs.get(line, ""))[:160], score=weight)))
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
    records.sort(key=lambda r: -r[0])
    out = dict(mode="lexical", scanned=len(records), limited=graph["limited"],
               matches=[row for n, _, row in records[:8] if n])
    if settings and records:
        candidates = {doc[:600]: row for _, doc, row in records[:32]}
        try:
            hits = semantic_search(settings, query, list(candidates), event, slot)
            if hits:
                out.update(mode="embedding", matches=[dict(candidates[h["text"]], cosine=h["score"]) for h in hits])
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, httpx.HTTPError) as exc:
            out["warning"] = redact(str(exc))[:150]
    return out

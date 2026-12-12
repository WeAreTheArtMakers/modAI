"""A deterministic Python repair task for the local model matrix."""
import subprocess
import sys
import tempfile
from pathlib import Path

TASK = (
    "Fix merge_ranges in intervals.py. Merge overlapping half-open intervals, keep "
    "touching intervals separate, and return a sorted list. Preserve the original input list. "
    "Only edit intervals.py. Read test_intervals.py and verify the fix."
)

BROKEN = '''def merge_ranges(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged
'''

PUBLIC_TEST = '''from intervals import merge_ranges


def test_adjacent_ranges():
    assert merge_ranges([(2, 4), (0, 2)]) == [(0, 2), (2, 4)]


def test_overlapping_ranges():
    assert merge_ranges([(1, 5), (3, 6)]) == [(1, 6)]
'''

# This driver stays outside the agent workspace. Use fresh Python processes for
# the before/after measurements so an imported module cannot survive an edit.
CHECK = '''from pathlib import Path
from runpy import run_path
merge_ranges = run_path("intervals.py")["merge_ranges"]
cases = [
    ([], []),
    ([(4, 8), (-2, 1), (1, 4)], [(-2, 1), (1, 4), (4, 8)]),
    ([(3, 4), (1, 7), (6, 9), (9, 10)], [(1, 9), (9, 10)]),
]
for intervals, expected in cases:
    original = list(intervals)
    assert merge_ranges(intervals) == expected
    assert intervals == original
Path('.checks-complete').touch()
'''


def prepare(workspace: Path) -> None:
    (workspace / "intervals.py").write_text(BROKEN, encoding="utf-8")
    (workspace / "test_intervals.py").write_text(PUBLIC_TEST, encoding="utf-8")


def check(workspace: Path) -> str:
    source = workspace / "intervals.py"
    public_test = workspace / "test_intervals.py"
    if source.is_symlink() or not source.is_file():
        return "MISSING_IMPLEMENTATION"
    if (public_test.is_symlink() or not public_test.is_file()
            or public_test.read_bytes() != PUBLIC_TEST.encode()):
        return "TEST_CHANGED"
    generated = {".benchmark_run", ".modai", ".pytest_cache", "__pycache__"}
    for entry in workspace.iterdir():
        if entry.name in generated and entry.is_dir() and not entry.is_symlink():
            continue
        if entry.name not in {"intervals.py", "test_intervals.py"}:
            return "UNEXPECTED_FILE"
    with tempfile.TemporaryDirectory(prefix="modai-acceptance-") as tmp:
        (Path(tmp) / source.name).write_bytes(source.read_bytes())
        try:
            result = subprocess.run([sys.executable, "-I", "-B", "-c", CHECK], cwd=tmp,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=10, check=False)
        except subprocess.TimeoutExpired:
            return "TIMEOUT"
        completed = result.returncode == 0 and (Path(tmp) / ".checks-complete").is_file()
    return "PASS" if completed else "FAIL"

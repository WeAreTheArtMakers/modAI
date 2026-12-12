"""A deterministic Python repair task for the local model matrix."""
from dataclasses import dataclass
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
'''




@dataclass(frozen=True)
class Fixture:
    task: str
    sources: dict[str, str]
    test_name: str
    test: str
    check: str


FIXTURES = {
    "repair": Fixture(TASK, {"intervals.py": BROKEN}, "test_intervals.py", PUBLIC_TEST, CHECK),
    "multi": Fixture(
        "Implement net_total(prices) in totals.py as the sum of all prices in cents. "
        "In receipt.py import and call net_total, then return the text 'Total: N cents' "
        "from render(prices), replacing N with the sum. Only edit totals.py and receipt.py. "
        "Read test_receipt.py and verify.",
        {"totals.py": "def net_total(prices):\n    return 0\n",
         "receipt.py": "def render(prices):\n    return 'Pending'\n"},
        "test_receipt.py",
        """from totals import net_total
from receipt import render


def test_receipt():
    assert net_total([20, 15]) == 35
    assert render([20, 15]) == 'Total: 35 cents'
""",
        """import totals
assert totals.net_total([]) == 0
assert totals.net_total([50, -7, 2]) == 45
import receipt
assert receipt.render([10, 2]) == 'Total: 12 cents'
# Re-import with a sentinel to check that the renderer delegates the calculation.
import sys
del sys.modules['receipt']
totals.net_total = lambda prices: 321
import receipt
assert receipt.render([1]) == 'Total: 321 cents'
"""),
    "compat": Fixture(
        "Extend greet(name) in greeting.py with a keyword-only prefix argument. "
        "Keep the old default 'Hello' and the old positional and name= calls. "
        "Return '<prefix>, <name>!' even for an empty prefix. Only edit greeting.py. "
        "Read test_greeting.py and verify.",
        {"greeting.py": "def greet(name):\n    return f'Hello, {name}!'\n"},
        "test_greeting.py",
        """from greeting import greet


def test_greet():
    assert greet('Ada') == 'Hello, Ada!'
    assert greet('Ada', prefix='Hi') == 'Hi, Ada!'
""",
        """from greeting import greet
assert greet('Ali') == greet(name='Ali') == 'Hello, Ali!'
assert greet('İpek', prefix='') == ', İpek!'
assert greet(name='Can', prefix='Selam') == 'Selam, Can!'
try:
    greet('Ada', 'Hi')
except TypeError:
    pass
else:
    raise AssertionError('prefix must be keyword-only')
"""),
}


def prepare(workspace: Path, scenario: str = "repair") -> None:
    fixture = FIXTURES[scenario]
    for name, content in fixture.sources.items():
        (workspace / name).write_text(content, encoding="utf-8")
    (workspace / fixture.test_name).write_text(fixture.test, encoding="utf-8")


def check(workspace: Path, scenario: str = "repair") -> str:
    fixture = FIXTURES[scenario]
    public_test = workspace / fixture.test_name
    if (public_test.is_symlink() or not public_test.is_file()
            or public_test.read_bytes() != fixture.test.encode()):
        return "TEST_CHANGED"
    generated = {".benchmark_run", ".modai", ".pytest_cache", "__pycache__"}
    for entry in workspace.iterdir():
        if entry.name in generated and entry.is_dir() and not entry.is_symlink():
            continue
        if entry.name not in fixture.sources and entry.name != fixture.test_name:
            return "UNEXPECTED_FILE"
    with tempfile.TemporaryDirectory(prefix="modai-acceptance-") as tmp:
        for name in fixture.sources:
            source = workspace / name
            if source.is_symlink() or not source.is_file():
                return "MISSING_IMPLEMENTATION"
            (Path(tmp) / name).write_bytes(source.read_bytes())
        driver = ("import sys\nfrom pathlib import Path\nsys.path.insert(0, '.')\n"
                  + fixture.check + "\nPath('.checks-complete').touch()\n")
        try:
            result = subprocess.run([sys.executable, "-I", "-B", "-c", driver], cwd=tmp,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=10, check=False)
        except subprocess.TimeoutExpired:
            return "TIMEOUT"
        completed = result.returncode == 0 and (Path(tmp) / ".checks-complete").is_file()
    return "PASS" if completed else "FAIL"

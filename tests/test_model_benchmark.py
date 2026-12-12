from scripts import repair_fixture
from scripts.benchmark_models import summarize


def test_python_repair_requires_correct_behavior_and_original_tests(tmp_path):
    repair_fixture.prepare(tmp_path)
    assert repair_fixture.check(tmp_path) == 'FAIL'
    (tmp_path / 'intervals.py').write_text('raise SystemExit(0)')
    assert repair_fixture.check(tmp_path) == 'FAIL'
    (tmp_path / 'intervals.py').write_text(repair_fixture.BROKEN.replace('start <=', 'start <'))
    assert repair_fixture.check(tmp_path) == 'PASS'
    (tmp_path / '.pytest_cache').mkdir()
    assert repair_fixture.check(tmp_path) == 'PASS'
    unexpected = tmp_path / 'intervals.js'
    unexpected.write_text('export const merge = () => []')
    assert repair_fixture.check(tmp_path) == 'UNEXPECTED_FILE'
    unexpected.unlink()
    (tmp_path / 'test_intervals.py').write_text('def test_pass(): pass')
    assert repair_fixture.check(tmp_path) == 'TEST_CHANGED'


def test_python_matrix_counts_failed_attempts_and_measures_only_passes():
    good = {'status': 'completed', 'verification': {'verdict': 'PASS'}, 'wall_seconds': 12,
            'first_write_seconds': 4, 'usage': {'local_tokens': 300},
            'python_repair': {'before': 'FAIL', 'after': 'PASS'}}
    runs = [good, {**good, 'python_repair': {'before': 'FAIL', 'after': 'FAIL'}},
            {**good, 'status': 'needs_attention'}, {'status': 'benchmark_error'}]
    result = summarize('lmstudio:local', runs, python_repair=True)
    assert (result['passed'], result['attempts']) == (1, 4)
    assert result['median_local_tokens'] == 300
    assert result['median_wall_seconds'] == 12
    assert summarize('model', runs[1:], python_repair=True)['median_wall_seconds'] is None


def test_multi_requires_delegation_and_compat_preserves_old_calls(tmp_path):
    repair_fixture.prepare(tmp_path, 'multi')
    assert repair_fixture.check(tmp_path, 'multi') == 'FAIL'
    (tmp_path / 'totals.py').write_text('def net_total(prices): return sum(prices)')
    receipt = tmp_path / 'receipt.py'
    receipt.write_text('def render(prices): return f"Total: {sum(prices)} cents"')
    assert repair_fixture.check(tmp_path, 'multi') == 'FAIL'
    receipt.write_text('from totals import net_total\ndef render(prices): return f"Total: {net_total(prices)} cents"')
    assert repair_fixture.check(tmp_path, 'multi') == 'PASS'
    compat = tmp_path / 'compat'
    compat.mkdir()
    repair_fixture.prepare(compat, 'compat')
    assert repair_fixture.check(compat, 'compat') == 'FAIL'
    greeting = compat / 'greeting.py'
    greeting.write_text('def greet(name, prefix="Hello"): return f"{prefix}, {name}!"')
    assert repair_fixture.check(compat, 'compat') == 'FAIL'
    greeting.write_text('def greet(name, *, prefix="Hello"): return f"{prefix}, {name}!"')
    assert repair_fixture.check(compat, 'compat') == 'PASS'


def test_model_scores_are_local_per_task_and_robust_to_corrupt_files(tmp_path, monkeypatch):
    from modai.models.scores import save_score, score_path, score_lines
    monkeypatch.setattr('pathlib.Path.home', lambda: tmp_path)
    name = 'lmstudio:google/gemma-4-e2b'
    result = dict(model=name, passed=1, attempts=2, median_wall_seconds=3.4, median_local_tokens=1500)
    save_score('multi', result)
    save_score('compat', {**result, 'passed': 0})
    assert score_lines(name, 'tr') == ['Çok dosyalı  1/2 · 3.4 s · 1,500 token', 'Geriye uyumluluk  0/2']
    score_path(name, 'multi').write_text('{')
    assert score_lines(name, 'en') == ['Compatibility  0/2']
    assert score_lines('other', 'en') == []

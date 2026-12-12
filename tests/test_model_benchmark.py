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

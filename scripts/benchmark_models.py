"""Sequential local-model timing matrix; no downloads or paid providers."""
import argparse
import json
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modai.models.scores import TASKS, save_score


def summarize(model, runs, *, python_repair=False):
    passed = [run for run in runs
              if run.get('status') == 'completed' and run.get('verification', {}).get('verdict') == 'PASS'
              and (not python_repair or run.get('python_repair') == {'before': 'FAIL', 'after': 'PASS'})]
    first = [run['first_write_seconds'] for run in passed if run.get('first_write_seconds') is not None]
    local_tokens = [run['usage']['local_tokens'] for run in passed if 'local_tokens' in run.get('usage', {})]
    return {'model': model, 'passed': len(passed), 'attempts': len(runs),
            'median_first_artifact_seconds': statistics.median(first) if first else None,
            'median_wall_seconds': statistics.median(run['wall_seconds'] for run in passed) if passed else None,
            'median_local_tokens': statistics.median(local_tokens) if local_tokens else None,
            'runs': runs}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', action='append', required=True, help='Ollama model or lmstudio:INSTANCE_ID; repeat for comparison')
    parser.add_argument('--repeat', type=int, default=1)
    fixtures = parser.add_mutually_exclusive_group()
    fixtures.add_argument('--scenario', choices=[*TASKS, 'all'])
    fixtures.add_argument('--python-repair', dest='scenario', action='store_const', const='repair', help='Run the same Python repair and independent checks for every model')
    fixtures.add_argument('--repair-fixture', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not 1 <= args.repeat <= 10:
        parser.error('--repeat must be between 1 and 10')
    root = args.output or Path(tempfile.mkdtemp(prefix='modai-model-matrix-'))
    root.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).resolve().parents[1]/'tests/benchmark_local.py'
    results = []
    for n, model in enumerate(args.model):
        scenarios = list(TASKS) if args.scenario == 'all' else [args.scenario]
        for scenario in scenarios:
            runs = []
            for repetition in range(args.repeat):
                suffix = f'-{scenario}' if args.scenario == 'all' else ''
                report = root / f'model-{n}{suffix}-run-{repetition}.json'
                argv = [sys.executable, str(script), '--model', model, '--no-visual-review', '--report', str(report)]
                if scenario:
                    argv.extend(['--scenario', scenario])
                if args.repair_fixture:
                    argv.append('--repair-fixture')
                result = subprocess.run(argv, check=False)
                if result.returncode or not report.is_file():
                    runs.append({'status': 'benchmark_error', 'exit_code': result.returncode})
                else:
                    runs.append(json.loads(report.read_text(encoding='utf-8')))
            summary = summarize(model, runs, python_repair=bool(scenario))
            if scenario:
                summary['scenario'] = scenario
                save_score(scenario, summary)
            results.append(summary)
    (root/'summary.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps({'output':str(root),'models':results}, indent=2))


if __name__ == '__main__':
    main()

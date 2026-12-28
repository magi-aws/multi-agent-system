"""Score predeclared development/holdout partitions from one fixed GPU session."""
import argparse
import importlib.util
import json
from pathlib import Path


def split(source, output, manifest):
    metadata = json.loads((source / 'comparison.json').read_text())
    if not metadata['complete']:
        raise ValueError('Cannot split an incomplete experiment')
    partitions = manifest['evaluation_partitions']
    expected = set(manifest['selected_ids'])
    covered = set()
    for partition in partitions.values():
        ids = partition['ids']
        if len(ids) != len(set(ids)) or covered & set(ids):
            raise ValueError('Evaluation partitions overlap or duplicate cases')
        covered.update(ids)
    if covered != expected:
        raise ValueError('Evaluation partitions must exactly cover the experiment')
    spec = importlib.util.spec_from_file_location('prompt_result_runner', Path(__file__).with_name('run.py'))
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    calls = [json.loads(line) for path in sorted(source.glob('shard-*/model-calls.jsonl'))
             for line in path.read_text().splitlines()]
    reports = {}
    for row in metadata['modes']:
        name = row['mode']
        report = json.loads((source / (name + '.json')).read_text())
        identifiers = [case['id'] for case in report['cases']]
        if len(identifiers) != len(set(identifiers)) or set(identifiers) != expected:
            raise ValueError('A variant has missing, unexpected or duplicate cases')
        reports[name] = report
    for partition_name, partition in partitions.items():
        folder = output / partition_name
        folder.mkdir(parents=True, exist_ok=False)
        ids = set(partition['ids'])
        summaries = []
        for mode, report in reports.items():
            rows = [row for row in report['cases'] if row['id'] in ids]
            mode_calls = [row for row in calls if row['mode'] == mode and row['case_id'] in ids]
            if len(mode_calls) != sum(row['model_calls'] for row in rows):
                raise ValueError('Case/model-call counts do not agree')
            summary = runner.summarize(mode, rows, mode_calls, len(ids))
            summary['false_success_ids'] = [row['id'] for row in rows if row['status'] == 'SUCCEEDED' and not row['passed']]
            summary['case_wall_seconds_sum'] = round(sum(row['elapsed_ms'] for row in rows) / 1000, 3)
            runner.save_json(folder / (mode + '.json'), summary)
            summaries.append({key: value for key, value in summary.items() if key != 'cases'})
        runner.save_json(folder / 'comparison.json', {
            'complete': True, 'modes': summaries, 'environment': metadata['environment'],
            'experiment_id': metadata['experiment_id'] + ':' + partition_name,
            'parent_experiment_id': metadata['experiment_id'], 'partition': partition})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    args = parser.parse_args()
    split(args.input, args.output, json.loads(args.manifest.read_text()))
    print('Saved separate development and holdout reports to', args.output)


if __name__ == '__main__':
    main()

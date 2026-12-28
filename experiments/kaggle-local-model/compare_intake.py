"""Select an Intake candidate using independent grades, not model self-reports."""
import argparse
import json
from pathlib import Path

from compare_harness import compare


def select(variants):
    baseline = next(row for row in variants if row['mode'] == 'full')
    eligible = [row for row in variants if row['mode'].startswith('full_intake_')
                and not row.get('unhandled_errors', 0)
                and row['passed'] > baseline['passed']
                and row['false_success_count'] <= baseline['false_success_count']
                and row['by_task'].get('generate', {}).get('passed', 0)
                    >= baseline['by_task'].get('generate', {}).get('passed', 0)]
    return max(eligible, key=lambda row: (row['passed'], -row['false_success_count'],
        row['by_task'].get('generate', {}).get('passed', 0), -row['case_wall_seconds_sum'],
        -row['model_calls']))['mode'] if eligible else None


def analyze(root):
    result = compare(root)
    for variant in result['variants']:
        report = json.loads((root / (variant['mode'] + '.json')).read_text())
        variant['by_suite'] = {}
        for name, rows in [('authored', [r for r in report['cases'] if r['id'].startswith('INTAKE-')]),
                           ('corpus', [r for r in report['cases'] if not r['id'].startswith('INTAKE-')])]:
            variant['by_suite'][name] = {'total': len(rows), 'passed': sum(r['passed'] for r in rows),
                'false_success_count': sum(r['status'] == 'SUCCEEDED' and not r['passed'] for r in rows)}
        variant['actual_model_calling_cases'] = sum(r.get('model_calls', 0) > 0 for r in report['cases'])
        variant['unhandled_errors'] = sum(r['status'] == 'ERROR' for r in report['cases'])
    result['selection_rule'] = 'Improve passes; do not reduce correct generations or increase false successes; then rank passes/false successes/generation/latency/calls.'
    result['selected_mode'] = select(result['variants'])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = analyze(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

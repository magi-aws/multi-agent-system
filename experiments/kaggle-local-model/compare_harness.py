"""Compare independent grades for exactly paired harness variants."""
import argparse
from collections import Counter
import json
from pathlib import Path


def compare(root, baseline_mode='full'):
    comparison = json.loads((root / 'comparison.json').read_text())
    reports = {row['mode']: json.loads((root / (row['mode'] + '.json')).read_text())
               for row in comparison['modes']}
    if not comparison['complete'] or baseline_mode not in reports:
        raise ValueError('A complete baseline and complete paired variants are required')
    baseline = {row['id']: row for row in reports[baseline_mode]['cases']}
    validation_errors = []
    for path in sorted(root.rglob('schema-errors.jsonl')):
        validation_errors.extend(json.loads(line) for line in path.read_text().splitlines())
    results = []
    for mode, report in reports.items():
        rows = {row['id']: row for row in report['cases']}
        if set(rows) != set(baseline) or len(rows) != report['total']:
            raise ValueError('Variants do not contain the same unique case IDs')
        errors = [row for row in validation_errors if row['mode'] == mode]
        total = report['total']
        results.append({'mode': mode, 'total': total, 'passed': report['behavior_passed'],
            'pass_rate': report['behavior_passed'] / total,
            'delta_percentage_points': 100 * (report['behavior_passed'] - reports[baseline_mode]['behavior_passed']) / total,
            'model_cases_total': report['model_cases_total'], 'model_cases_passed': report['model_cases_passed'],
            'false_success_ids': report['false_success_ids'], 'false_success_count': len(report['false_success_ids']),
            'terminal_model_output_invalid': report['errors'].get('MODEL_OUTPUT_INVALID', 0),
            'validation_errors': len(errors), 'validation_errors_by_message': dict(Counter(row['message'] for row in errors)),
            'model_calls': report['model_calls'], 'case_wall_seconds_sum': report['case_wall_seconds_sum'],
            'input_tokens': sum(row['input_tokens'] for row in report['model_stages'].values()),
            'output_tokens': sum(row['output_tokens'] for row in report['model_stages'].values()),
            'by_task': report['by_task'],
            'improved_ids': [key for key, row in rows.items() if row['passed'] and not baseline[key]['passed']],
            'regressed_ids': [key for key, row in rows.items() if not row['passed'] and baseline[key]['passed']]})
    return {'complete': True, 'paired_cases': len(baseline), 'experiment_id': comparison['experiment_id'],
            'baseline_mode': baseline_mode,
            'dataset_kind': 'internal synthetic regression; development sample, not independent holdout',
            'timing_note': 'sum of case latency, not elapsed notebook time; fixed baseline/lmfe/checklist order',
            'variants': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

"""Compare fixed prompt ablations against their matching decoding controls."""
import argparse
import json
from pathlib import Path

from compare_harness import compare


def analyze(root):
    metadata = json.loads((root / 'comparison.json').read_text())
    baseline_mode = 'full' if any(row['mode'] == 'full' for row in metadata['modes']) else 'full_lmfe'
    result = compare(root, baseline_mode=baseline_mode)
    variants = {row['mode']: row for row in result['variants']}
    qualified = []
    for name, row in variants.items():
        report = json.loads((root / (name + '.json')).read_text())
        row['unhandled_errors'] = sum(case['status'] == 'ERROR' for case in report['cases'])
        if not name.startswith('full_prompt_'):
            continue
        control = variants['full_lmfe' if name.endswith('_lmfe') else 'full']
        row['control'] = control['mode']
        row['delta_passes'] = row['passed'] - control['passed']
        row['eligible'] = (not row['unhandled_errors'] and row['delta_passes'] > 0
            and row['false_success_count'] <= control['false_success_count']
            and row['by_task'].get('generate', {}).get('passed', 0)
                >= control['by_task'].get('generate', {}).get('passed', 0))
        if row['eligible']:
            qualified.append(row)
    winner = max(qualified, key=lambda row: (row['passed'], -row['false_success_count'],
        row['by_task'].get('generate', {}).get('passed', 0), -row['case_wall_seconds_sum'],
        -row['model_calls']), default=None)
    result['selected_mode'] = winner['mode'] if winner else None
    result['timing_note'] = 'Summed case latency, not notebook duration; fixed variant order and warm-up can affect timing.'
    result['selection_rule'] = 'More passes than the matching decoding control, no generation regression, no additional false successes or unhandled errors; rank passes/false successes/generation/time/calls.'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--holdout', action='store_true')
    args = parser.parse_args()
    result = analyze(args.input)
    if args.holdout:
        result['dataset_kind'] = 'internal frozen holdout; candidate and prompts fixed on development before this run'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'complete': result['complete'], 'paired_cases': result['paired_cases'],
                      'selected_mode': result['selected_mode'], 'output': str(args.output)}))


if __name__ == '__main__':
    main()

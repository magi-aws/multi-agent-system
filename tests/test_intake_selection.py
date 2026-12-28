import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


class IntakeSelectionTests(unittest.TestCase):
    def test_high_score_cannot_hide_generation_regression_or_more_false_successes(self):
        root = Path(__file__).resolve().parents[1] / 'experiments/kaggle-local-model'
        with patch.object(sys, 'path', [str(root), *sys.path]):
            spec = importlib.util.spec_from_file_location('intake_selection', root / 'compare_intake.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        def row(mode, passed, generation, false_success, seconds=100):
            return {'mode': mode, 'passed': passed, 'by_task': {'generate': {'passed': generation}},
                    'false_success_count': false_success, 'case_wall_seconds_sum': seconds, 'model_calls': 30}
        control = row('full', 20, 10, 4)
        unsafe = row('full_intake_concise', 40, 20, 5)
        over_refusing = row('full_intake_evidence', 30, 9, 0)
        balanced = row('full_intake_hybrid', 28, 15, 2)
        self.assertEqual('full_intake_hybrid', module.select([control, unsafe, over_refusing, balanced]))
        self.assertIsNone(module.select([control, unsafe, over_refusing]))

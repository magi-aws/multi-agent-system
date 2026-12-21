import unittest

from d01_packet import SEMANTIC, TASKS, pending_final


class PendingFinalCoverageTest(unittest.TestCase):
    def test_prior_pass_does_not_become_a_final_review(self):
        row = {'id': 'example', 'revision': 3, 'student': {'files': {}},
               'gold': {'ready': True}, 'files': {'main.tf': 'example'},
               'views': {task: {'input': {}, 'target': {}} for task in TASKS}}
        review, detail = pending_final(row, {'verdict': 'PASS', 'reviewer': 'prior'})
        self.assertEqual(review['verdict'], 'PENDING')
        self.assertEqual(review['reviewer'], 'NOT_REVIEWED')
        self.assertIsNone(review['reviewed_at'])
        self.assertIsNone(review['model'])
        self.assertFalse(review['human_review'])
        self.assertFalse(review['final_review_complete'])
        self.assertTrue(all(value['status'] == 'PENDING' for value in review['task_availability'].values()))
        self.assertEqual(set(detail['semantic']), set(SEMANTIC))
        self.assertTrue(all(status == 'PENDING' for status, _ in detail['semantic'].values()))


if __name__ == '__main__':
    unittest.main()

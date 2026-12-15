"""Regression checks for manual Ruleset bypass review (no GitHub writes)."""
import unittest
from ci.release_guard import Rejected, verify_main_ruleset

RULESET = {'id': 29392466, 'name': 'protect-main-solo',
           'enforcement': 'active', 'target': 'branch',
           'conditions': {'ref_name': {'include': ['refs/heads/main'], 'exclude': []}}}
SHA = 'a' * 40
ENV = {'GITHUB_ACTOR': 'minna-antenna', 'APPROVED_COMMIT': SHA,
       'RULESET_BYPASS_CONFIRMATION': f'CONFIRM NO BYPASS ACTORS 29392466 {SHA}'}

class ManualRulesetReviewTest(unittest.TestCase):
    def test_missing_field_with_approval(self):
        verify_main_ruleset(RULESET, ENV)

    def test_missing_approval_rejected(self):
        with self.assertRaises(Rejected):
            verify_main_ruleset(RULESET, {**ENV, 'RULESET_BYPASS_CONFIRMATION': ''})

    def test_non_owner_rejected(self):
        with self.assertRaises(Rejected):
            verify_main_ruleset(RULESET, {**ENV, 'GITHUB_ACTOR': 'other'})

    def test_stale_commit_rejected(self):
        with self.assertRaises(Rejected):
            verify_main_ruleset(RULESET, {**ENV, 'APPROVED_COMMIT': 'b' * 40})

    def test_nonempty_list_rejected(self):
        with self.assertRaises(Rejected):
            verify_main_ruleset({**RULESET, 'bypass_actors': [{'actor_id': 1}]}, ENV)

    def test_null_rejected(self):
        with self.assertRaises(Rejected):
            verify_main_ruleset({**RULESET, 'bypass_actors': None}, ENV)

    def test_empty_list_with_approval(self):
        verify_main_ruleset({**RULESET, 'bypass_actors': []}, ENV)

    def test_wrong_ruleset_rejected(self):
        with self.assertRaises(Rejected):
            verify_main_ruleset({**RULESET, 'id': 1}, ENV)

    def test_inactive_ruleset_rejected(self):
        with self.assertRaises(Rejected):
            verify_main_ruleset({**RULESET, 'enforcement': 'disabled'}, ENV)

if __name__ == '__main__':
    unittest.main()

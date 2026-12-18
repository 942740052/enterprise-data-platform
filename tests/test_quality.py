"""Fail-closed checks on the dbt results consumed by the publication worker."""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "data"))
from quality import assess
from snapshot_errors import InputRejected


class QualityGateTest(unittest.TestCase):
    def setUp(self):
        self.rules = {"fields": {"name": "Fields", "guidance": "Check fields"}}
        self.model = {"unique_id": "model.demo.events", "status": "success"}
        self.check = {"unique_id": "test.demo.fields", "status": "pass", "failures": 0}

    def test_all_project_tests_are_registered(self):
        for project in (ROOT / "domains").glob("*/dbt"):
            with self.subTest(project=project.name):
                rules = json.loads((project / "quality.json").read_text(encoding="utf-8"))
                self.assertTrue(rules)
                self.assertEqual(set(rules), {path.stem for path in (project / "tests").glob("*.sql")})
                for rule in rules.values():
                    self.assertTrue(rule["name"].strip() and rule["guidance"].strip())

    def test_missing_skipped_duplicate_or_unrecognized_results_block_release(self):
        with self.assertRaises(InputRejected):
            assess({}, "demo", "events", [self.model])
        for invalid in ([], [self.check, self.check], [dict(self.check, status="skipped")],
                        [dict(self.check, failures=1)], [dict(self.check, failures=None)],
                        [dict(self.check, status="warn")], [dict(self.check, status="error")],
                        [self.check, dict(self.check, unique_id="test.demo.unregistered")]):
            with self.subTest(results=invalid):
                _, failure = assess(self.rules, "demo", "events", [self.model, *invalid])
                self.assertEqual(failure, "QUALITY_EVIDENCE_INVALID")

    def test_requires_model_success_and_passing_checks(self):
        for results in ([self.check], [self.check, dict(self.model, status="skipped")]):
            self.assertEqual(assess(self.rules, "demo", "events", results)[1], "BUILD_FAILED")
        passed, failure = assess(self.rules, "demo", "events", [self.model, self.check])
        self.assertIsNone(failure)
        self.assertEqual(passed[0][-2:], ("PASS", 0))
        failed, failure = assess(self.rules, "demo", "events", [
            dict(self.model, status="skipped"), dict(self.check, status="fail", failures=3)
        ])
        self.assertEqual(failure, "DBT_TEST_FAILED")
        self.assertEqual(failed[0][-2:], ("FAIL", 3))

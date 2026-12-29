import unittest

from ptbe.kb_placement_trial import placement_rule


class PlacementRuleTest(unittest.TestCase):
    def setUp(self):
        self.concept = {"code": "example", "title": "采矿设备", "summary": "采矿机械类别。", "domain_codes": ["engineering"], "source_codes": ["source"]}
        self.row = {"stable_code": "example", "partition": "10_existing_unplaced_concepts",
                    "queue_id": "item", "parent_or_endpoint": "directory",
                    "included_in_locked_denominator": False,
                    "current_recommendation": "current_version_registered_candidate_placement_pending",
                    "semantic_or_identity_gap": "设备与工序",
                    "evidence_locator_or_gap": [{"source_id": "source", "locator": "一个段落"}]}

    def rule(self, rows):
        return placement_rule(rows, self.concept, {"directory": ["机械"]})

    def test_one_supported_recommendation(self):
        rule = self.rule([self.row])
        self.assertEqual(rule["domains"], ["engineering"])
        self.assertIn("机械", rule["generated_reason"])
        self.assertIn("设备与工序", rule["generated_reason"])
        self.assertIn("采矿机械类别", rule["generated_reason"])

    def test_no_draft_without_summary(self):
        self.concept.pop("summary")
        with self.assertRaisesRegex(ValueError, "missing_summary"):
            self.rule([self.row])

    def test_ambiguous_or_incomplete_requires_manual_review(self):
        for rows in ([], [self.row, self.row], [dict(self.row, parent_or_endpoint="unknown")],
                     [dict(self.row, evidence_locator_or_gap=[])],
                     [dict(self.row, semantic_or_identity_gap="")],
                     [dict(self.row, included_in_locked_denominator=True)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.rule(rows)

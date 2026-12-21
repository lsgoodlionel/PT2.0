import unittest

from api.e4_alert_isolation import isolated_alert_project


class AlertIsolationTest(unittest.TestCase):
    def test_registered_team_name_shapes(self):
        for name in ("pt2_r29_i1_alerteng_df953b5e31",
                     "pt2_r29_i1_alertqa_14d8120295",
                     "pt2_r29_i1_alertux_57207e8632"):
            self.assertTrue(isolated_alert_project("test", name))

    def test_closed_outside_isolated_test(self):
        for name in ("pt2_r29_i1_alerteng_", "pt2_r29_i1_alertqa_wrong",
                     "pt2_r29_i1_alertux_57207e8632_extra", "pt2_r29_i1_other_57207e8632"):
            self.assertFalse(isolated_alert_project("test", name))
        self.assertFalse(isolated_alert_project("production", "pt2_r29_i1_alertqa_14d8120295"))
        self.assertFalse(isolated_alert_project("development", "pt2_r29_i1_alerteng_df953b5e31"))


if __name__ == "__main__":
    unittest.main()

import unittest

from scripts.ui_navigation_metrics import baseline_key, contains, evaluate_snapshots


def rect(left=0, top=0, right=100, bottom=30):
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def sample():
    return {
        "scenario": "last",
        "scale": 2,
        "target": rect(),
        "targetVisible": rect(),
        "targetOccluded": False,
        "label": rect(4, 4, 90, 26),
        "labelVisible": rect(),
        "labelOccluded": False,
        "viewport": rect(0, 0, 390, 844),
        "regionVisible": rect(),
        "selected": True,
        "cueVisible": True,
        "expected": {"route": "connection", "destination": "connection"},
        "actual": {"route": "connection", "destination": "connection"},
    }


def outcomes(s):
    return {f["check"]: f["observation"] for f in evaluate_snapshots([s])}


class NavigationMetricsTests(unittest.TestCase):
    def test_visible_and_selected(self):
        self.assertTrue(all(v == "pass" for v in outcomes(sample()).values()))

    def test_clipped_target_and_label(self):
        s = sample()
        s["targetVisible"] = rect(0, 0, 80, 30)
        s["labelVisible"] = rect(4, 4, 80, 26)
        self.assertEqual(outcomes(s)["target-visible"], "fail")
        self.assertEqual(outcomes(s)["label-visible"], "fail")

    def test_label_wider_than_region_needs_review(self):
        s = sample()
        s["label"] = rect(0, 0, 400, 30)
        self.assertEqual(outcomes(s)["label-visible"], "unmeasured")

    def test_partial_overlay_and_missing_inventory(self):
        s = sample()
        s["targetOccluded"] = True
        self.assertEqual(outcomes(s)["target-visible"], "fail")
        s["labelOccluded"] = None
        self.assertEqual(outcomes(s)["label-visible"], "unmeasured")

    def test_scrollport_clipping_is_not_window_overflow(self):
        s = sample()
        s["label"] = rect(0, 0, 150, 30)
        self.assertEqual(outcomes(s)["label-visible"], "fail")

    def test_selected_cue_and_route_are_independent(self):
        s = sample()
        s["selected"] = False
        s["cueVisible"] = False
        s["actual"]["route"] = "overview"
        for key in ("selected-announcement", "independent-cue", "transition-route"):
            self.assertEqual(outcomes(s)[key], "fail")
        self.assertEqual(outcomes(s)["transition-destination"], "pass")

    def test_missing_evidence(self):
        s = sample()
        s["targetVisible"] = None
        s["cueVisible"] = None
        del s["actual"]["route"]
        for key in ("target-visible", "independent-cue", "transition-route"):
            self.assertEqual(outcomes(s)[key], "unmeasured")

    def test_overflow_needs_scroll_fade_and_no_more(self):
        s = sample()
        s["overflow"] = {"overflowing": True, "scrollable": True, "fade": True, "more": False}
        self.assertEqual(outcomes(s)["overflow-affordance"], "pass")
        for key, value in [("scrollable", False), ("fade", False), ("more", True)]:
            old = s["overflow"][key]
            s["overflow"][key] = value
            self.assertEqual(outcomes(s)["overflow-affordance"], "fail")
            s["overflow"][key] = old

    def test_physical_pixel_rounding(self):
        self.assertTrue(contains(rect(), rect(0, 0, 100.1, 30), 2))
        self.assertFalse(contains(rect(), rect(0, 0, 100.3, 30), 2))

    def test_baseline_requires_same_viewport_scale_and_content(self):
        s = sample()
        s.update(owner="Provider", occurrence="tabs", platform="web", state="loaded",
                 source="web-rendered", contentKey="connection")
        before = baseline_key(evaluate_snapshots([s])[0])
        self.assertIsNotNone(before)
        for key, value in (("viewport", rect(0, 0, 40, 844)), ("scale", 1), ("contentKey", "translated")):
            changed = {**s, key: value}
            self.assertNotEqual(before, baseline_key(evaluate_snapshots([changed])[0]))
        s.pop("contentKey")
        self.assertIsNone(baseline_key(evaluate_snapshots([s])[0]))


if __name__ == "__main__":
    unittest.main()

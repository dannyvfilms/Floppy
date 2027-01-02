import unittest

from scripts.ui_choice_metrics import assess, menu_size


def peer(selected, cue=False, label=None):
    return {"state": ["aria-pressed", str(selected).lower()], "cue": {"visible": cue},
            "label": label, "hitBounds": {"w": 44, "h": 44}}


def snapshot(*peers):
    return {"peers": list(peers)}


class ChoiceMetricsTests(unittest.TestCase):
    def test_count_and_selection_transition(self):
        before = snapshot(peer(True, True), peer(False))
        after = snapshot(peer(False), peer(True, True))
        results = {r["check"]: r["status"] for r in assess(before, after)}
        self.assertEqual(results["segment_count"], "pass")
        self.assertEqual(results["exclusive_selected"], "pass")
        self.assertEqual(results["non_colour_cue"], "pass")
        self.assertEqual(results["selection_transition"], "pass")

    def test_missing_and_colour_only_evidence(self):
        self.assertEqual(assess(None)[0]["status"], "unmeasured")
        before = snapshot(peer(True), peer(False))
        after = snapshot(peer(False), peer(True))
        results = {r["check"]: r["status"] for r in assess(before, after)}
        self.assertEqual(results["non_colour_cue"], "unmeasured")
        after["peers"][0]["state"] = None
        results = {r["check"]: r["status"] for r in assess(before, after)}
        self.assertEqual(results["selection_transition"], "unmeasured")

    def test_incomplete_shape_evidence_requires_review(self):
        before = snapshot(peer(True), peer(False))
        after = snapshot(peer(False), peer(True))
        for snap, colors in [(before, ["blue", "white"]), (after, ["white", "blue"])]:
            for p, color in zip(snap["peers"], colors):
                p.update(shape=["same"], colors=[color])
        results = {r["check"]: r["status"] for r in assess(before, after)}
        self.assertEqual(results["non_colour_cue"], "review")

    def test_complete_text_only_paint_evidence(self):
        before = snapshot(peer(True), peer(False))
        after = snapshot(peer(False), peer(True))
        for snap, colors in [(before, ["blue", "white"]), (after, ["white", "blue"])]:
            snap["simplePaint"] = "same"
            for p, color in zip(snap["peers"], colors):
                p.update(shape=["same"], colors=[color])
        results = {r["check"]: r["status"] for r in assess(before, after)}
        self.assertEqual(results["non_colour_cue"], "block")
        after["simplePaint"] = "different"
        results = {r["check"]: r["status"] for r in assess(before, after)}
        self.assertEqual(results["non_colour_cue"], "review")

    def test_count_and_clipping(self):
        label = {"lines": [{"y": 1}], "clip": {"tag": "DIV"}, "naturalAdvance": 90, "available": 50}
        peers = [peer(i == 0, label=label) for i in range(5)]
        results = {r["check"]: r["status"] for r in assess(snapshot(*peers))}
        self.assertEqual(results["segment_count"], "warn")
        self.assertEqual(results["label_fit_0"], "block")
        label["clip"] = None
        label["lines"].append({"y": 2})
        self.assertEqual(assess(snapshot(peer(True, label=label)))[1]["status"], "warn")

    def test_menu_sizes_and_system_controls(self):
        for platform, height in [("ios", 44), ("android", 48), ("web", 34)]:
            self.assertEqual(menu_size(platform, height, 250, 250)["status"], "pass")
            self.assertEqual(menu_size(platform, height + 10, 250, 250)["status"], "warn")
        self.assertEqual(menu_size("ios", None, None, None, system=True)["status"], "review")
        self.assertEqual(menu_size("web", None, None, None)["status"], "unmeasured")


if __name__ == "__main__":
    unittest.main()

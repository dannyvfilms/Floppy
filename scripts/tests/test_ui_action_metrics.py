"""Action measurement boundary and provenance tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.ui_action_metrics import action_findings, target_minimum


def action(action_id="save", **fields):
    return dict(id=action_id, decision="form", active=True, visible=True, enabled=True,
                role="button", variant="filled", token="accentStrong", tokenResolved=True,
                destructive=False, primary=True, hitVerified=True,
                hitRect={"x": 0, "y": 0, "w": 32, "h": 32}, **fields)


def snapshot(actions, **fields):
    return dict(owner="Detail", occurrence="42", platform="web", scenario="390-fine",
                state="idle", source="web-rendered", viewport=[390, 844], pointer="fine",
                scale=1, inventoryComplete=True, actions=actions, **fields)


def result(s, check, base=None):
    return [r for r in action_findings(s, base) if r["check"] == check]


class ActionMetricsTests(unittest.TestCase):
    def test_verified_shared_sticky_target(self):
        a, b = action("top"), action("footer")
        for item in (a, b):
            item.update(hitTarget="sticky", command="save")
        a["visible"] = False
        rows = action_findings(snapshot([a, b]))
        self.assertFalse(any(r["check"] == "duplicate-target" for r in rows))
        self.assertEqual(next(r for r in rows if r["check"] == "accent-viewport")["actual"], 1)
        b["command"] = "delete"
        self.assertTrue(result(snapshot([a, b]), "duplicate-target"))

    def test_direct_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.json"
            path.write_text(json.dumps(snapshot([action()])), encoding="utf8")
            proc = subprocess.run([sys.executable, "scripts/ui_action_metrics.py", str(path)],  # noqa: S603
                                  capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(proc.stdout))

    def test_viewport_and_decision_are_independent(self):
        a, b = action(), action("footer")
        b["visible"] = False
        s = snapshot([a, b])
        self.assertEqual(result(s, "accent-viewport")[0]["status"], "pass")
        self.assertEqual(result(s, "accent-decision")[0]["status"], "fail")
        b["visible"] = True
        self.assertEqual(result(s, "accent-viewport")[0]["status"], "fail")
        b["decision"] = "other"
        self.assertEqual([r["status"] for r in result(s, "accent-decision")], ["pass", "pass"])

    def test_hidden_sticky_and_disabled_fill(self):
        a, b = action(), action("sheet")
        a["active"] = False
        b["enabled"] = False
        self.assertEqual(result(snapshot([a, b]), "accent-viewport")[0]["actual"], 1)
        b["hitTarget"] = "sticky"
        self.assertEqual(result(snapshot([b, b]), "accent-viewport")[0]["actual"], 1)
        b["tokenResolved"] = False
        self.assertEqual(result(snapshot([b]), "accent-viewport")[0]["status"], "unmeasured")

    def test_name_and_danger(self):
        a = action()
        a.update(iconOnly=True, nameResolved=True, name=" ")
        self.assertEqual(result(snapshot([a]), "icon-name")[0]["status"], "fail")
        a["name"] = "More"
        self.assertEqual(result(snapshot([a]), "icon-name")[0]["status"], "pass")
        a.update(destructive=True, confirmation=False, token="danger")
        self.assertEqual(result(snapshot([a]), "danger-confirmation")[0]["status"], "fail")
        a["confirmation"] = True
        self.assertEqual(result(snapshot([a]), "danger-confirmation")[0]["status"], "pass")

    def test_target_boundaries_and_clipping(self):
        for platform, width, pointer, primary, limit in [
            ("web", 599, "coarse", True, 32), ("web", 600, "coarse", True, 32),
            ("web", 390, "fine", False, 24), ("ios", 390, "fine", True, 44),
            ("android", 390, "fine", True, 48),
        ]:
            self.assertEqual(target_minimum(platform, [width, 844], pointer, primary), limit)
            for w, h, status in [(limit-1, limit, "fail"), (limit, limit-1, "fail"), (limit, limit, "pass")]:
                a = action()
                a.update(primary=primary, hitRect={"w": w, "h": h})
                s = snapshot([a])
                s.update(platform=platform, viewport=[width, 844], pointer=pointer)
                self.assertEqual(result(s, "target")[0]["status"], status)
                a["hitVerified"] = False
                self.assertEqual(result(s, "target")[0]["status"], "unmeasured")

    def test_coarse_default_does_not_block(self):
        for primary, width, expected in [(False, 23, "fail"), (False, 24, "pass"), (False, 44, "pass"),
                                         (True, 31, "fail"), (True, 32, "pass"), (True, 44, "pass")]:
            a = action()
            a.update(primary=primary, hitRect={"w": width, "h": 44})
            s = snapshot([a])
            s.update(viewport=[599, 844], pointer="coarse")
            self.assertEqual(result(s, "target")[0]["status"], expected)
            touch = result(s, "target-touch-default")[0]
            self.assertEqual(touch["action"], "none" if width == 44 else "warning")

    def test_width_series_and_dismissal(self):
        s = snapshot([action()])
        s["scale"] = 2
        for widths, status in [({"idle": 80, "busy": 80, "done": 80}, "pass"),
                               ({"idle": 80, "busy": 80.5, "done": 80}, "fail")]:
            s["widthSeries"] = [{"id": "save", "sameContext": True, "settled": True, "widths": widths}]
            self.assertEqual(result(s, "width")[0]["status"], status)
        s["widthSeries"] = [{"id": "save", "dismissed": True, "dismissalVerified": True}]
        self.assertEqual(result(s, "width")[0]["status"], "inapplicable")
        s["widthSeries"][0]["dismissalVerified"] = False
        self.assertEqual(result(s, "width")[0]["status"], "unmeasured")

    def test_baseline_and_partial_inventory(self):
        s = snapshot([action(), action("footer")])
        base = action_findings(snapshot([action()]))
        self.assertEqual(result(s, "accent-viewport", base)[0]["action"], "block")
        old = action_findings(s)
        self.assertEqual(result(s, "accent-viewport", old)[0]["action"], "existing_debt")
        s["inventoryComplete"] = False
        self.assertEqual(result(s, "accent-viewport")[0]["status"], "fail")
        s["actions"].pop()
        self.assertEqual(result(s, "accent-viewport")[0]["status"], "unmeasured")
        s["source"] = "configured"
        self.assertNotEqual(result(s, "accent-viewport", base)[0]["action"], "block")

    def test_label_proposals_and_reflow(self):
        a = action()
        a.update(label="x"*19, authoredCopy=True, labelFit="truncated")
        s = snapshot([a])
        self.assertEqual(result(s, "label-length-proposal")[0]["status"], "observed")
        s["labelCalibration"] = {"accepted": True, "revision": "accepted-revision", "slot": "button-label"}
        self.assertEqual(result(s, "label-length-proposal")[0]["action"], "warning")
        self.assertEqual(result(s, "label-fit")[0]["status"], "fail")
        a["labelFit"] = "wrapped"
        self.assertEqual(result(s, "label-fit")[0]["status"], "pass")
        a["authoredCopy"] = False
        self.assertEqual(result(s, "label-length-proposal"), [])


if __name__ == "__main__":
    unittest.main()

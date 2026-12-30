"""Heading ownership and geometry checks."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.ui_heading_metrics import heading_findings


def box(x, y, w, h):
    return {"x": x, "y": y, "w": w, "h": h}


def sample():
    return {
        "owner": "Library", "occurrence": "root", "platform": "web", "scenario": "840",
        "state": "loaded", "source": "web-rendered", "scale": 2, "settled": True,
        "pages": [{"id": "root", "active": True, "titleInventoryComplete": True,
                   "titles": [{"ownerId": "root", "active": True, "title": "Library"}]}],
        "headings": [{"id": "section", "active": True, "level": "section",
                      "lines": [box(0, 0, 100, 28)], "contentRect": box(0, 70, 300, 100),
                      "headingRect": box(0, 0, 300, 58), "innerWidth": 840, "direction": "ltr",
                      "actions": [{"kind": "contextual", "rect": box(200, 0, 60, 28),
                                   "labelRect": box(210, 4, 40, 20)}],
                      "supporting": [{"id": "subtitle", "visible": True, "lines": [box(0, 30, 100, 18)]}],
                      "supportInventoryComplete": True}],
    }


def check(data, name, baseline=None):
    return [r for r in heading_findings(data, baseline) if r["check"] == name]


class HeadingMetricsTests(unittest.TestCase):
    def test_title_owners_and_baseline(self):
        data = sample()
        page = data["pages"][0]
        page["titles"].append({"ownerId": "root", "active": True, "accessibleTitle": "Library"})
        self.assertEqual(check(data, "page-title-count")[0]["status"], "pass")
        base = heading_findings(data)
        page["titles"][1]["ownerId"] = "second"
        self.assertEqual(check(data, "page-title-count", base)[0]["action"], "block")
        self.assertEqual(check(data, "page-title-count", heading_findings(data))[0]["action"], "existing_debt")
        page["titles"] = []
        page["titleInventoryComplete"] = False
        self.assertEqual(check(data, "page-title-count")[0]["status"], "unmeasured")

    def test_sheets_and_hidden_history_do_not_count(self):
        data = sample()
        data["pages"] += [{"id": "sheet", "kind": "sheet", "active": True, "titles": []},
                          {"id": "history", "active": False, "titles": []}]
        self.assertEqual(len(check(data, "page-title-count")), 1)
        page = data["pages"][0]
        page["titles"][0].update(destinationId="settings", destinationVerified=True, repeatsDestination=True)
        self.assertEqual(check(data, "settings-repeat")[0]["status"], "fail")

    def test_support_and_group(self):
        data = sample()
        h = data["headings"][0]
        h["supporting"].append({"id": "caption", "visible": True, "lines": [box(0, 50, 100, 18)]})
        self.assertEqual(check(data, "support-count")[0]["status"], "fail")
        h["supporting"].pop()
        h["supporting"][0]["lines"].append(box(0, 48, 100, 18))
        self.assertEqual(check(data, "support-lines")[0]["status"], "fail")
        h["level"] = "page"
        self.assertEqual(check(data, "support-lines")[0]["status"], "review")
        h["level"] = "group"
        self.assertEqual(check(data, "group-subtitle")[0]["status"], "fail")

    def test_gaps_and_pixel_edges(self):
        data = sample()
        h = data["headings"][0]
        self.assertEqual(check(data, "following-gap")[0]["status"], "fail")
        h["actions"][0]["rect"] = box(200, 20.25, 60, 27.25)
        h["contentRect"] = box(0, 60, 300, 100)
        self.assertEqual(check(data, "following-gap")[0]["status"], "pass")
        h["contentRect"]["y"] += .5
        self.assertEqual(check(data, "following-gap")[0]["action"], "warning")

    def test_action_geometry_and_rtl(self):
        data = sample()
        h = data["headings"][0]
        self.assertEqual(check(data, "first-line-action")[0]["status"], "pass")
        h["actions"][0]["labelRect"]["y"] = 30
        self.assertEqual(check(data, "first-line-action")[0]["status"], "fail")
        h["direction"] = "rtl"
        h["lines"] = [box(200, 0, 100, 28)]
        h["actions"][0].update(rect=box(100, 0, 60, 28), labelRect=box(110, 4, 40, 20))
        self.assertEqual(check(data, "first-line-action")[0]["status"], "pass")
        h["actions"][0]["kind"] = "selector"
        h["innerWidth"] = 599
        h["actions"][0].update(ownLineVerified=True, rect=box(100, 32, 60, 28), labelRect=box(110, 36, 40, 20))
        self.assertEqual(check(data, "first-line-action")[0]["status"], "pass")

    def test_selector_scope_owner_and_size(self):
        data = sample()
        h = data["headings"][0]
        h["selector"] = {"scope": "page", "scopeVerified": True, "placement": "section",
                         "context": "statistics", "componentVerified": True, "component": "LocalPill",
                         "titleSize": 19, "referenceTitleSize": 20}
        for name in ("selector-scope", "selector-owner", "title-size"):
            self.assertEqual(check(data, name)[0]["status"], "fail", name)
        h["selector"]["scopeVerified"] = False
        self.assertEqual(check(data, "selector-scope")[0]["status"], "unmeasured")
        h["selector"]["context"] = "external-chart"
        self.assertEqual(check(data, "chart-heading")[0]["status"], "fail")

    def test_width_and_unsettled(self):
        data = sample()
        h = data["headings"][0]
        h["subtitlePlacement"] = "inline"
        for width, expected in [(839, "fail"), (840, "pass"), (1199, "pass"), (1200, "pass")]:
            h["innerWidth"] = width
            self.assertEqual(check(data, "subtitle-placement")[0]["status"], expected)
        data["settled"] = False
        self.assertTrue(all(r["action"] == "review" for r in heading_findings(data)))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.json"
            path.write_text(json.dumps(sample()), encoding="utf8")
            proc = subprocess.run([sys.executable, "scripts/ui_heading_metrics.py", str(path)],  # noqa: S603
                                  capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(proc.stdout))


if __name__ == "__main__":
    unittest.main()

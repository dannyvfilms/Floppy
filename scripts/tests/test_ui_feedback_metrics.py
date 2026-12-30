"""Empty-state and recovery measurement tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.ui_feedback_metrics import empty_cause, feedback_findings


def trace(**fields):
    return {"owner": "Library", "occurrence": "list", "platform": "web", "scenario": "390",
            "state": "loaded", "source": "web-rendered", "scale": 2, **fields}


def box(x, y, w, h):
    return {"x": x, "y": y, "w": w, "h": h}


def empty(**fields):
    return {"loaded": True, "permission": "allowed", "offline": False, "searchUntyped": False,
            "paginationExhausted": False, "filtersActive": True, "total": 5, "matched": 0,
            "presentation": "filter-empty", "slot": box(0, 0, 390, 600),
            "elements": [{"role": "secondary", "visible": True, "rect": box(95, 270, 200, 20)},
                         {"role": "clearFilters", "visible": True, "rect": box(145, 310, 100, 20)}],
            "clear": {"beforeFilters": True, "afterFilters": False, "beforeMatched": 0,
                      "afterMatched": 5, "sameData": True, "command": "clearFilters"}, **fields}


def rows(t, check, base=None):
    return [r for r in feedback_findings(t, base) if r["check"] == check]


class FeedbackTests(unittest.TestCase):
    def test_causes_and_permission(self):
        e = empty()
        self.assertEqual(empty_cause(e), "filter-empty")
        self.assertEqual(empty_cause(e | {"total": 0, "filtersActive": False}), "first-use")
        for field, value, cause in [("offline", True, "offline"), ("permission", "denied", "denied"),
                                    ("loaded", False, "loading"), ("searchUntyped", True, "search-untyped"),
                                    ("paginationExhausted", True, "pagination"), ("total", None, "unknown")]:
            self.assertEqual(empty_cause(e | {field: value}), cause)
        self.assertEqual(empty_cause(e | {"matched": 1}), "nonempty")

    def test_empty_geometry_and_clear(self):
        e = empty()
        self.assertEqual(rows(trace(empty=e), "center")[0]["status"], "pass")
        self.assertEqual(rows(trace(empty=e), "clear-outcome")[0]["status"], "pass")
        e["elements"][0]["rect"]["y"] -= 1
        self.assertEqual(rows(trace(empty=e), "center")[0]["action"], "warning")
        e["clear"]["afterMatched"] = 0
        self.assertEqual(rows(trace(empty=e), "clear-outcome")[0]["action"], "warning")

    def test_first_use_gaps_and_width(self):
        elements = [{"role": role, "visible": True, "rect": box(15, y, 360, h)}
                    for role, y, h in [("icon", 210, 40), ("sectionTitle", 262, 20),
                                       ("secondary", 286, 30), ("secondaryAction", 332, 28)]]
        elements[0].update(size=40, token="muted")
        e = empty(total=0, filtersActive=False, presentation="first-use", elements=elements,
                  slot=box(0, 0, 390, 570))
        self.assertEqual(rows(trace(empty=e), "gaps")[0]["status"], "pass")
        self.assertEqual(rows(trace(empty=e), "max-width")[0]["status"], "pass")
        elements[0]["rect"]["w"] = 380
        self.assertEqual(rows(trace(empty=e), "max-width")[0]["status"], "fail")

    def test_refresh_continuity_and_debt(self):
        good = trace(frames=[{"ms": 0, "items": [1], "blank": False}, {"ms": 200, "blank": False}],
                     transition={"refresh": True, "completeFrames": True})
        bad = {**good, "frames": [good["frames"][0], {"ms": 200, "blank": True}]}
        base = feedback_findings(good)
        self.assertEqual(rows(bad, "refresh-blank", base)[-1]["action"], "block")
        self.assertEqual(rows(bad, "refresh-blank", feedback_findings(bad))[-1]["action"], "existing_debt")
        bad["transition"]["completeFrames"] = False
        self.assertEqual(rows(bad, "continuity")[0]["status"], "unmeasured")

    def test_delay_and_skeleton(self):
        t = trace(frames=[{"ms": 399, "layout": "unknown", "spinner": False},
                          {"ms": 400, "layout": "unknown", "spinner": True, "loadingLabel": True,
                           "firstEligible": True}], transition={"start": 0, "completeFrames": True})
        self.assertEqual([r["status"] for r in rows(t, "unknown-loading")], ["pass", "pass"])
        t["frames"][0]["spinner"] = True
        self.assertEqual(rows(t, "unknown-loading")[0]["status"], "fail")
        t["frames"] = [{"ms": 10, "layout": "known", "phase": "loading",
                        "skeleton": {"muted": True, "matchesFinalSlot": True}}]
        self.assertEqual(rows(t, "known-loading")[0]["status"], "pass")

    def test_anchor_scroll_and_sibling(self):
        t = trace(frames=[{"ms": 0, "anchors": [{"id": "row", "rect": box(0, 100, 80, 20), "scrollOffset": 0}]},
                          {"ms": 20, "anchors": [{"id": "row", "rect": box(0, 80, 80, 20), "scrollOffset": 20,
                                                  "unchanged": True}]}],
                  transition={"unchangedData": True, "intentionalExpansion": False, "completeFrames": True,
                              "siblings": [{"id": "notes", "controlResponse": "v1", "failedResponse": "v1",
                                            "controlVisible": True, "failedVisible": True,
                                            "controlEnabled": True, "failedEnabled": True}]})
        self.assertEqual(rows(t, "anchor")[0]["status"], "pass")
        t["frames"][1]["anchors"][0]["rect"]["y"] += .5
        self.assertEqual(rows(t, "anchor")[0]["status"], "fail")
        self.assertEqual(rows(t, "sibling")[0]["status"], "pass")

    def test_local_errors_and_recovery(self):
        field = {"id": "a", "kind": "field", "field": "name", "afterField": "name",
                 "fieldRect": box(0, 10, 100, 20), "rect": box(0, 30, 100, 20),
                 "borderToken": "danger", "iconSize": 14, "textToken": "dangerText"}
        request = {"id": "b", "kind": "request", "rect": box(0, 0, 100, 10),
                   "formFirstRect": box(0, 10, 100, 20), "retryCount": 1, "modal": False}
        t = trace(frames=[{"ms": 0, "errors": [field, request],
                           "sections": [{"id": "provider", "state": "empty", "fillable": False}]}],
                  transition={"completeFrames": True},
                  recovery={"failedOperation": "load", "retriedOperation": "load", "retryCount": 1})
        for check in ("field-error", "error-style", "request-error", "optional-empty", "retry"):
            self.assertEqual(rows(t, check)[0]["status"], "pass", check)
        field["afterField"] = "other"
        self.assertEqual(rows(t, "field-error")[0]["status"], "fail")

    def test_direct_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            path.write_text(json.dumps(trace(empty=empty())), encoding="utf8")
            proc = subprocess.run([sys.executable, "scripts/ui_feedback_metrics.py", str(path)],  # noqa: S603
                                  capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(proc.stdout))


if __name__ == "__main__":
    unittest.main()

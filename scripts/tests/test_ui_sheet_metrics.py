"""Focused checks for sheet ownership, placement and transitions."""

import unittest

from scripts.ui_sheet_metrics import report, sheet_findings, transition_findings


def rect(x=0, y=0, w=100, h=40):
    return {"x": x, "y": y, "w": w, "h": h}


def snapshot(**changes):
    return {
        "phase": "root", "level": 0, "platform": "web", "presenter": "RatingSheet",
        "visible": True, "title": {"text": "Rankings", "key": "rank.title", "rect": rect()},
        "subtitle": None, "header": rect(w=300, h=60),
        "backs": [], "close": {"owner": "presenter", "rect": rect(x=250)},
        "bodyBacks": [], "headings": [], "rail": {"owner": "none"},
        "viewport": {"w": 390, "h": 844}, "scroll": rect(y=60, w=300, h=600),
        "actions": [], "actionAlignment": "end", "filter": "All time",
        "anchor": {"key": "row-4", "offset": -8},
    } | changes


def status(findings, key):
    return next(f["status"] for f in findings if f["check"] == key)


class SheetTests(unittest.TestCase):
    def test_back_ownership(self):
        for level, backs, expected in (
            (0, [], "pass"), (1, [{"owner": "presenter"}], "pass"),
            (2, [{"owner": "presenter"}], "pass"), (0, [{"owner": "presenter"}], "block"),
            (1, [], "block"), (1, [{"owner": "body"}], "block"),
            (1, [{"owner": "presenter"}, {"owner": "body"}], "block"),
        ):
            with self.subTest(level=level, backs=backs):
                self.assertEqual(status(sheet_findings(snapshot(level=level, backs=backs)), "back_count"), expected)
        self.assertEqual(status(sheet_findings(snapshot(bodyBacks=[{"owner": "body"}])), "body_back"), "block")

    def test_title_identity(self):
        for heading, expected in (
            ({"key": "rank.title", "scope": "sheet", "text": "Rankings"}, "block"),
            ({"key": "chart.question", "scope": "chart", "text": "Rankings"}, "pass"),
            ({"text": "Rankings"}, "review"),
            ({"key": "section.other", "scope": "sheet", "text": "Recent"}, "pass"),
            ({"key": "rank.title", "scope": "sheet", "visible": False}, "pass"),
        ):
            with self.subTest(heading=heading):
                self.assertEqual(status(sheet_findings(snapshot(headings=[heading])), "duplicate_title"), expected)

    def test_subtitle_and_alignment(self):
        for lines, close_y, expected in ((1, 0, "pass"), (2, 0, "block"), (None, 0, "unmeasured")):
            s = snapshot(subtitle={"text": "All time", "lines": lines},
                         close={"owner": "presenter", "rect": rect(x=250, y=close_y)},
                         headerReference={"closeCenterFromTop": 20, "titleCenterFromTop": 20})
            self.assertEqual(status(sheet_findings(s), "subtitle_lines"), expected)
        shifted = snapshot(subtitle={"text": "All time", "lines": 1},
                           close={"owner": "presenter", "rect": rect(x=250, y=10)},
                           headerReference={"closeCenterFromTop": 20})
        self.assertEqual(status(sheet_findings(shifted), "subtitle_shift"), "block")
        self.assertEqual(status(sheet_findings(snapshot(close={"owner": "presenter", "rect": rect(y=70)})),
                                "header_alignment"), "block")

    def test_actions(self):
        copy = {"key": "copy", "owner": "presenter", "inScroll": False, "visible": True,
                "token": "doc.on.doc", "visualOrder": 0, "axOrder": 4}
        share = {"key": "share", "owner": "presenter", "inScroll": False, "visible": True,
                 "token": "square.and.arrow.up", "visualOrder": 1, "axOrder": 5}
        valid = sheet_findings(snapshot(actions=[copy, share]))
        self.assertEqual(status(valid, "visualOrder:share"), "pass")
        self.assertEqual(status(valid, "axOrder:share"), "pass")
        for changes, check, expected in (
            ({"inScroll": True}, "action_owner:copy", "block"),
            ({"visible": False}, "action_visible:copy", "block"),
            ({"token": "wrong"}, "action_image:copy", "warn"),
            ({"disabled": True, "activationBlocked": False}, "disabled:copy", "block"),
            ({"disabled": True, "activationBlocked": True}, "disabled:copy", "pass"),
            ({"visualOrder": 2}, "visualOrder:share", "warn"),
        ):
            findings = sheet_findings(snapshot(actions=[copy | changes, share]))
            self.assertEqual(status(findings, check), expected)

    def test_rail_and_bounds(self):
        self.assertEqual(status(sheet_findings(snapshot(platform="ios", rail=None)), "rail"), "unmeasured")
        rail = {"owner": "system", "contentRect": rect(x=300, w=80, h=600),
                "closeRect": rect(x=300, w=80), "actionsRect": rect(x=300, y=560, w=80)}
        action = {"key": "copy", "owner": "rail", "inScroll": False, "visible": True, "token": "doc.on.doc"}
        self.assertEqual(status(sheet_findings(snapshot(platform="ios", rail=rail, actions=[action])),
                                "rail_placement"), "pass")
        wrong = rail | {"actionsRect": rect(x=300, y=200, w=80)}
        self.assertEqual(status(sheet_findings(snapshot(platform="ios", rail=wrong)), "rail_placement"), "block")
        self.assertEqual(status(sheet_findings(snapshot(scroll=rect(y=800, h=100))), "scroll_bounds"), "block")

    def test_transitions_and_baseline(self):
        root = snapshot()
        returned = snapshot(phase="return")
        closed = {"phase": "close", "visible": False}
        findings = transition_findings([root, returned, closed])
        self.assertEqual(status(findings, "back_restore"), "pass")
        self.assertEqual(status(findings, "close_all"), "pass")
        wrong = returned | {"anchor": {"key": "row-1", "offset": 0}, "filter": "Last month"}
        self.assertEqual(status(transition_findings([root, wrong]), "back_restore"), "block")
        self.assertEqual(status(transition_findings([root, {"phase": "close", "visible": True}]), "close_all"), "block")
        self.assertEqual(status(transition_findings([root]), "back_restore"), "unmeasured")
        base = report([root, returned, closed])
        broken = snapshot(bodyBacks=[{"owner": "body"}])
        self.assertEqual(status(report([broken], base)["findings"], "body_back"), "block")
        self.assertEqual(status(report([broken], report([broken]))["findings"], "body_back"), "existing_debt")
        self.assertEqual(status(report([broken])["findings"], "body_back"), "review")


if __name__ == "__main__":
    unittest.main()

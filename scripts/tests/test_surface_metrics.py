"""Tests for measured row copy and layout checks."""

import unittest

from scripts.surface_metrics import (
    compare_rows,
    graphemes,
    measured_rows,
    row_copy_findings,
    row_layout_findings,
    rows_exit_code,
)


def row(**changes):
    result = {
        "name": "settings.preference",
        "owner": "GroupedRow",
        "slot": "detail",
        "variant": "ordinary",
        "platform": "web",
        "viewportWidth": 390,
        "textScale": 1,
        "provenance": "authored",
        "valuePresent": True,
        "detail": {"text": "Short detail", "lines": [1], "naturalLines": [1], "clipped": False},
        "labelAdvance": 60,
        "labelValueWidth": 100,
        "valuePlacement": "inline",
    }
    return result | changes


def status(findings, check):
    return next(f["status"] for f in findings if f["check"] == check)


class DetailTests(unittest.TestCase):
    def test_authored_wrap_and_fit(self):
        for lines, natural, expected in (([1, 2], [1, 2], "block"), ([1], [1, 2], "block"),
                                         ([1], [1], "pass")):
            with self.subTest(lines=lines, natural=natural):
                detail = {"text": "Wide words", "lines": lines, "naturalLines": natural, "clipped": False}
                findings = row_copy_findings(row(detail=detail))
                self.assertEqual(status(findings, "detail_single_line"), expected)

    def test_clipping_and_explicit_newlines(self):
        for text, clipped, expected in (("Last word", True, "detail_clipping"),
                                        ("Two\nfacts", False, "detail_single_line"),
                                        ("One fact", False, "detail_single_line")):
            detail = {"text": text, "lines": [1], "naturalLines": [1], "clipped": clipped}
            findings = row_copy_findings(row(detail=detail))
            self.assertEqual(status(findings, expected), "pass" if text == "One fact" else "block")

    def test_count_advisory_and_graphemes(self):
        self.assertEqual(graphemes("e\u0301👨‍👩‍👧‍👦"), 2)
        for count, present, expected in ((25, True, "pass"), (26, True, "warn"),
                                         (45, False, "pass"), (46, False, "warn")):
            detail = {"text": "i" * count, "lines": [1], "naturalLines": [1], "clipped": False}
            findings = row_copy_findings(row(detail=detail, valuePresent=present))
            self.assertEqual(status(findings, "graphemes"), expected)
            self.assertEqual(rows_exit_code(compare_rows(measured_rows([row(detail=detail)]), [])), 0)

    def test_allowed_wrap_and_diagnostic_width(self):
        detail = {"text": "Long detail", "lines": [1, 2], "naturalLines": [1, 2], "clipped": False}
        for changes, expected in (({"provenance": "user"}, "pass"), ({"provenance": "translated"}, "pass"),
                                  ({"textScale": 2}, "pass"), ({"viewportWidth": 320}, "warn")):
            findings = row_copy_findings(row(detail=detail, **changes))
            self.assertEqual(status(findings, "detail_single_line"), expected)

    def test_missing_and_excluded(self):
        self.assertEqual(status(row_copy_findings(row(detail=None)), "detail"), "unmeasured")
        self.assertEqual(status(row_copy_findings(row(owner="Footer")), "ownership"), "excluded")
        detail = {"text": "Full", "lines": [1], "clipped": False}
        self.assertEqual(status(row_copy_findings(row(detail=detail)), "detail_fit"), "unmeasured")
        self.assertEqual(status(row_copy_findings(row(provenance=None)), "provenance"), "review")

    def test_authored_stacked_facts_at_diagnostic_width(self):
        detail = {"text": "First fact\nSecond fact"}
        findings = row_copy_findings(row(detail=detail, viewportWidth=320))
        self.assertEqual(status(findings, "detail_single_line"), "block")
        self.assertEqual(status(findings, "detail_fit"), "unmeasured")

    def test_value_placement(self):
        for advance, placement, expected in ((60, "inline", "pass"), (61, "inline", "warn"),
                                             (61, "below", "pass"), (59, "inline", "pass")):
            findings = row_copy_findings(row(labelAdvance=advance, valuePlacement=placement))
            self.assertEqual(status(findings, "value_placement"), expected)
        android = row(platform="android", variant="supporting", valuePlacement="below")
        self.assertEqual(status(row_copy_findings(android), "supporting_value"), "pass")

    def test_baseline(self):
        detail = {"text": "Wrap", "lines": [1, 2], "naturalLines": [1, 2], "clipped": False}
        current = measured_rows([row(detail=detail)])
        base = measured_rows([row()])
        self.assertEqual(rows_exit_code(compare_rows(current, base)), 1)
        self.assertEqual(rows_exit_code(compare_rows(measured_rows([row(detail=detail)]), current)), 0)
        self.assertEqual(rows_exit_code(compare_rows(measured_rows([row(detail=detail)]), [])), 0)

    def test_fact_baseline_matches_across_copy_and_layout(self):
        fact = row(variant="fact", label={"lines": [1]}, value={"lines": [1]}, layout={"rowHeight": 42})
        wrapped = fact | {"detail": {"text": "First\nSecond", "lines": [1, 2],
                                      "naturalLines": [1, 2], "clipped": False}}
        base = measured_rows([fact])
        self.assertEqual(rows_exit_code(compare_rows(measured_rows([wrapped]), base)), 1)
        old_debt = measured_rows([wrapped])
        self.assertEqual(rows_exit_code(compare_rows(measured_rows([wrapped]), old_debt)), 0)


class EditorTests(unittest.TestCase):
    def test_editor_columns(self):
        layout = {"groupOwner": "RowGroup", "labelColumnWidth": 104, "valueAlignment": "left",
                  "hasLead": False, "rowHeight": 42}
        for changes, expected in (({}, "pass"), ({"labelColumnWidth": 100}, "block"),
                                  ({"hasLead": True}, "block"), ({"valueAlignment": "right"}, "block"),
                                  ({"rowHeight": 50}, "block")):
            findings = row_layout_findings(row(variant="editor", viewportWidth=1024, layout=layout | changes))
            self.assertEqual(findings[0]["status"], expected)

    def test_breakpoint_and_large_text(self):
        for width in (1023, 1024):
            layout = {"valuePlacement": "inline", "groupOwner": "RowGroup", "labelColumnWidth": 104,
                      "valueAlignment": "left", "hasLead": False, "rowHeight": 58}
            findings = row_layout_findings(row(variant="editor", viewportWidth=width, textScale=2, layout=layout))
            self.assertEqual(findings[0]["status"], "pass")

    def test_multiline_accessory(self):
        label = {"lines": [{"y": 10, "h": 20}, {"y": 30, "h": 20}]}
        for center, expected in ((20, "pass"), (12, "pass"), (40, "block"), (5, "block")):
            findings = row_layout_findings(row(label=label, layout={"leading": {"y": center - 5, "h": 10}}))
            self.assertEqual(status(findings, "leading_first_line"), expected)


if __name__ == "__main__":
    unittest.main()

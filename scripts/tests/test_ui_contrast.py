"""Contrast boundary, paint composition and regression identity probes."""
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from scripts.ui_contrast import color, contrast_findings, luminance, measure, over


def observation(kind="text", **kw):
    return {"rule": "F-COLOR.2", "owner": "Library", "occurrence": "filter",
            "platform": "web", "scenario": "390-light", "state": "selected",
            "source": "web-computed", "kind": kind, "font_size": 16,
            "font_weight": 400, "complete": True, **kw}


def points(kind, **paint):
    sides = ("inner", "outer") if kind == "border" else (None,)
    return [{"location": side or "glyph", "covered": True, "side": side, **paint} for side in sides]


def exact(kind, ratio, **kw):
    backdrop = (Decimal(str(ratio)) - 1) * Decimal(".05")
    return observation(kind, points=points(kind, foreground_luminance="0",
                                           backdrop_luminance=str(backdrop)), **kw)


def colors(kind, fg, bg, **kw):
    return observation(kind, points=points(kind, foreground=fg, layers=[{"background": bg}]), **kw)


class ContrastTests(unittest.TestCase):
    def test_unsupported_paint_at_each_level(self):
        for metadata in ({"color_space": "display-p3"}, {"blend_mode": "multiply"},
                         {"composite_operation": "xor"}, {"filter": "blur(2px)"}):
            for level in ("sample", "point", "layer"):
                sample = colors("text", "#fff", "#000")
                target = sample if level == "sample" else sample["points"][0] if level == "point" else sample["points"][0]["layers"][0]
                target.update(metadata)
                self.assertEqual(measure(sample)["observation"], "unmeasured", (metadata, level))
        sample = colors("text", "#777", "#fff")
        sample["points"].append({"location": "other", "covered": True, "color_space": "display-p3"})
        self.assertEqual(measure(sample)["observation"], "fail")

    def test_direct_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.json"
            path.write_text(json.dumps([colors("text", "#111", "#fff")]), encoding="utf8")
            proc = subprocess.run([sys.executable, "scripts/ui_contrast.py", "--measured", str(path)],  # noqa: S603
                                  capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(proc.stdout)[0]["observation"], "pass")

    def test_paired_limits_all_roles_and_scenarios(self):
        for kind, size, limit in [("text", 16, "4.5"), ("text", 24, "3"),
                                  ("icon", 16, "3"), ("border", 16, "3")]:
            for scenario, delta in [("settings", ".001"), ("library-selected", ".1"),
                                    ("home-overlay", ".01")]:
                for sign in (-1, 0, 1):
                    ratio = Decimal(limit) + sign * Decimal(delta)
                    sample = exact(kind, ratio, font_size=size, scenario=scenario)
                    result = measure(sample)
                    self.assertEqual(result["observation"], "fail" if sign < 0 else "pass",
                                     (kind, size, scenario, ratio))

    def test_real_srgb_samples_and_linearization(self):
        for kind, fg, bg, expected in [
            ("text", "#777777", "#ffffff", "fail"), ("text", "#767676", "#ffffff", "pass"),
            ("text", "#111827", "#ffffff", "pass"), ("text", "#f3f4f6", "#212529", "pass"),
            ("icon", "#959595", "#ffffff", "fail"), ("icon", "#949494", "#ffffff", "pass"),
            ("border", "#959595", "#ffffff", "fail"), ("border", "#949494", "#ffffff", "pass"),
        ]:
            self.assertEqual(measure(colors(kind, fg, bg))["observation"], expected)
        self.assertAlmostEqual(luminance(color("#777777")), 0.1844749945, places=9)
        self.assertAlmostEqual(measure(colors("text", "#777777", "#ffffff"))["worst"]["ratio"],
                               4.47808945, places=7)

    def test_large_text_and_unknown_classification(self):
        for size, weight, expected in [(20, 400, "fail"), (20, 700, "pass"),
                                       (24, 400, "pass"), (18, 700, "fail")]:
            self.assertEqual(measure(exact("text", "3.4", font_size=size, font_weight=weight))["observation"],
                             expected)
        unknown = exact("text", "3.4", font_size=None)
        self.assertEqual(measure(unknown)["observation"], "review")
        for ratio, expected in [("2.999", "fail"), ("4.5", "pass")]:
            self.assertEqual(measure(exact("text", ratio, font_size=None))["observation"], expected)
        native = exact("text", "3.4", platform="ios", font_size=24)
        self.assertEqual(measure(native)["observation"], "review")
        native["font_conversion"] = "verified CSS equivalent"
        self.assertEqual(measure(native)["observation"], "pass")

    def test_covered_patch_and_decorative_rule(self):
        for kind in ("text", "icon", "border"):
            limit = Decimal("4.5") if kind == "text" else Decimal(3)
            sample = exact(kind, limit + Decimal(".1"))
            low = exact(kind, limit - Decimal(".01"))["points"][0]
            sample["points"].append(low)
            self.assertEqual(measure(sample)["observation"], "fail")
            low["covered"] = False
            self.assertEqual(measure(sample)["observation"], "pass")
        rule = colors("border", "#cccccc", "#ffffff", excluded="decorative divider")
        self.assertEqual(measure(rule)["observation"], "excluded")
        rule.pop("excluded")
        self.assertEqual(measure(rule)["observation"], "fail")

    def test_composited_tint_and_ancestor_opacity(self):
        self.assertEqual(over(color("rgba(0,0,0,0.5)"), color("#ffffff")), (127.5, 127.5, 127.5, 1))
        sample = observation(points=points("text", foreground="#000000", layers=[
            {"background": "#ffffff", "opacity": .3}, {"background": "#ffffff"}]))
        result = measure(sample)
        self.assertEqual(result["observation"], "fail")
        self.assertEqual(result["worst"]["foreground"], (178.5, 178.5, 178.5))
        sample = observation(points=points("text", foreground="#000000", layers=[
            {"background": "rgba(0,0,0,.5)"}, {"background": "#ffffff"}]))
        self.assertEqual(measure(sample)["observation"], "pass")

    def test_incomplete_samples_and_border_sides(self):
        sample = colors("border", "#000000", "#ffffff")
        sample["points"].pop()
        self.assertEqual(measure(sample)["observation"], "unmeasured")
        sample = exact("text", "4.499")
        sample["complete"] = False
        self.assertEqual(measure(sample)["observation"], "fail")
        sample["points"][0]["unmeasured"] = "gradient"
        self.assertEqual(measure(sample)["observation"], "unmeasured")
        sample = observation(points=points("text", foreground="#000", layers=[{"background": "transparent"}]))
        self.assertEqual(measure(sample)["observation"], "unmeasured")
        sample["points"][0]["canvas"] = "#fff"
        self.assertEqual(measure(sample)["observation"], "pass")
        sample["points"][0]["blend_mode"] = "multiply"
        self.assertEqual(measure(sample)["observation"], "unmeasured")

    def test_baseline_identity_and_independent_findings(self):
        good, bad = colors("text", "#111", "#fff"), colors("text", "#777", "#fff")
        self.assertEqual(contrast_findings([bad], [good])[0]["action"], "block")
        self.assertEqual(contrast_findings([bad], [bad])[0]["action"], "existing_debt")
        self.assertEqual(contrast_findings([good], [bad])[0]["action"], "none")
        self.assertEqual(contrast_findings([bad])[0]["action"], "review")
        other = {**good, "state": "idle"}
        self.assertEqual(contrast_findings([bad], [other])[0]["action"], "review")
        self.assertEqual([r["action"] for r in contrast_findings([bad, bad], [good])], ["review", "review"])
        fixture = {**bad, "source": "fixture"}
        self.assertEqual(contrast_findings([fixture], [good])[0]["action"], "review")
        missing = {**good, "complete": False}
        self.assertEqual(contrast_findings([bad], [missing])[0]["action"], "review")

    def test_invalid_colors_and_paint(self):
        for value in ("var(--text)", "color(display-p3 1 0 0)", [300, 0, 0], "rgba(0,0,0,2)"):
            with self.assertRaises(ValueError):
                color(value)
        self.assertEqual(color("#abc"), (170, 187, 204, 1))
        self.assertEqual(color("rgb(100% 0% 0% / 50%)"), (255, 0, 0, .5))
        bad = colors("text", "#000", "#fff")
        bad["points"][0]["layers"][0]["opacity"] = 2
        self.assertEqual(measure(bad)["observation"], "unmeasured")


if __name__ == "__main__":
    unittest.main()

"""Paired probes for media text observations."""

import copy
import unittest

from scripts.ui_media_metrics import media_findings


def rect(y=0, w=100, h=20):
    return {"x": 0, "y": y, "w": w, "h": h}


def sample(**overrides):
    data = {
        "owner": "MediaCard", "occurrence": "home-1", "mediaId": "42",
        "slot": "media-title", "presenter": "card", "platform": "web",
        "scenario": "home", "state": "rest", "locale": "en", "theme": "light",
        "textScale": 1, "viewportWidth": 390, "scale": 2, "mode": "regular",
        "visible": True, "loaded": True, "settled": True, "framesAgree": True,
        "source": "rendered", "text": "A title", "accessibleText": "A title",
        "innerRect": rect(), "lines": [rect()], "naturalLines": [rect()],
        "clipped": False, "lastGlyphVisible": True, "lastVisibleGlyph": "e",
        "truncation": "none", "role": "cardTitle", "fontSize": 16,
        "lineHeight": 22, "weight": 600, "provenance": "dynamic",
    }
    data.update(overrides)
    return data


def result(data, check, baseline=None):
    return next(f for f in media_findings(data, baseline) if f["check"] == check)


class MediaMetricsTests(unittest.TestCase):
    def test_card_exact_fit_and_overflow_modes(self):
        data = sample(lines=[rect(), rect(20)], naturalLines=[rect(), rect(20)])
        self.assertEqual(result(data, "line_limit")["status"], "pass")
        data.update(naturalLines=[rect(), rect(20), rect(40)], truncation="end-ellipsis",
                    lastGlyphVisible=False, lastVisibleGlyph="…")
        self.assertEqual(result(data, "line_limit")["status"], "pass")
        for mode in ("clip", "fade", "leading-ellipsis"):
            with self.subTest(mode=mode):
                data["truncation"] = mode
                self.assertEqual(result(data, "line_limit")["status"], "warn")
        data.update(truncation="end-ellipsis", clipped=True)
        self.assertEqual(result(data, "line_limit")["status"], "warn")

    def test_unbroken_word_and_detail(self):
        data = sample(naturalLines=[rect(w=101)], truncation="clip", lastGlyphVisible=False)
        self.assertEqual(result(data, "line_limit")["status"], "warn")
        data.update(truncation="end-ellipsis", lastVisibleGlyph="…")
        self.assertEqual(result(data, "line_limit")["status"], "pass")
        data.update(presenter="detail", truncation="none", lastGlyphVisible=True,
                    lines=[rect(), rect(20), rect(40)])
        self.assertEqual(result(data, "full_text")["status"], "pass")
        for mode in ("clip", "fade", "end-ellipsis"):
            data["truncation"] = mode
            self.assertEqual(result(data, "full_text")["status"], "warn")

    def test_row_metadata_and_pixel_order(self):
        data = sample(presenter="row", hasMetadata=True, titleLines=[rect()],
                      metaLines=[rect(20)])
        self.assertEqual(result(data, "row_order")["status"], "pass")
        data["metaLines"] = [rect(19.5)]
        self.assertEqual(result(data, "row_order")["status"], "warn")
        data.update(lines=[rect(), rect(20)], naturalLines=[rect(), rect(20)])
        self.assertEqual(result(data, "line_limit")["status"], "warn")
        data["hasMetadata"] = False
        self.assertEqual(result(data, "line_limit")["status"], "pass")

    def test_structured_facts_and_punctuation(self):
        data = sample(slot="meta", text="2024 · Science fiction", facts=["2024", "Science fiction"])
        self.assertEqual(result(data, "fact_separator")["status"], "pass")
        for separator in (", ", ".", " / ", "·"):
            data["text"] = "2024" + separator + "Science fiction"
            self.assertEqual(result(data, "fact_separator")["status"], "warn")
        data.update(text="Part 1: A, B", facts=["Part 1: A, B"])
        self.assertFalse(any(f["check"] == "fact_separator" for f in media_findings(data)))

    def test_subtitle_preference_is_slot_specific(self):
        data = sample(slot="card-subtitle", lines=[rect(), rect(20)], naturalLines=[rect(), rect(20)])
        self.assertEqual(result(data, "line_limit")["status"], "warn")
        data["preference"] = {"source": "viewer", "slot": "card-subtitle", "maxLines": 2}
        self.assertEqual(result(data, "line_limit")["status"], "pass")
        data["slot"] = "meta"
        self.assertEqual(result(data, "line_limit")["status"], "warn")
        data.update(slot="card-subtitle", preference={"source": "surface-approval", "slot": "card-subtitle", "maxLines": 2})
        self.assertEqual(result(data, "line_limit")["status"], "warn")
        data["preference"]["reference"] = "approved revision"
        self.assertEqual(result(data, "line_limit")["status"], "pass")

    def test_platform_roles_and_enlargement(self):
        for platform, role, size, height, weight in (
            ("web", "cardTitle", 16, 22, 600), ("ios", "Headline", 17, None, 600),
            ("android", "titleMedium", 16, 24, 500),
        ):
            with self.subTest(platform=platform):
                data = sample(platform=platform, role=role, fontSize=size, lineHeight=height, weight=weight)
                self.assertEqual(result(data, "title_dimensions")["status"], "pass")
                data["fontSize"] = size - 1
                self.assertEqual(result(data, "title_dimensions")["status"], "warn")
                data["textScale"] = 2
                self.assertFalse(any(f["check"] == "title_dimensions" for f in media_findings(data)))
                self.assertEqual(result(data, "title_role")["status"], "pass")
        dense = sample(mode="dense", fontSize=14, lineHeight=20)
        self.assertEqual(result(dense, "title_dimensions")["status"], "pass")
        row = sample(presenter="row", hasMetadata=False, platform="ios", role="Body")
        self.assertEqual(result(row, "title_role")["status"], "pass")

    def test_proposals_provenance_and_graphemes(self):
        data = sample(text="e\u0301" * 33, provenance="authored")
        self.assertEqual(result(data, "proposal_count")["actual"]["graphemes"], 33)
        self.assertEqual(result(data, "proposal_count")["status"], "observed")
        data["calibration"] = {"accepted": True, "revision": "r1", "slot": "card-title"}
        self.assertEqual(result(data, "proposal_count")["status"], "warn")
        data["text"] = "é" * 32
        self.assertEqual(result(data, "proposal_count")["status"], "pass")
        data.update(provenance="translated", authoredCopy=True, locale="de")
        self.assertEqual(result(data, "proposal_count")["actual"]["locale"], "de")
        data["provenance"] = "dynamic"
        self.assertFalse(any(f["check"] == "proposal_count" for f in media_findings(data)))
        data.update(provenance="translated", authoredCopy=False)
        self.assertFalse(any(f["check"] == "proposal_count" for f in media_findings(data)))
        data.update(presenter="detail", provenance="authored")
        self.assertFalse(any(f["check"] == "proposal_count" for f in media_findings(data)))

    def test_missing_configured_and_comparable_debt(self):
        self.assertEqual(media_findings(sample(source="configured", configuredLimit=2))[0]["status"], "observed")
        self.assertEqual(media_findings(sample(framesAgree=False))[0]["status"], "unmeasured")
        data = sample(truncation="fade", lastGlyphVisible=False, naturalLines=[rect(), rect(20), rect(40)])
        old = copy.deepcopy(data)
        self.assertEqual(result(data, "line_limit", old)["status"], "existing")
        old["state"] = "selected"
        self.assertEqual(result(data, "line_limit", old)["status"], "warn")
        self.assertFalse(any(f["status"] == "block" for f in media_findings(data)))


if __name__ == "__main__":
    unittest.main()

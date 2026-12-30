# ruff: noqa: S101
import unittest

from scripts.ui_layout_metrics import layout_findings, width_class


def rect(w, x=0, y=0, h=100):
    return {"x": x, "y": y, "w": w, "h": h}


def sample(**kwargs):
    return dict(available=rect(1200), content=rect(720), archetype="settings",
                viewportWidth=1200, scale=2, **kwargs)


def checks(measurement):
    return [(f["check"], f["status"]) for f in layout_findings(measurement)]






def pair(variant="standard", width=600):
    minimum = 320 if variant == "touch" else 288
    return sample(groups=[{"owner": "a", "rect": rect(minimum), "rowVariant": variant},
                          {"owner": "b", "rect": rect(minimum, minimum + 24), "rowVariant": variant}],
                  pairs=[{"owners": ["a", "b"], "related": True, "availableWidth": width, "mode": "side"}])


class LayoutMetricsTests(unittest.TestCase):
    def test_width_boundaries(self):
        assert [width_class(w) for w in (599, 600, 839, 840, 1199, 1200)] == [
            "compact", "medium", "medium", "expanded", "expanded", "wide"]


    def test_caps_and_reading_exception(self):
        data = sample(groups=[{"owner": "group", "rect": rect(721)}])
        assert ("group_cap", "block") in checks(data)
        data["groups"][0]["rect"] = rect(720)
        assert not checks(data)
        data.update(archetype="reading", content=rect(681), viewportWidth=1440)
        assert ("page_cap", "block") in checks(data)
        data["viewportWidth"] = 1439
        assert ("page_cap", "warn") in checks(data)


    def test_pair_minimum_and_unknown_variant(self):
        assert not checks(pair())
        assert not checks(pair("touch", 664))
        assert ("pair_minimum", "block") in checks(pair("touch", 663))
        data = pair("touch", 664)
        data["groups"][0]["rect"]["w"] = 319
        assert ("pair_minimum", "block") in checks(data)
        data["groups"][0]["rowVariant"] = None
        assert ("pair_variant", "review") in checks(data)
        data["pairs"][0]["related"] = False
        assert ("pair_ownership", "review") in checks(data)


    def test_pair_geometry_and_row_evidence(self):
        data = pair()
        data["groups"][0]["rows"] = [{"id": "a1", "filler": True},
                                      {"id": "a2", "unpaired": rect(288, h=40), "paired": rect(288, h=44),
                                           "sameContent": True, "sameWrap": True}]
        data["groups"][1]["rect"]["y"] = 2
        assert ("filler_row", "block") in checks(data)
        assert ("stretched_row", "block") in checks(data)
        assert ("pair_geometry", "warn") in checks(data)
        data["groups"][0]["rows"][1]["sameWrap"] = False
        assert ("stretched_row", "block") not in checks(data)


    def test_directory_order_and_document_reflow(self):
        data = sample(directory={"rect": rect(600), "shortRows": True, "columns": 2,
                                     "declaredOrder": list("ABCD"), "visualOrder": list("ACBD")},
                      document={"scrollWidth": 391, "clientWidth": 390}, textScale=2)
        data["archetype"] = "reading"
        assert ("reading_order", "block") in checks(data)
        assert ("document_reflow", "block") in checks(data)
        data["document"]["scrollWidth"] = 390
        assert ("document_reflow", "block") not in checks(data)
        data["directory"]["visualOrder"] = list("ABCD")
        assert ("reading_order", "block") not in checks(data)


    def test_constrained_pane_uses_available_width(self):
        data = sample(page={"constrained": True, "columnCount": 2, "widthSource": "viewport"})
        data["available"] = rect(500)
        assert ("width_source", "block") in checks(data)
        assert ("page_columns", "warn") in checks(data)
        data["page"] = {"constrained": True, "columnCount": 1, "widthSource": "pane"}
        assert not checks(data)


    def test_zoom_evidence_and_data_driven_pairs(self):
        data = sample(document={"scrollWidth": 391, "clientWidth": 390})
        data["archetype"] = "reading"
        assert ("document_reflow", "unmeasured") in checks(data)
        data["textScale"] = 1
        assert ("document_reflow", "unmeasured") in checks(data)
        data["textScale"] = 2
        assert ("document_reflow", "block") in checks(data)
        data.pop("document")
        assert ("document_reflow", "unmeasured") in checks(data)
        data = pair()
        data["archetype"] = "form"
        data["groups"][0].update(dataDriven=True, rows=[{}] * 2)
        data["groups"][1]["rows"] = [{}] * 6
        assert ("pair_rows", "warn") not in checks(data)
        data["groups"][1]["rows"][0] = {"id": "filler", "filler": True}
        assert ("filler_row", "block") in checks(data)


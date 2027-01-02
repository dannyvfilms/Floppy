"""Evaluate measured page and group rectangles in logical units."""

import argparse
import json
from pathlib import Path

MEDIUM_WIDTH = 600
EXPANDED_WIDTH = 840
WIDE_WIDTH = 1200
READING_REFERENCE_WIDTH = 1440
GROUP_CAP = 720
TOUCH_MINIMUM = 320
PAIR_COUNT = 2
READING_TEXT_SCALE = 2


def width_class(width):
    """Classify the measured usable width."""
    if width < MEDIUM_WIDTH:
        return "compact"
    if width < EXPANDED_WIDTH:
        return "medium"
    if width < WIDE_WIDTH:
        return "expanded"
    return "wide"


def layout_findings(measurement):
    """Return findings for supplied bounds and explicit ownership."""
    findings = []

    def add(check, status, actual, owner=None):
        findings.append({"check": check, "status": status, "actual": actual, "owner": owner})

    scale = measurement.get("scale", 1)
    if scale <= 0:
        add("scale", "unmeasured", "Positive device scale required")
        return findings
    available = measurement.get("available")
    content = measurement.get("content")
    archetype = measurement.get("archetype")
    if not available or not content:
        add("page_bounds", "unmeasured", "Missing usable or content rectangle")
    else:
        category = width_class(available["w"])
        cap = {"reading": 680, "form": 720, "settings": 720, "dashboard": 1440,
               "grid": 1440, "detail": 1280}.get(archetype)
        if cap is None:
            add("page_cap", "review", "Unknown archetype")
        elif content["w"] > cap:
            mandatory = archetype == "reading" and measurement.get("viewportWidth") == READING_REFERENCE_WIDTH
            add("page_cap", "block" if mandatory else "warn", {"width": content["w"], "cap": cap})
        page = measurement.get("page", {})
        if "columnCount" in page:
            supporting = page.get("supportingWidth")
            if page.get("constrained") or category == "compact":
                expected = 1
            elif category == "medium":
                expected = PAIR_COUNT if supporting is not None and supporting <= TOUCH_MINIMUM else 1
            else:
                expected = 2 if page.get("hasSupporting") else 1
            if page["columnCount"] != expected:
                add("page_columns", "warn", {"observed": page["columnCount"], "expected": expected,
                                           "class": category})
        if page.get("widthSource") == "viewport" and page.get("constrained"):
            add("width_source", "block", "Constrained pane uses viewport width")

    groups = {}
    for group in measurement.get("groups", []):
        owner, rect = group.get("owner"), group.get("rect")
        if not owner or not rect:
            add("group_bounds", "unmeasured", "Missing group owner or bounds", owner)
            continue
        groups[owner] = group
        if rect["w"] > GROUP_CAP:
            add("group_cap", "block", {"width": rect["w"], "cap": GROUP_CAP}, owner)
        rows = group.get("rows", [])
        for row in rows:
            if row.get("filler"):
                add("filler_row", "block", row.get("id"), owner)
            before, after = row.get("unpaired"), row.get("paired")
            if before and after and row.get("sameContent") and row.get("sameWrap"):
                tolerance = 1 / scale
                if after["h"] - before["h"] >= tolerance:
                    add("stretched_row", "block", {"before": before["h"], "after": after["h"]}, owner)

    for pair in measurement.get("pairs", []):
        owners = pair.get("owners", [])
        if (not pair.get("related") or len(owners) != PAIR_COUNT or
                any(owner not in groups for owner in owners)):
            add("pair_ownership", "review", owners)
            continue
        left, right = (groups[owner] for owner in owners)
        variants = (left.get("rowVariant"), right.get("rowVariant"))
        if any(v not in ("standard", "touch") for v in variants):
            add("pair_variant", "review", variants)
            continue
        space = pair.get("availableWidth")
        if space is None:
            add("pair_bounds", "unmeasured", owners)
            continue
        minimum = sum(TOUCH_MINIMUM if v == "touch" else 288 for v in variants) + 24
        mode = pair.get("mode")
        if mode == "side" and space < minimum:
            add("pair_minimum", "block", {"available": space, "minimum": minimum}, owners)
        elif mode == "side" and any(g["rect"]["w"] < (TOUCH_MINIMUM if v == "touch" else 288)
                                    for g, v in zip((left, right), variants, strict=True)):
            add("pair_minimum", "block", {"widths": [left["rect"]["w"], right["rect"]["w"]],
                                          "variants": variants}, owners)
        if pair.get("widthSource") == "viewport" and pair.get("constrained"):
            add("width_source", "block", {"available": space}, owners)
        if mode == "side":
            a, b = left["rect"], right["rect"]
            tolerance = 1 / scale
            gap = max(a["x"], b["x"]) - min(a["x"] + a["w"], b["x"] + b["w"])
            if abs(gap - 24) >= tolerance or abs(a["w"] - b["w"]) >= tolerance or abs(a["y"] - b["y"]) >= tolerance:
                add("pair_geometry", "warn", {"gap": gap, "widths": [a["w"], b["w"]],
                                            "tops": [a["y"], b["y"]]}, owners)
            if left.get("hasLabel") != right.get("hasLabel"):
                add("pair_labels", "warn", [left.get("hasLabel"), right.get("hasLabel")], owners)
            if archetype == "form" and not (pair.get("dataDriven") or left.get("dataDriven") or right.get("dataDriven")):
                counts = [len(g.get("rows", [])) for g in (left, right)]
                if abs(counts[0] - counts[1]) > 1:
                    add("pair_rows", "warn", counts, owners)

    directory = measurement.get("directory")
    if directory:
        if directory.get("declaredOrder") is None or directory.get("visualOrder") is None:
            add("reading_order", "review", "Missing declared or visual order")
        elif directory["declaredOrder"] != directory["visualOrder"]:
            add("reading_order", "block", {"declared": directory["declaredOrder"], "visual": directory["visualOrder"]})
        rect = directory.get("rect")
        if (rect and MEDIUM_WIDTH <= rect["w"] < EXPANDED_WIDTH and directory.get("shortRows")
                and directory.get("columns") != PAIR_COUNT):
            add("directory_columns", "warn", {"width": rect["w"], "columns": directory.get("columns")})

    document = measurement.get("document")
    if archetype == "reading":
        text_scale = measurement.get("textScale")
        if text_scale is None or text_scale < READING_TEXT_SCALE:
            add("document_reflow", "unmeasured", "Missing 200% text zoom measurement")
        elif not document:
            add("document_reflow", "unmeasured", "Missing document bounds")
        elif document["scrollWidth"] > document["clientWidth"]:
            add("document_reflow", "block", document)
    return findings


def main():
    """Print findings for a JSON measurement file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurement", help="JSON rectangles and ownership metadata")
    args = parser.parse_args()
    with Path(args.measurement).open(encoding="utf-8") as source:
        print(json.dumps(layout_findings(json.load(source)), indent=2))  # noqa: T201


if __name__ == "__main__":
    main()

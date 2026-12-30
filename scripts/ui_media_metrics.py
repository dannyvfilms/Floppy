"""Evaluate media text observations from the shared surface workflow."""

import argparse
import json
from pathlib import Path
from unicodedata import normalize

if __package__:
    from scripts.surface_metrics import graphemes
else:
    from surface_metrics import graphemes

TITLE_ROLES = {
    "web": {"cardTitle"},
    "ios": {"Headline"},
    "android": {"titleMedium"},
}
TITLE_DIMENSIONS = {
    "web": {"regular": (16, 22, 600), "dense": (14, 20, 600)},
    "ios": {"regular": (17, None, 600), "dense": (17, None, 600)},
    "android": {"regular": (16, 24, 500), "dense": (16, 24, 500)},
}
PROPOSED_COUNTS = {"card-title": 32, "row-title": 28, "card-subtitle": 32, "meta": 32}
STRUCTURED_FACT_PAIR = 2
IDENTITY = ("owner", "occurrence", "mediaId", "slot", "presenter", "platform", "scenario",
            "state", "locale", "theme", "textScale", "viewportWidth", "scale", "mode", "text")


def media_findings(snapshot, baseline=None):
    """Evaluate one settled slot. Guidance findings never block."""
    findings = []
    slot = snapshot.get("slot")
    presenter = snapshot.get("presenter")
    cap = None
    rule = "C-MEDIA-CARD.2" if slot in ("media-title", "card-subtitle") else "F-TYPE media/meta"
    if slot == "media-title" and presenter == "detail":
        rule = "F-TYPE media/meta"

    def add(check, status, expected, actual, action):
        findings.append({
            "rule": rule, "owner": snapshot.get("owner"), "occurrence": snapshot.get("occurrence"),
            "mediaId": snapshot.get("mediaId"), "slot": slot, "platform": snapshot.get("platform"),
            "scenario": snapshot.get("scenario"), "source": snapshot.get("source"),
            "state": snapshot.get("state"), "locale": snapshot.get("locale"),
            "role": snapshot.get("role"), "cap": cap, "actualLines": len(snapshot.get("lines") or []),
            "truncation": snapshot.get("truncation"), "preference": snapshot.get("preference"),
            "provenance": snapshot.get("provenance"),
            "check": check, "status": status, "expected": expected, "actual": actual, "action": action,
        })

    if any(not snapshot.get(k) for k in ("owner", "occurrence", "mediaId", "platform", "scenario", "state")):
        add("ownership", "unmeasured", "Identified active occurrence", None, "Supply owner and state")
        return findings
    if (slot not in ("media-title", "card-subtitle", "meta") or presenter not in ("card", "rail", "row", "detail")
            or snapshot["platform"] not in TITLE_ROLES or (slot == "card-subtitle" and presenter == "detail")):
        add("ownership", "review", "Known slot and presenter", [slot, presenter], "Resolve the active slot")
        return findings
    if snapshot.get("source") == "configured":
        add("configured_limit", "observed", "Rendered line evidence", snapshot.get("configuredLimit"),
            "Measure the rendered slot")
        return findings
    if (snapshot.get("source") != "rendered" or
            not all(snapshot.get(k) is True for k in ("visible", "loaded", "settled", "framesAgree"))):
        add("rendered", "unmeasured", "Visible settled content in two matching frames", None, "Capture after load")
        return findings
    if snapshot.get("present") is False:
        add("presence", "warn" if slot == "media-title" else "pass", "Optional supporting slot",
            False, "Verify title presence" if slot == "media-title" else "None")
        return findings

    lines, natural = snapshot.get("lines"), snapshot.get("naturalLines")
    inner, scale = snapshot.get("innerRect"), snapshot.get("scale")
    if (not isinstance(lines, list) or not isinstance(natural, list) or not inner or not scale
            or scale <= 0 or "text" not in snapshot or (snapshot["text"] and (not lines or not natural))):
        add("geometry", "unmeasured", "Inner bounds and visible/natural line boxes", None, "Measure the slot")
        return findings

    if slot == "media-title" and presenter != "detail":
        if presenter == "row":
            if "hasMetadata" not in snapshot:
                add("row_variant", "unmeasured", "Metadata presence", None, "Identify row variant")
            else:
                cap = 1 if snapshot["hasMetadata"] else 2
        else:
            cap = 2
    elif slot == "card-subtitle":
        cap = 1
        pref = snapshot.get("preference") or {}
        if (pref.get("slot") == "card-subtitle" and isinstance(pref.get("maxLines"), int) and
                pref["maxLines"] > 1 and (pref.get("source") == "viewer" or
                (pref.get("source") == "surface-approval" and pref.get("reference")))):
            cap = pref["maxLines"]
    elif slot == "meta":
        cap = 1

    clipped = snapshot.get("clipped")
    last = snapshot.get("lastGlyphVisible")
    mode = snapshot.get("truncation")
    accessible = snapshot.get("accessibleText")
    if accessible is None:
        add("accessible_text", "unmeasured", "Full accessible string", None, "Measure accessibility text")
    else:
        complete = normalize("NFC", snapshot["text"]) in normalize("NFC", accessible)
        add("accessible_text", "pass" if complete else "warn", "Full source string", accessible,
            "Expose the full string" if not complete else "None")
    if clipped is None or last is None or mode is None or snapshot.get("lastVisibleGlyph") is None:
        add("paint", "unmeasured", "Clipping, truncation and last glyph evidence", None, "Inspect painted text")
    elif cap is None:
        inside = all(round(r["x"] * scale) >= round(inner["x"] * scale) and
                     round((r["x"] + r["w"]) * scale) <= round((inner["x"] + inner["w"]) * scale)
                     for r in lines)
        valid = not clipped and last and mode == "none" and inside
        add("full_text", "pass" if valid else "warn", "Complete wrapped text", [clipped, last, mode],
            "Remove clipping or truncation" if not valid else "None")
    else:
        # Only painted geometry is rounded to physical pixels.
        overflow = len(natural) > cap or any(round(r["w"] * scale) > round(inner["w"] * scale) for r in natural)
        valid = len(lines) <= cap and not clipped and (mode == "end-ellipsis" if overflow else last and mode == "none")
        add("line_limit", "pass" if valid else "warn", {"maxLines": cap, "overflow": "end-ellipsis"},
            {"visibleLines": len(lines), "naturalLines": len(natural), "overflow": overflow,
             "clipped": clipped, "lastGlyphVisible": last, "truncation": mode,
             "lastVisibleGlyph": snapshot["lastVisibleGlyph"]},
            "Inspect overflow and use end ellipsis where required" if not valid else "None")

    if slot == "media-title" and presenter == "row" and snapshot.get("hasMetadata"):
        titles, meta = snapshot.get("titleLines"), snapshot.get("metaLines")
        if not titles or not meta:
            add("row_order", "unmeasured", "Metadata below title", None, "Measure both slots")
        else:
            bottom = max(r["y"] + r["h"] for r in titles)
            top = min(r["y"] for r in meta)
            valid = round(top * scale) >= round(bottom * scale)
            add("row_order", "pass" if valid else "warn", "Metadata at or below title bottom",
                {"titleBottom": bottom, "metaTop": top}, "Place metadata below title" if not valid else "None")

    if slot == "meta" and len(snapshot.get("facts") or []) == STRUCTURED_FACT_PAIR:
        expected = " · ".join(snapshot["facts"])
        valid = snapshot["text"] == expected
        add("fact_separator", "pass" if valid else "warn", expected, snapshot["text"],
            "Join structured facts with spaced middle dot" if not valid else "None")

    if slot == "media-title" and presenter in ("card", "rail", "row"):
        platform, mode = snapshot["platform"], snapshot.get("mode")
        roles = TITLE_ROLES.get(platform)
        if presenter == "row" and platform == "web":
            roles = None
        if presenter == "row" and platform in ("ios", "android"):
            roles = roles | ({"Body"} if platform == "ios" else {"bodyLarge"})
        if roles:
            role = snapshot.get("role")
            add("title_role", "unmeasured" if role is None else "pass" if role in roles else "warn",
                sorted(roles), role, "Verify resolved title role")
        if presenter != "row" and snapshot.get("textScale") == 1 and platform in TITLE_DIMENSIONS:
            dimensions = TITLE_DIMENSIONS[platform].get(mode)
            actual = tuple(snapshot.get(k) for k in ("fontSize", "lineHeight", "weight"))
            if dimensions:
                known = all(actual[i] is not None for i, v in enumerate(dimensions) if v is not None)
                valid = all(actual[i] == v for i, v in enumerate(dimensions) if v is not None)
                add("title_dimensions", "unmeasured" if not known else "pass" if valid else "warn",
                    dimensions, actual, "Resolve default title role dimensions")

    provenance = snapshot.get("provenance")
    authored = provenance == "authored" or (provenance == "translated" and snapshot.get("authoredCopy") is True)
    budget_key = ("row-title" if presenter == "row" else "card-title") if slot == "media-title" else slot
    if authored and not (slot == "media-title" and presenter == "detail") and budget_key in PROPOSED_COUNTS:
        count, limit = graphemes(snapshot["text"]), PROPOSED_COUNTS[budget_key]
        calibration = snapshot.get("calibration") or {}
        active = bool(calibration.get("revision") and calibration.get("slot") == budget_key
                      and calibration.get("accepted") is True)
        add("proposal_count", ("warn" if count > limit else "pass") if active else "observed",
            {"proposedLimit": limit, "calibrated": active}, {"graphemes": count, "locale": snapshot.get("locale")},
            "Review accepted slot calibration" if active and count > limit else "No author action")

    if baseline and all(snapshot.get(k) == baseline.get(k) for k in IDENTITY):
        prior = media_findings(baseline)
        for finding in findings:
            if finding["status"] == "warn" and any(
                    old["check"] == finding["check"] and old["status"] == "warn" and old["actual"] == finding["actual"]
                    for old in prior):
                finding["status"] = "existing"
    return findings


def main():
    """Print findings for a supplied observation and optional baseline."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text())
    baseline = json.loads(args.baseline.read_text()) if args.baseline else None
    print(json.dumps(media_findings(snapshot, baseline), indent=2))  # noqa: T201


if __name__ == "__main__":
    main()

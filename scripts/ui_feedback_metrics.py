"""Evaluate empty states and recovery from shared rendered surface observations."""
import argparse
import json
import math
import sys
from itertools import pairwise
from pathlib import Path

if __package__:
    from scripts.surface_metrics import graphemes
else:
    from surface_metrics import graphemes

IDENTITY = ("owner", "occurrence", "platform", "scenario", "state")
SOURCES = {"web": "web-rendered", "ios": "ios-resolved", "android": "android-resolved"}
RECT_KEYS = ("x", "y", "w", "h")
LOADING_DELAY_MS = 400
TITLE_BUDGET = 36
EXPLANATION_BUDGET = 90
FILTER_BUDGET = 36
EMPTY_ICON_SIZE = 40
ERROR_ICON_SIZE = 14
EMPTY_GAPS = (12, 4, 16)


def rect(value):
    """Return a usable logical rectangle when all coordinates are measured."""
    if not isinstance(value, dict) or not all(isinstance(value.get(k), (int, float)) for k in RECT_KEYS):
        return None
    return value if value["w"] >= 0 and value["h"] >= 0 else None


def pixel(value, scale):
    """Round a logical coordinate to the nearest physical pixel."""
    return math.floor(value * scale + .5)


def empty_cause(data):
    """Classify a completed empty result using the underlying data and permissions."""
    if data.get("offline") is True:
        return "offline"
    if data.get("permission") == "denied":
        return "denied"
    if data.get("loaded") is False:
        return "loading"
    if data.get("searchUntyped") is True:
        return "search-untyped"
    if data.get("paginationExhausted") is True:
        return "pagination"
    if (data.get("loaded") is not True or data.get("permission") != "allowed"
            or any(not isinstance(data.get(k), bool) for k in ("offline", "searchUntyped", "paginationExhausted", "filtersActive"))
            or not all(isinstance(data.get(k), int) and data[k] >= 0 for k in ("total", "matched"))):
        return "unknown"
    if data["matched"] > data["total"]:
        return "unknown"
    if data["matched"]:
        return "nonempty"
    if data["total"] == 0 and not data["filtersActive"]:
        return "first-use"
    if data["total"] > 0 and data["filtersActive"]:
        return "filter-empty"
    return "unknown"


def feedback_findings(trace, baseline=None):
    """Evaluate independent checks and preserve missing evidence."""
    results = []
    identity = {k: trace.get(k) for k in IDENTITY}
    source = trace.get("source")
    valid = source is not None and SOURCES.get(trace.get("platform")) == source and all(identity.values())
    scale = trace.get("scale")

    def add(rule, check, occurrence, status, expected, actual):
        action = {"pass": "none", "fail": "warning" if rule.startswith("09") else "review",
                  "review": "review", "unmeasured": "unmeasured", "observed": "none"}[status]
        if not valid:
            action = "review"
        elif status == "fail" and rule.startswith("20"):
            matching = [r for r in baseline or [] if r.get("identity") == identity and r.get("source") == source
                        and r.get("rule") == rule and r.get("check") == check and r.get("occurrence") == occurrence]
            if len(matching) == 1:
                action = {"pass": "block", "fail": "existing_debt"}.get(matching[0]["status"], "review")
        results.append({"identity": identity, "source": source, "rule": rule, "check": check,
                        "occurrence": occurrence, "status": status, "expected": expected,
                        "actual": actual, "action": action})

    def test(rule, check, occurrence, condition, expected, actual):
        add(rule, check, occurrence, "unmeasured" if condition is None else "pass" if condition else "fail",
            expected, actual)

    empty = trace.get("empty")
    if isinstance(empty, dict):
        cause = empty_cause(empty)
        presentation = empty.get("presentation")
        expected = cause if cause in ("first-use", "filter-empty") else "none"
        test("09", "cause", "empty", None if cause == "unknown" or presentation is None else presentation == expected,
             expected, {"cause": cause, "presentation": presentation})
        if cause in ("first-use", "filter-empty"):
            elements = empty.get("elements")
            slot = rect(empty.get("slot"))
            if not isinstance(elements, list):
                add("09", "anatomy", "empty", "unmeasured", "visible element inventory", None)
            else:
                visible = [e for e in elements if e.get("visible") is True]
                roles = [e.get("role") for e in visible]
                wanted = ["icon", "sectionTitle", "secondary", "secondaryAction"] if cause == "first-use" else ["secondary", "clearFilters"]
                test("09", "anatomy", "empty", None if any(e.get("visible") is None for e in elements) else roles == wanted,
                     wanted, roles)
                if cause == "first-use":
                    icon = next((e for e in visible if e.get("role") == "icon"), None)
                    test("09", "icon", "empty", None if not icon or icon.get("size") is None or not icon.get("token")
                         else icon["size"] == EMPTY_ICON_SIZE and icon["token"] == "muted", "muted 40", icon)  # noqa: S105
                bounds = [rect(e.get("rect")) for e in visible]
                geometry = bool(slot and bounds and all(bounds) and isinstance(scale, (int, float)) and scale > 0)
                if geometry:
                    left, top = min(b["x"] for b in bounds), min(b["y"] for b in bounds)
                    right, bottom = max(b["x"] + b["w"] for b in bounds), max(b["y"] + b["h"] for b in bounds)
                    centers = ((left + right) / 2, (top + bottom) / 2)
                    slot_center = (slot["x"] + slot["w"] / 2, slot["y"] + slot["h"] / 2)
                    if bottom - top > slot["h"]:
                        reachable = empty.get("scrollReachable")
                        test("09", "center", "empty", reachable, "entire stack scroll reachable", reachable)
                        test("09", "horizontal-center", "empty", pixel(centers[0], scale) == pixel(slot_center[0], scale),
                             slot_center[0], centers[0])
                    else:
                        test("09", "center", "empty", all(pixel(a, scale) == pixel(b, scale) for a, b in zip(centers, slot_center, strict=True)),
                             slot_center, centers)
                    if cause == "first-use":
                        test("09", "max-width", "empty", right - left <= min(360, slot["w"]), min(360, slot["w"]), right-left)
                        gaps = [bounds[i+1]["y"] - bounds[i]["y"] - bounds[i]["h"] for i in range(len(bounds)-1)]
                        if len(gaps) == len(EMPTY_GAPS):
                            test("09", "gaps", "empty", all(pixel(a, scale) == pixel(b, scale) for a, b in zip(gaps, EMPTY_GAPS, strict=True)),
                                 list(EMPTY_GAPS), gaps)
                else:
                    add("09", "center", "empty", "unmeasured", "slot and visible bounds", None)
                if cause == "filter-empty":
                    clear = empty.get("clear") or {}
                    complete = all(k in clear for k in ("beforeFilters", "afterFilters", "beforeMatched", "afterMatched", "sameData", "command"))
                    test("09", "clear-outcome", "empty", None if not complete else
                         bool(clear["beforeFilters"] and not clear["afterFilters"] and clear["beforeMatched"] == 0
                              and clear["afterMatched"] > 0 and clear["sameData"] and clear["command"] == "clearFilters"),
                         "clear restores matching records with unchanged data", clear)
            for field, budget, cap in (("title", TITLE_BUDGET, 2), ("explanation", EXPLANATION_BUDGET, 3),
                                       ("filterCopy", FILTER_BUDGET, 1)):
                if not isinstance(empty.get(field), str):
                    continue
                count = graphemes(empty[field])
                calibration = empty.get("calibration") or {}
                calibrated = calibration.get("accepted") is True and calibration.get("revision") and calibration.get("slot") == field
                if empty.get("authoredCopy") is True:
                    add("09", "copy-" + field, "empty", "fail" if calibrated and count > budget else "observed",
                        budget, {"graphemes": count, "lines": empty.get(field + "Lines"), "defaultLines": cap})
                if field in empty and empty.get(field + "Clipped") is not None:
                    test("09", "copy-visible-" + field, "empty", not empty[field + "Clipped"],
                         "fully wrapped without clipping", empty[field + "Clipped"])
    frames = trace.get("frames")
    transition = trace.get("transition") or {}
    if not isinstance(frames, list) or not frames:
        if "transition" in trace:
            add("20", "continuity", "transition", "unmeasured", "timestamped frames", None)
        return results

    complete = transition.get("completeFrames") is True
    ordered = all(isinstance(f.get("ms"), (int, float)) for f in frames)
    ordered = ordered and all(a["ms"] <= b["ms"] for a, b in pairwise(frames))
    if not ordered:
        add("20", "continuity", "transition", "unmeasured", "ordered timestamps", None)
        return results
    start = transition.get("start")
    retained = isinstance(frames[0].get("items"), list) and bool(frames[0]["items"])
    for frame in frames:
        when = frame["ms"]
        occurrence = str(frame.get("event", when))
        if transition.get("refresh") is True:
            blank = frame.get("blank")
            test("20", "refresh-blank", occurrence, None if not retained or blank is None else not blank,
                 "retained visible records during refresh", {"ms": when, "blank": blank})
        if frame.get("layout") == "unknown" and isinstance(start, (int, float)):
            elapsed = when - start
            spinner = frame.get("spinner")
            if elapsed < LOADING_DELAY_MS:
                condition = None if spinner is None else not spinner
            elif frame.get("firstEligible") is True:
                condition = None if spinner is None else spinner is True and frame.get("loadingLabel") is True
            else:
                condition = None
            test("20", "unknown-loading", occurrence, condition, "no spinner before 400 ms, then spinner and label",
                 {"elapsed": elapsed, "spinner": spinner, "firstEligible": frame.get("firstEligible")})
        if frame.get("layout") == "known" and frame.get("phase") == "loading":
            skeleton = frame.get("skeleton")
            test("20", "known-loading", occurrence, None if skeleton is None else
                 skeleton.get("muted") is True and skeleton.get("matchesFinalSlot") is True,
                 "final-size muted skeleton", skeleton)
        interruptions = frame.get("interruptions")
        if isinstance(interruptions, list):
            test("20", "interruptions", occurrence, len(interruptions) <= 1, 1, interruptions)
        for section in frame.get("sections", []):
            sid = section.get("id", "?")
            state = section.get("state")
            if state == "empty":
                if section.get("fillable") is False:
                    test("20", "optional-empty", sid, not any(section.get(k) for k in ("heading", "body", "framed")),
                         "omit empty section", section)
                elif section.get("fillable") is True:
                    test("20", "optional-empty", sid, all(section.get(k) for k in ("heading", "body", "command")),
                         "heading, secondary line and quiet command", section)
                else:
                    add("20", "optional-empty", sid, "unmeasured", "known fillability", section)
        for error in frame.get("errors", []):
            eid = error.get("id", "?")
            kind = error.get("kind")
            if kind == "field":
                field, after = error.get("field"), error.get("afterField")
                bounds, field_bounds = rect(error.get("rect")), rect(error.get("fieldRect"))
                placed = None if not field or after is None or not bounds or not field_bounds else (
                    after == field and bounds["y"] >= field_bounds["y"] + field_bounds["h"])
                test("20", "field-error", eid, placed, "immediately after invalid field", error)
                test("20", "error-style", eid, None if any(error.get(k) is None for k in ("borderToken", "iconSize", "textToken"))
                     else error["borderToken"] == "danger" and error["iconSize"] == ERROR_ICON_SIZE and error["textToken"] == "dangerText",
                     "danger border, 14 icon, dangerText meta", error)
            elif kind == "request":
                bounds, first = rect(error.get("rect")), rect(error.get("formFirstRect"))
                test("20", "request-error", eid, None if not bounds or not first or error.get("retryCount") is None
                     else bounds["y"] + bounds["h"] <= first["y"] and error["retryCount"] == 1 and error.get("modal") is False,
                     "before first field, one local retry", error)
    if not complete:
        add("20", "continuity", "transition", "unmeasured", "all intervening rendered frames", len(frames))
    elif transition.get("refresh") is True:
        blanks = [f.get("blank") for f in frames]
        test("20", "continuity", "transition", None if not retained or any(b is None for b in blanks) else not any(blanks),
             "no blank frame", blanks)

    if (isinstance(start, (int, float)) and any(f.get("layout") == "unknown" and f["ms"] - start >= LOADING_DELAY_MS
                                                for f in frames)
            and not any(f.get("firstEligible") is True for f in frames)):
        add("20", "loading-eligibility", "transition", "unmeasured", "first eligible rendered frame", None)

    before = frames[0]
    if any(f.get("anchors") for f in frames) and (
        transition.get("unchangedData") is None or transition.get("intentionalExpansion") is None
    ):
        add("20", "anchor", "transition", "unmeasured", "unchanged data and expansion provenance", None)
    if transition.get("unchangedData") is True and transition.get("intentionalExpansion") is False and isinstance(scale, (int, float)) and scale > 0:
        if not before.get("anchors") or not frames[1:]:
            add("20", "anchor", "transition", "unmeasured", "matched unchanged anchors", None)
        old = {a.get("id"): a for a in before.get("anchors", []) if a.get("id")}
        for frame in frames[1:]:
            current = {a.get("id"): a for a in frame.get("anchors", []) if a.get("id")}
            event = str(frame.get("event", frame["ms"]))
            for aid, previous in old.items():
                anchor = current.get(aid) or {}
                occurrence = aid + "@" + event
                a, b = rect(previous.get("rect")), rect(anchor.get("rect"))
                offsets = previous.get("scrollOffset"), anchor.get("scrollOffset")
                if not a or not b or not all(isinstance(v, (int, float)) for v in offsets) or anchor.get("unchanged") is not True:
                    add("20", "anchor", occurrence, "unmeasured", "matched unchanged anchor and scroll offsets", None)
                    continue
                x = [pixel(a["x"], scale), pixel(b["x"], scale)]
                y = [pixel(a["y"] + offsets[0], scale), pixel(b["y"] + offsets[1], scale)]
                size = [[pixel(r[k], scale) for k in ("w", "h")] for r in (a, b)]
                test("20", "anchor", occurrence, x[0] == x[1] and y[0] == y[1] and size[0] == size[1],
                     "stationary content coordinates", {"x": x, "y": y, "size": size})
    for sibling in transition.get("siblings", []):
        sid = sibling.get("id", "?")
        evidence = all(k in sibling for k in ("controlResponse", "failedResponse", "controlVisible", "failedVisible", "controlEnabled", "failedEnabled"))
        test("20", "sibling", sid, None if not evidence else sibling["controlResponse"] == sibling["failedResponse"]
             and sibling["controlVisible"] is True and sibling["failedVisible"] is True
             and sibling["controlEnabled"] == sibling["failedEnabled"], "unchanged usable sibling", sibling)
    recovery = trace.get("recovery")
    if isinstance(recovery, dict):
        known = all(k in recovery for k in ("failedOperation", "retriedOperation", "retryCount"))
        test("20", "retry", "recovery", None if not known else recovery["failedOperation"] == recovery["retriedOperation"]
             and recovery["retryCount"] == 1, "one retry of the failed operation", recovery)
    return results


def main():
    """Run the feedback measurement CLI."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace")
    parser.add_argument("--base")
    args = parser.parse_args()
    trace = json.loads(Path(args.trace).read_text(encoding="utf8"))
    baseline = None
    if args.base:
        baseline = feedback_findings(json.loads(Path(args.base).read_text(encoding="utf8")))
    results = feedback_findings(trace, baseline)
    sys.stdout.write(json.dumps(results, indent=2) + "\n")
    return int(any(r["action"] == "block" for r in results))


if __name__ == "__main__":
    sys.exit(main())

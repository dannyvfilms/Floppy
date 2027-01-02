"""Toolbar geometry checks. Native measurements must be supplied in logical units."""

import argparse
import json
from pathlib import Path

SETTLED_FRAMES = 3


def intersect(a, b):
    """Rectangles use x, y, w, h in the same window coordinate space."""
    x, y = max(a["x"], b["x"]), max(a["y"], b["y"])
    right = min(a["x"] + a["w"], b["x"] + b["w"])
    bottom = min(a["y"] + a["h"], b["y"] + b["h"])
    return {"x": x, "y": y, "w": max(0, right - x), "h": max(0, bottom - y)}


def menu_result(trigger, menu, available, intrinsic_height, *, system_owned=False, reachable=None):
    """Evaluate placement when the occupied menu height is known."""
    if not all((trigger, menu, available)):
        return {"status": "unmeasured", "check": "menu geometry"}
    below = available["y"] + available["h"] - (trigger["y"] + trigger["h"])
    if system_owned or intrinsic_height is None or intrinsic_height > below:
        status, check = "review", "placement ownership or insufficient known space"
    elif (menu["y"] < trigger["y"] + trigger["h"] or
          min(menu["x"] + menu["w"], trigger["x"] + trigger["w"]) <= max(menu["x"], trigger["x"])):
        status, check = "fail", "menu must be below and overlap trigger"
    else:
        status, check = "pass", "menu follows trigger"
    return {"status": status, "check": check, "spaceBelow": below, "lastOptionReachable": reachable}


def line_result(triggers):
    """Check for a positive common vertical intersection."""
    if not triggers:
        return {"status": "unmeasured", "check": "trigger bounds"}
    top = max(r["y"] for r in triggers)
    bottom = min(r["y"] + r["h"] for r in triggers)
    return {"status": "pass" if top < bottom else "fail", "intersection": [top, bottom]}


def reachability_result(reachable):
    """Report observed last-option activation independently of placement."""
    return {"status": "unmeasured" if reachable is None else "pass" if reachable else "fail",
            "check": "last enabled option can be activated"}


def settled(frames, scale):
    """Check three ready frames for stable geometry and identity."""
    if len(frames) != SETTLED_FRAMES or scale <= 0 or any(not f.get("ready") or not f.get("id") for f in frames):
        return False
    if len({f["id"] for f in frames}) != 1:
        return False
    if any(f.get("context") != frames[0].get("context") for f in frames):
        return False
    keys = ("top", "x", "w", "h")
    if any("top" not in f for f in frames) or any(
            any(key in f for f in frames) and not all(key in f for f in frames) for key in keys):
        return False
    return all(max(f[key] for f in frames) - min(f[key] for f in frames) <= 1 / scale
               for key in keys if all(key in f for f in frames))


def movement(before, after, scale):
    """Compare settled positions under matching conditions."""
    if (not settled(before, scale) or not settled(after, scale) or before[0]["id"] != after[0]["id"]
            or before[0].get("context") != after[0].get("context")):
        return {"status": "inconclusive", "check": "settled same result"}
    delta = abs(before[-1]["top"] - after[-1]["top"])
    return {"status": "warn" if delta > 1 / scale else "pass", "delta": delta}


def main():
    """Evaluate a JSON measurement file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements", help="JSON measured window geometry and settled frames")
    args = parser.parse_args()
    with Path(args.measurements).open(encoding="utf-8") as source:
        data = json.load(source)
    results = {}
    if "triggers" in data:
        results["line"] = line_result(data["triggers"])
    if "menu" in data:
        available = data.get("available")
        for clip in data.get("clips", []):
            available = intersect(available, clip) if available else None
        results["menu"] = menu_result(data.get("trigger"), data["menu"], available,
                                     data.get("intrinsicHeight"), system_owned=data.get("systemOwned", False),
                                     reachable=data.get("lastOptionReachable"))
        results["reachability"] = reachability_result(data.get("lastOptionReachable"))
    if "before" in data and "after" in data:
        results["movement"] = movement(data["before"], data["after"], data.get("scale", 0))
    print(json.dumps(results, indent=2))  # noqa: T201


if __name__ == "__main__":
    main()

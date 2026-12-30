"""Evaluate rendered C-ACTION measurements from the shared review workflow."""
import argparse
import json
import math
import re
import sys
from pathlib import Path

if __package__:
    from scripts.surface_metrics import graphemes
else:
    from surface_metrics import graphemes

IDENTITY = ("owner", "occurrence", "platform", "scenario", "state")
TOUCH_WIDTH = 600
TOUCH_TARGET = 44
LABEL_BUDGET = 18


def target_minimum(platform, viewport, pointer, primary):
    """Return the required logical target size, or None without device evidence."""
    if platform == "ios":
        return 44
    if platform == "android":
        return 48
    if platform == "web":
        if not isinstance(viewport, (list, tuple)) or not viewport or pointer not in ("fine", "coarse"):
            return None
        if primary is None:
            return None
        return 32 if primary else 24
    return None


def action_findings(snapshot, baseline=None):
    """Evaluate independent assertions without treating missing fields as passes."""
    results = []
    identity = {key: snapshot.get(key) for key in IDENTITY}
    source = snapshot.get("source")
    valid_source = source == {"web": "web-rendered", "ios": "ios-resolved",
                              "android": "android-resolved"}.get(snapshot.get("platform")) and source is not None

    def add(check, occurrence, status, expected, actual, proposal=False):
        action = {"pass": "none", "observed": "none", "unmeasured": "unmeasured", "review": "review",
                  "inapplicable": "none", "fail": "review"}[status]
        if status == "fail" and proposal:
            action = "warning"
        elif status == "fail" and valid_source and all(identity.values()):
            matching = [r for r in (baseline or []) if r.get("identity") == identity
                        and r.get("check") == check and r.get("occurrence") == occurrence
                        and r.get("source") == source]
            if len(matching) == 1:
                action = {"pass": "block", "fail": "existing_debt"}.get(matching[0]["status"], "review")
        if (not valid_source or not all(identity.values())) and action in ("block", "existing_debt", "none") and status != "inapplicable":
            action = "review"
        results.append({"identity": identity, "source": source, "check": check, "occurrence": occurrence,
                            "status": status, "expected": expected, "actual": actual, "action": action})

    actions = snapshot.get("actions")
    if not isinstance(actions, list):
        add("inventory", "view", "unmeasured", "resolved active actions", None)
        return results
    targets = {}
    for item in actions:
        if item.get("active") is False:
            continue
        if item.get("active") is not True or not item.get("id"):
            add("inventory", item.get("id", "?"), "unmeasured", "active owner and ID", item)
            continue
        target = item.get("hitTarget") or item["id"]
        if target in targets:
            previous = targets[target]
            shared = (previous.get("hitVerified") is True and item.get("hitVerified") is True
                      and previous.get("hitTarget") == item.get("hitTarget")
                      and all(previous.get(k) and previous.get(k) == item.get(k)
                              for k in ("decision", "command", "variant", "token")))
            if shared:
                previous = dict(previous)
                previous["visible"] = (True if True in (previous.get("visible"), item.get("visible"))
                                       else False if previous.get("visible") is False and item.get("visible") is False else None)
                targets[target] = previous
            elif previous != item:
                add("duplicate-target", target, "review", "one resolved hit target", item["id"])
            continue
        targets[target] = item

    decision_counts, viewport_count = {}, 0
    decision_unknown = viewport_unknown = snapshot.get("inventoryComplete") is not True
    for target, item in targets.items():
        decision = item.get("decision")
        if not item.get("tokenResolved") or not item.get("variant") or not item.get("token"):
            decision_unknown = True
            if item.get("visible") is not False:
                viewport_unknown = True
        else:
            filled = item["variant"] == "filled" and item["token"] == "accentStrong"  # noqa: S105
            if filled:
                if decision:
                    decision_counts[decision] = decision_counts.get(decision, 0) + 1
                else:
                    decision_unknown = True
                if item.get("visible") is True:
                    viewport_count += 1
                elif item.get("visible") is not False:
                    viewport_unknown = True
        if item.get("visible") is not True:
            continue
        role = item.get("role")
        if role == "icon" or item.get("iconOnly") is True:
            name = item.get("name")
            status = ("unmeasured" if not item.get("nameResolved") else
                      "review" if isinstance(name, str) and name.strip() and item.get("ambiguousName") else
                      "pass" if isinstance(name, str) and name.strip() else "fail")
            add("icon-name", target, status, "nonblank resolved accessible name", name)
        if item.get("destructive") is True:
            status = ("unmeasured" if not item.get("tokenResolved") or item.get("confirmation") is None else
                      "fail" if item.get("variant") == "filled" and item.get("token") == "danger"
                      and item.get("confirmation") is False else "pass")
            add("danger-confirmation", target, status, "filled danger only in confirmation", {
                "variant": item.get("variant"), "confirmation": item.get("confirmation")})
        if item.get("enabled") is True:
            minimum = target_minimum(snapshot.get("platform"), snapshot.get("viewport"),
                                     snapshot.get("pointer"), item.get("primary"))
            rect = item.get("hitRect")
            measured = isinstance(rect, dict) and all(isinstance(rect.get(k), (int, float)) for k in ("w", "h"))
            status = ("unmeasured" if minimum is None or not measured or not item.get("hitVerified") else
                      "review" if item.get("irregular") else
                      "pass" if min(rect["w"], rect["h"]) >= minimum else "fail")
            add("target", target, status, minimum, rect)
            viewport = snapshot.get("viewport")
            if (snapshot.get("platform") == "web" and isinstance(viewport, (list, tuple))
                    and viewport and viewport[0] < TOUCH_WIDTH and snapshot.get("pointer") == "coarse"):
                touch = ("unmeasured" if not measured or not item.get("hitVerified") else
                         "review" if item.get("irregular") else
                         "pass" if min(rect["w"], rect["h"]) >= TOUCH_TARGET else "fail")
                add("target-touch-default", target, touch, TOUCH_TARGET, rect, proposal=True)
        label = item.get("label")
        if isinstance(label, str) and item.get("authoredCopy") is True:
            count = graphemes(label)
            calibration = snapshot.get("labelCalibration") or {}
            calibrated = (calibration.get("accepted") is True and calibration.get("revision")
                          and calibration.get("slot") == "button-label")
            add("label-length-proposal", target, ("fail" if count > LABEL_BUDGET else "pass") if calibrated
                else "observed", LABEL_BUDGET, count, True)
        if "labelFit" in item:
            fit = item["labelFit"]
            status = "unmeasured" if fit is None else "fail" if fit == "truncated" else "pass" if fit in ("single", "wrapped") else "review"
            add("label-fit", target, status, "full label, wrapping allowed at accessibility sizes", fit)
            if fit == "wrapped":
                add("label-reflow", target, "review", "grow or move toolbar action before wrapping", item.get("reflow"))

    for decision, count in decision_counts.items():
        add("accent-decision", decision, "fail" if count > 1 else "unmeasured" if decision_unknown else "pass", 1, count)
    if not decision_counts and decision_unknown:
        add("accent-decision", "unknown", "unmeasured", 1, None)
    add("accent-viewport", "view", "fail" if viewport_count > 1 else "unmeasured" if viewport_unknown else "pass", 1, viewport_count)

    width_series = snapshot.get("widthSeries", [])
    for item in targets.values():
        if item.get("visible") is True and not any(s.get("id") == item["id"] for s in width_series):
            add("width", item["id"], "unmeasured", "identical settled outer widths", None)
    for series in width_series:
        occurrence = series.get("id", "?")
        widths = series.get("widths", {})
        if series.get("dismissed") is True and series.get("dismissalVerified") is True:
            add("width", occurrence, "inapplicable", "stable outer width", "dismissed")
        elif not series.get("sameContext") or not series.get("settled") or not all(
            isinstance(widths.get(k), (int, float)) for k in ("idle", "busy", "done")
        ) or not isinstance(snapshot.get("scale"), (int, float)) or snapshot["scale"] <= 0:
            add("width", occurrence, "unmeasured", "identical settled outer widths", widths)
        else:
            scale = snapshot["scale"]
            pixels = [math.floor(widths[k] * scale + .5) for k in ("idle", "busy", "done")]
            add("width", occurrence, "pass" if len(set(pixels)) == 1 else "fail", "identical physical widths", pixels)
    return results


def web_action_observation(page, selector, metadata):
    """Collect a settled control in an existing review page. Supply owner tokens separately."""
    locator = page.locator(selector)
    if locator.count() != 1:
        return {**metadata, "active": None}
    result = locator.evaluate("""el => {
      const r = el.getBoundingClientRect(), s = getComputedStyle(el);
      const visible = r.width > 0 && r.height > 0 && s.visibility === 'visible'
        && r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight;
      let verified = visible && r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight
        && s.transform === 'none' && getComputedStyle(el, '::before').content === 'none'
        && getComputedStyle(el, '::after').content === 'none';
      const hit = (x,y) => { const t = document.elementFromPoint(x,y); return t && (t === el || el.contains(t)); };
      if (verified) {
        for (let x = r.left + .5; x < r.right; x += 1) if (!hit(x, r.top+r.height/2)) verified = false;
        for (let y = r.top + .5; y < r.bottom; y += 1) if (!hit(r.left+r.width/2, y)) verified = false;
        for (let p = el.parentElement; p; p = p.parentElement) {
          const ps = getComputedStyle(p), b = p.getBoundingClientRect();
          if (['hidden','clip','scroll','auto'].includes(ps.overflowX) && (r.left < b.left || r.right > b.right)) verified = false;
          if (['hidden','clip','scroll','auto'].includes(ps.overflowY) && (r.top < b.top || r.bottom > b.bottom)) verified = false;
          if (p.inert || ps.visibility !== 'visible' || Number(ps.opacity) === 0) verified = false;
        }
      }
      return {visible, hitRect:{x:r.x,y:r.y,w:r.width,h:r.height}, hitVerified:verified,
        enabled:!el.matches(':disabled,[aria-disabled=true]'), label:el.innerText.trim()};
    }""")
    # Playwright's accessibility snapshot resolves references and platform names.
    snapshot = locator.aria_snapshot()
    match = re.match(r'^- (button|link)(?: ("(?:[^"\\\\]|\\\\.)*"))?', snapshot)
    name = json.loads(match[2]) if match and match[2] else "" if match else None
    return {**metadata, **result, "name": name, "nameResolved": bool(match)}


def main():
    """Run the action measurement CLI."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    parser.add_argument("--base")
    args = parser.parse_args()
    with Path(args.snapshot).open(encoding="utf8") as stream:
        snapshot = json.load(stream)
    baseline = None
    if args.base:
        with Path(args.base).open(encoding="utf8") as stream:
            baseline = action_findings(json.load(stream))
    results = action_findings(snapshot, baseline)
    sys.stdout.write(json.dumps(results, indent=2) + "\n")
    return int(any(r["action"] == "block" for r in results))


if __name__ == "__main__":
    sys.exit(main())

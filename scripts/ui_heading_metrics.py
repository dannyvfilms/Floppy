"""Evaluate heading ownership, placement and geometry in shared surface observations."""
import argparse
import json
import math
import sys
from pathlib import Path

SOURCES = {"web": "web-rendered", "ios": "ios-resolved", "android": "android-resolved"}
IDENTITY = ("owner", "occurrence", "platform", "scenario", "state")
GAPS = {"page": (24, 24), "section": (12, 12), "rail": (8, 12), "group": (8, 8)}
COMPACT_WIDTH = 600
EXPANDED_WIDTH = 840
WIDE_WIDTH = 1200
DECORATION_MAX = 32
PAGE_ACTION_MAX = 2


def box(value):
    """Return a measured rectangle when all coordinates are present."""
    if not isinstance(value, dict) or not all(isinstance(value.get(k), (int, float)) for k in ("x", "y", "w", "h")):
        return None
    return value if value["w"] >= 0 and value["h"] >= 0 else None


def heading_findings(snapshot, baseline=None):
    """Evaluate independent heading checks against a matched baseline."""
    identity = {k: snapshot.get(k) for k in IDENTITY}
    source = snapshot.get("source")
    valid = bool(all(identity.values()) and source and SOURCES.get(snapshot.get("platform")) == source
                 and snapshot.get("settled") is True)
    scale = snapshot.get("scale")
    results = []

    def add(check, occurrence, status, expected, actual, must=False):
        action = {"pass": "none", "fail": "review" if must else "warning", "review": "review",
                  "unmeasured": "unmeasured", "observed": "none"}[status]
        if not valid:
            action = "review"
        elif status == "fail" and must:
            matching = [r for r in baseline or [] if r.get("identity") == identity and r.get("source") == source
                        and r.get("check") == check and r.get("occurrence") == occurrence]
            if len(matching) == 1:
                action = {"pass": "block", "fail": "existing_debt"}.get(matching[0]["status"], "review")
        results.append({"identity": identity, "source": source, "check": check, "occurrence": occurrence,
                        "status": status, "expected": expected, "actual": actual, "action": action})

    def test(check, occurrence, condition, expected, actual, must=False):
        add(check, occurrence, "unmeasured" if condition is None else "pass" if condition else "fail",
            expected, actual, must)

    for pane in snapshot.get("pages", []):
        pid = pane.get("id", "?")
        if pane.get("active") is False or pane.get("kind") == "sheet":
            continue
        titles = pane.get("titles")
        if pane.get("active") is not True or not isinstance(titles, list):
            add("page-title-count", pid, "unmeasured", 1, None, True)
            continue
        owners = {t.get("ownerId") for t in titles if t.get("active") is True and t.get("ownerId")
                  and (t.get("title") or t.get("accessibleTitle"))}
        unknown = any(t.get("active") is None or (t.get("active") is True and (
            not t.get("ownerId") or not (t.get("title") or t.get("accessibleTitle")))) for t in titles)
        count = len(owners)
        condition = False if count > 1 else None if unknown or not pane.get("titleInventoryComplete") else count == 1
        test("page-title-count", pid, condition, 1, sorted(owners), True)
        for title in titles:
            if title.get("active") is not True or not title.get("destinationId"):
                continue
            if title.get("repeatsDestination") is True and title.get("destinationVerified") is not True:
                add("settings-repeat", title.get("ownerId", "?"), "unmeasured", "verified destination identity", None, True)
            if title.get("repeatsDestination") is True and title.get("destinationVerified") is True:
                test("settings-repeat", title.get("ownerId", "?"), False, "no repeated destination heading", title, True)
    for heading in snapshot.get("headings", []):
        if heading.get("active") is False:
            continue
        if heading.get("active") is not True:
            add("heading-owner", heading.get("id", "?"), "unmeasured", "active rendered owner", None)
            continue
        hid = heading.get("id", "?")
        level = heading.get("level")
        if heading.get("roleVerified") is True and heading.get("role") and heading.get("expectedRole"):
            test("heading-role", hid, heading["role"] == heading["expectedRole"], heading["expectedRole"], heading["role"])
        elif "role" in heading:
            add("heading-role", hid, "unmeasured", "resolved role and contract role", heading.get("role"))
        if "expectedTypography" in heading:
            actual, expected = heading.get("typography"), heading["expectedTypography"]
            known = isinstance(actual, dict) and isinstance(expected, dict) and all(k in actual for k in expected)
            test("heading-typography", hid, None if not known else all(actual[k] == v for k, v in expected.items()),
                 expected, actual)
        if heading.get("headingOnlyBox") is True:
            test("heading-box", hid, False, "no separate heading-only box", True)
        decoration = heading.get("decoration")
        if isinstance(decoration, dict):
            known = isinstance(decoration.get("width"), (int, float)) and isinstance(decoration.get("insideSection"), bool)
            test("decoration", hid, None if not known else decoration["insideSection"] and decoration["width"] <= DECORATION_MAX,
                 "inside section and at most 32", decoration)
        supporting = heading.get("supporting")
        if isinstance(supporting, list):
            slots = {s.get("id") for s in supporting if s.get("visible") is True and s.get("id")}
            known = heading.get("supportInventoryComplete") is True and all(
                s.get("visible") is not None and s.get("id") for s in supporting)
            test("support-count", hid, False if len(slots) > 1 else len(slots) <= 1 if known else None,
                 "at most one supporting slot", sorted(slots), True)
            for support in supporting:
                if support.get("visible") is not True:
                    continue
                lines = support.get("lines")
                count = len(lines) if isinstance(lines, list) and all(box(r) for r in lines) else None
                if level != "page":
                    test("support-lines", hid + "/" + str(support.get("id")), None if count is None else count <= 1,
                         "one line", count, True)
                elif count is not None and count > 1:
                    add("support-lines", hid, "review", "one or two lines", count)
            if level == "group":
                test("group-subtitle", hid, False if slots else True if known else None, "no group subtitle", sorted(slots), True)
        lines = heading.get("lines")
        content = box(heading.get("contentRect"))
        actions = heading.get("actions")
        if level in GAPS:
            bounds = [box(r) for r in lines] if isinstance(lines, list) else []
            trailing = [box(a.get("rect")) for a in actions] if isinstance(actions, list) else []
            support_bounds = []
            support_known = isinstance(supporting, list) and heading.get("supportInventoryComplete") is True
            for support in supporting or []:
                if support.get("visible") is False:
                    continue
                support_lines = support.get("lines")
                if support.get("visible") is not True or not isinstance(support_lines, list) or not support_lines:
                    support_known = False
                else:
                    support_bounds.extend(box(r) for r in support_lines)
            if (bounds and all(bounds) and content and isinstance(scale, (int, float)) and scale > 0
                    and isinstance(actions, list) and all(trailing) and support_known and all(support_bounds)):
                bottom = max(r["y"] + r["h"] for r in bounds + trailing + support_bounds)
                gap = content["y"] - bottom
                lo, hi = GAPS[level]
                px = math.floor(content["y"] * scale + .5) - math.floor(bottom * scale + .5)
                test("following-gap", hid, math.floor(lo*scale + .5) <= px <= math.floor(hi*scale + .5),
                     [lo, hi], gap)
            else:
                add("following-gap", hid, "unmeasured", GAPS[level], None)
        if level == "page" and isinstance(actions, list):
            direct = sum(a.get("kind") != "toolbar" for a in actions)
            toolbars = sum(a.get("kind") == "toolbar" for a in actions)
            test("action-capacity", hid, (direct <= PAGE_ACTION_MAX and toolbars == 0) or (direct == 0 and toolbars == 1),
                 "two direct actions or one toolbar", len(actions))
        if level in ("section", "rail", "group") and isinstance(actions, list):
            limit = 0 if level == "group" else 1
            test("action-capacity", hid, len(actions) <= limit, limit, len(actions))
        if level in GAPS and not isinstance(actions, list):
            add("action-capacity", hid, "unmeasured", "active action inventory", None)
        width = heading.get("innerWidth")
        if isinstance(width, (int, float)):
            band = ("compact" if width < COMPACT_WIDTH else "medium" if width < EXPANDED_WIDTH
                    else "expanded" if width < WIDE_WIDTH else "wide")
            placement = heading.get("subtitlePlacement")
            if placement == "inline":
                test("subtitle-placement", hid, width >= EXPANDED_WIDTH, "below until 840", band)
        if isinstance(lines, list) and lines and box(lines[0]) and isinstance(actions, list):
            first = box(lines[0])
            for action in actions:
                if action.get("kind") not in ("contextual", "selector"):
                    continue
                label, control = box(action.get("labelRect")), box(action.get("rect"))
                direction = heading.get("direction")
                if not label or not control or direction not in ("ltr", "rtl"):
                    add("first-line-action", hid, "unmeasured", "trailing on first line", None)
                    continue
                center = label["y"] + label["h"] / 2
                trailing = (control["x"] >= first["x"] + first["w"] if direction == "ltr"
                            else control["x"] + control["w"] <= first["x"])
                compact_selector = (action.get("kind") == "selector" and isinstance(width, (int, float))
                                    and width < COMPACT_WIDTH)
                aligned = first["y"] <= center <= first["y"] + first["h"] and trailing
                if compact_selector and action.get("ownLineVerified") is True:
                    heading_rect = box(heading.get("headingRect"))
                    if heading_rect:
                        aligned = (label["y"] >= first["y"] + first["h"] and
                                   (control["x"] + control["w"] <= heading_rect["x"] + heading_rect["w"]
                                    if direction == "ltr" else control["x"] >= heading_rect["x"]))
                    else:
                        add("first-line-action", hid, "unmeasured", "compact selector within heading", None)
                        continue
                test("first-line-action", hid, aligned, "trailing on first line or compact selector line",
                     {"first": first, "label": label, "control": control, "direction": direction},
                     action.get("kind") == "contextual")
        elif isinstance(actions, list) and any(a.get("kind") in ("contextual", "selector") for a in actions):
            add("first-line-action", hid, "unmeasured", "first title line and action bounds", None)
        selector = heading.get("selector")
        if isinstance(selector, dict):
            scope = selector.get("scope")
            known = selector.get("scopeVerified") is True
            placement = selector.get("placement")
            test("selector-scope", hid, None if not known or scope not in ("page", "section") or not placement else
                 placement == "view-toolbar" if scope == "page" else placement in ("trailing", "section", "compact"),
                 "page selectors in view toolbar", selector, True)
            if selector.get("context") in ("statistics", "related"):
                expected = "StatisticsMenu" if snapshot.get("platform") == "ios" else "ToolbarMenu"
                test("selector-owner", hid, None if not selector.get("componentVerified") else
                     selector.get("component") == expected, expected, selector.get("component"), True)
            if selector.get("context") == "external-chart":
                test("chart-heading", hid, None if not selector.get("componentVerified") else
                     selector.get("component") == "StatisticsSectionHeading" and selector.get("placement") == "trailing",
                     "StatisticsSectionHeading with trailing selector", selector, True)
            if isinstance(selector.get("titleSize"), (int, float)) and isinstance(selector.get("referenceTitleSize"), (int, float)):
                test("title-size", hid, selector["titleSize"] == selector["referenceTitleSize"],
                     selector["referenceTitleSize"], selector["titleSize"], True)
    return results


# The existing review workflow supplies the page and verified owner selectors.
# No component or role is inferred from a tag name or a matching color.
WEB_HEADING = r"""config => {
  const pick = (spec, base=document) => {
    if (!spec) return null;
    if (Number.isInteger(spec.ancestor)) {
      let node=base;
      for (let i=0; i<spec.ancestor && node; i++) node=node.parentElement;
      if (!node || !spec.childSelector) return node;
      const matches=[...node.querySelectorAll(spec.childSelector)]
        .filter(el => spec.text == null || el.textContent.trim() === spec.text);
      return matches.length === 1 ? matches[0] : null;
    }
    if (!spec.selector) return null;
    const matches = [...document.querySelectorAll(spec.selector)]
      .filter(el => spec.text == null || el.textContent.trim() === spec.text);
    return matches.length === 1 ? matches[0] : null;
  };
  const rect = el => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return r.width && r.height ? {x:r.x,y:r.y,w:r.width,h:r.height} : null;
  };
  const lines = el => {
    if (!el) return null;
    const style = getComputedStyle(el), height = parseFloat(style.lineHeight);
    if (!Number.isFinite(height)) return null;
    for (const child of el.querySelectorAll('*')) {
      const cs = getComputedStyle(child);
      if (cs.fontSize !== style.fontSize || cs.lineHeight !== style.lineHeight) return null;
    }
    const range = document.createRange();
    range.selectNodeContents(el);
    const groups = [];
    for (const r of range.getClientRects()) {
      if (!r.width || !r.height) continue;
      const center = (r.top+r.bottom)/2;
      let group = groups.find(g => Math.abs(g.center-center) < 1);
      if (!group) { group={center,left:r.left,right:r.right}; groups.push(group); }
      else { group.left=Math.min(group.left,r.left); group.right=Math.max(group.right,r.right); }
    }
    return groups.sort((a,b)=>a.center-b.center).map(g => ({
      x:g.left,y:g.center-height/2,w:g.right-g.left,h:height
    }));
  };
  const pages = (config.pages || []).map(p => ({...p, titles:(p.titles || []).map(t => {
    const el=pick(t);
    return {...t, title:el?.textContent.trim() || t.accessibleTitle || '',
      active:t.active === false ? false : el ? Boolean(rect(el)) : null};
  })}));
  const headings = (config.headings || []).map(h => {
    const el=pick(h), content=pick(h.content,el), root=pick(h.root,el);
    const style=el && getComputedStyle(el);
    return {...h, selector:h.selectorEvidence || null, active:el ? Boolean(rect(el)) : null, lines:lines(el),
      contentRect:rect(content), headingRect:rect(root),
      typography:style ? {fontSize:parseFloat(style.fontSize),lineHeight:parseFloat(style.lineHeight),
        weight:Number(style.fontWeight)} : null,
      innerWidth:root ? root.clientWidth : null,
      direction:el ? getComputedStyle(el).direction : null,
      actions:Array.isArray(h.actions) ? h.actions.map(a=>({...a,rect:rect(pick(a,el)),labelRect:rect(pick(a.label,el))})) : null,
      supporting:Array.isArray(h.supporting) ? h.supporting.map(s=>{
        const node=pick(s,el);
        return {...s,visible:node ? Boolean(rect(node)) : null,lines:lines(node)};
      }) : null};
  });
  const headingInventory=[...document.querySelectorAll('h1,[role="heading"][aria-level="1"]')]
    .filter(el => rect(el) && getComputedStyle(el).visibility === 'visible' && !el.closest('[aria-hidden="true"], [inert]'))
    .map(el=>({text:el.textContent.trim().slice(0,100),tag:el.tagName,region:el.closest('main,nav,header,aside')?.tagName || null}));
  return {pages,headings,headingInventory};
}"""


def web_heading_observation(page, config, identity):
    """Measure configured owners on the existing settled Playwright review page."""
    page.evaluate("() => document.fonts.ready")
    first = page.evaluate(WEB_HEADING, config)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    second = page.evaluate(WEB_HEADING, config)
    return {**identity, **second, "source": "web-rendered", "settled": first == second}


def main():
    """Run the heading measurement CLI."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    parser.add_argument("--base")
    args = parser.parse_args()
    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf8"))
    baseline = heading_findings(json.loads(Path(args.base).read_text(encoding="utf8"))) if args.base else None
    results = heading_findings(snapshot, baseline)
    sys.stdout.write(json.dumps(results, indent=2) + "\n")
    return int(any(r["action"] == "block" for r in results))


if __name__ == "__main__":
    sys.exit(main())

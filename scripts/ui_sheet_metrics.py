"""Measure active sheet navigation, header and action placement."""

import argparse
import json
import re
import sys
from pathlib import Path

EXPECTED_IMAGES = {"copy": "doc.on.doc", "share": "square.and.arrow.up", "download": "arrow.down.circle"}
TITLE_BUDGET = 24
SUBTITLE_BUDGET = 32
ROUNDING = 1


def sheet_findings(snapshot):
    """Evaluate one active presenter snapshot. Missing evidence remains unmeasured."""
    findings = []

    def add(status, check, actual):
        findings.append({"status": status, "check": check, "actual": actual})

    if snapshot.get("visible") is False:
        return findings
    if snapshot.get("visible") is not True or not snapshot.get("presenter") or snapshot.get("level") is None:
        add("unmeasured", "presenter", "Missing active presenter or route level")
        return findings
    level = snapshot["level"]
    backs, close = snapshot.get("backs"), snapshot.get("close")
    if backs is None or close is None:
        add("unmeasured", "back_count", "Missing Back or Close ownership")
    else:
        expected = 0 if level == 0 else 1
        valid = len(backs) == expected and all(b.get("owner") == "presenter" for b in backs)
        add("pass" if valid else "block", "back_count", {"count": len(backs), "expected": expected})
        if not close.get("rect") or close.get("owner") != "presenter":
            add("block" if close.get("owner") else "unmeasured", "close_owner", close)
        else:
            add("pass", "close_owner", close["rect"])
    if snapshot.get("bodyBacks") is None:
        add("unmeasured", "body_back", "Body Back ownership unavailable")
    else:
        count = len(snapshot["bodyBacks"])
        add("block" if count else "pass", "body_back", count)

    title = snapshot.get("title")
    if not title or not title.get("rect"):
        add("unmeasured", "title", "Missing current title bounds")
    else:
        add("pass", "title", title["rect"])
        if len(title.get("text", "")) > TITLE_BUDGET:
            add("warn", "title_budget", len(title["text"]))
    headings = snapshot.get("headings")
    if headings is None or not title:
        add("unmeasured", "duplicate_title", "Missing heading or title identity")
    else:
        duplicates, uncertain = [], []
        for heading in headings:
            if not heading.get("visible", True):
                continue
            if title.get("key") and heading.get("key") == title["key"] and heading.get("scope") == "sheet":
                duplicates.append(heading.get("text"))
            elif heading.get("text") == title.get("text") and not heading.get("key"):
                uncertain.append(heading.get("text"))
        add("block" if duplicates else "review" if uncertain else "pass", "duplicate_title",
            {"duplicates": duplicates, "uncertain": uncertain})

    subtitle = snapshot.get("subtitle")
    if "subtitle" not in snapshot:
        add("unmeasured", "subtitle", "Subtitle presence unknown")
    elif subtitle:
        lines = subtitle.get("lines")
        add("unmeasured" if lines is None else "block" if lines > 1 else "pass", "subtitle_lines", lines)
        text = subtitle.get("text", "")
        if len(text) > SUBTITLE_BUDGET:
            add("warn", "subtitle_budget", len(text))
        if re.search(r"[/\\]|\b\w+\.\w{2,5}\b|\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", text, re.IGNORECASE):
            add("review", "subtitle_meaning", text)

    rail = snapshot.get("rail")
    rail_owner = rail.get("owner") if rail else None
    if snapshot.get("platform") == "ios" and rail_owner is None:
        add("unmeasured", "rail", "Active rail branch or accessibility container unavailable")
    if rail_owner not in {"system", "presenter", None, "none"}:
        add("review", "rail", rail_owner)
    in_rail = rail_owner in {"system", "presenter"}
    if in_rail and snapshot.get("platform") != "ios":
        add("review", "rail", "Rail ownership requires platform review")
    if not in_rail and title and title.get("rect") and close and close.get("rect"):
        t, c = title["rect"], close["rect"]
        aligned = t["y"] < c["y"] + c["h"] and c["y"] < t["y"] + t["h"]
        add("pass" if aligned else "block", "header_alignment", {"title": t, "close": c})
    reference = snapshot.get("headerReference")
    header = snapshot.get("header")
    if subtitle and not in_rail:
        if reference and header and close and close.get("rect"):
            actual = close["rect"]["y"] + close["rect"]["h"] / 2 - header["y"]
            expected = reference["closeCenterFromTop"]
            add("pass" if abs(actual - expected) <= ROUNDING else "block", "subtitle_shift",
                {"actual": actual, "reference": expected})
            if "titleCenterFromTop" in reference and title and title.get("rect"):
                actual_title = title["rect"]["y"] + title["rect"]["h"] / 2 - header["y"]
                expected_title = reference["titleCenterFromTop"]
                add("pass" if abs(actual_title - expected_title) <= ROUNDING else "block", "title_shift",
                    {"actual": actual_title, "reference": expected_title})
        else:
            add("unmeasured", "subtitle_shift", "No matching header without subtitle")

    scroll, actions = snapshot.get("scroll"), snapshot.get("actions")
    if scroll is None or actions is None:
        add("unmeasured", "action_placement", "Missing scroll owner or action collection")
        return findings
    viewport = snapshot.get("viewport")
    pane = snapshot.get("pane")
    if viewport and all(k in scroll for k in ("x", "y", "w", "h")):
        bounds = pane or {"x": 0, "y": 0, "w": viewport["w"], "h": viewport["h"]}
        contained = (scroll["x"] >= bounds["x"] - ROUNDING and scroll["y"] >= bounds["y"] - ROUNDING
                     and scroll["x"] + scroll["w"] <= bounds["x"] + bounds["w"] + ROUNDING
                     and scroll["y"] + scroll["h"] <= bounds["y"] + bounds["h"] + ROUNDING)
        add("pass" if contained else "block", "scroll_bounds", {"scroll": scroll, "bounds": bounds})
    else:
        add("unmeasured", "scroll_bounds", "Missing viewport or scroll geometry")
    if in_rail:
        rail = snapshot["rail"]
        content, rail_close, rail_actions = rail.get("contentRect"), rail.get("closeRect"), rail.get("actionsRect")
        if content and rail_close and rail_actions:
            top = abs(rail_close["y"] - content["y"]) <= ROUNDING
            bottom = abs(rail_actions["y"] + rail_actions["h"] - content["y"] - content["h"]) <= ROUNDING
            add("pass" if top and bottom else "block", "rail_placement", {"top": top, "bottom": bottom})
        else:
            add("unmeasured", "rail_placement", "Missing active rail bounds")
    for action in actions:
        key = action.get("key")
        if action.get("owner") is None or action.get("inScroll") is None:
            add("unmeasured", f"action_owner:{key}", "Missing action ownership")
        else:
            valid = action["owner"] == ("rail" if in_rail else "presenter") and not action["inScroll"]
            add("pass" if valid else "block", f"action_owner:{key}", action)
        visible = action.get("visible")
        add("unmeasured" if visible is None else "pass" if visible else "block", f"action_visible:{key}", visible)
        token = action.get("token")
        if key in EXPECTED_IMAGES:
            add("unmeasured" if token is None else "pass" if token == EXPECTED_IMAGES[key] else "warn",
                f"action_image:{key}", token)
        if action.get("disabled"):
            blocked = action.get("activationBlocked")
            add("unmeasured" if blocked is None else "pass" if blocked else "block", f"disabled:{key}", blocked)
    keys = [a.get("key") for a in actions]
    if "copy" in keys:
        for other in ("share", "download"):
            if other not in keys:
                continue
            copy, handoff = actions[keys.index("copy")], actions[keys.index(other)]
            for field in ("visualOrder", "axOrder"):
                a, b = copy.get(field), handoff.get(field)
                add("unmeasured" if a is None or b is None else "pass" if a < b else "warn",
                    f"{field}:{other}", [a, b])
    alignment = snapshot.get("actionAlignment")
    if actions and not in_rail:
        add("unmeasured" if alignment is None else "pass" if alignment == "end" else "block",
            "action_alignment", alignment)
    return findings


def transition_findings(snapshots):
    """Compare the restored parent and the closed sheet with their opening states."""
    phases = {s.get("phase"): s for s in snapshots}
    result = []

    def add(status, check, actual):
        result.append({"status": status, "check": check, "actual": actual})

    root, returned = phases.get("root"), phases.get("return")
    if root and returned:
        if any(s.get("anchor") is None or s.get("filter") is None for s in (root, returned)):
            add("unmeasured", "back_restore", "Missing filter or first visible anchor")
        else:
            a, b = root["anchor"], returned["anchor"]
            same = a.get("key") == b.get("key") and abs(a.get("offset", 0) - b.get("offset", 0)) <= ROUNDING
            same = same and root["filter"] == returned["filter"]
            add("pass" if same else "block", "back_restore", {"before": a, "after": b})
    else:
        add("unmeasured", "back_restore", "Root and return snapshots required")
    closed = phases.get("close")
    if closed is None or closed.get("visible") is None:
        add("unmeasured", "close_all", "Close transition unavailable")
    else:
        add("block" if closed["visible"] else "pass", "close_all", closed["visible"])
    return result


WEB_SNAPSHOT = """({spec, step}) => {
  const selectors = {...spec.selectors, ...step.selectors};
  const visible = e => !!e && !!e.getClientRects().length &&
    getComputedStyle(e).visibility !== 'hidden' && !e.closest('[aria-hidden=true], [inert]');
  const one = (name, root = document) => {
    const s = selectors[name]; return s ? root.querySelector(s) : null;
  };
  const all = (name, root = document) => selectors[name] ?
    [...root.querySelectorAll(selectors[name])].filter(visible) : null;
  const rect = e => {
    if (!e) return null;
    const r = e.getBoundingClientRect();
    return {x: r.x, y: r.y, w: r.width, h: r.height};
  };
  const onScreen = e => {
    const r = e.getBoundingClientRect();
    if (r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight) return false;
    for (let p=e.parentElement; p && p!==document.documentElement; p=p.parentElement) {
      const s=getComputedStyle(p), b=p.getBoundingClientRect();
      if (['hidden','clip','auto','scroll'].includes(s.overflowX) && (r.left < b.left-1 || r.right > b.right+1)) return false;
      if (['hidden','clip','auto','scroll'].includes(s.overflowY) && (r.top < b.top-1 || r.bottom > b.bottom+1)) return false;
    }
    return true;
  };
  const lineCount = e => {
    if (!e) return null;
    const range = document.createRange(); range.selectNodeContents(e);
    const ys = [];
    for (const r of range.getClientRects()) if (r.width && r.height && !ys.some(y => Math.abs(y-r.y)<=1)) ys.push(r.y);
    return ys.length;
  };
  const presenter = one('presenter');
  const result = {phase: step.phase, level: step.level ?? spec.level, platform: 'web',
    visible: visible(presenter), presenter: spec.presenter, locale: spec.locale || document.documentElement.lang,
    theme: spec.theme, textScale: spec.textScale, viewport: {w: innerWidth, h: innerHeight},
    pane: rect(one('pane')) || (spec.pane || null), rail: {owner: 'none'},
    referencePhase: step.referencePhase || spec.referencePhase || null};
  if (!result.visible) return result;
  const item = (e, owner) => visible(e) ? {rect: rect(e), text: e.innerText || '',
    name: e.getAttribute('aria-label') || e.innerText || '', owner} : null;
  const title = one('title'), subtitle = one('subtitle'), header = one('header');
  result.title = item(title, 'presenter');
  if (result.title) result.title.key = step.titleKey || spec.titleKey || null;
  result.header = rect(header);
  result.subtitle = subtitle && visible(subtitle) ? {...item(subtitle, 'presenter'), lines: lineCount(subtitle)} : null;
  result.close = item(one('close'), 'presenter');
  result.backs = all('back')?.map(e => item(e, header?.contains(e) ? 'presenter' : 'body')) ?? null;
  result.bodyBacks = all('bodyBack')?.map(e => item(e, 'body')) ?? null;
  result.headings = all('bodyHeading')?.map(e => ({...item(e, 'body'), visible: true,
    key: e.getAttribute('data-title-key'), scope: e.getAttribute('data-title-scope') || null})) ?? null;
  const scroll = one('scroll');
  result.scroll = scroll ? {...rect(scroll), top: scroll.scrollTop, height: scroll.scrollHeight,
    clientHeight: scroll.clientHeight, clippingAncestor: getComputedStyle(scroll).overflowY} : null;
  const rows = all('row');
  if (scroll && rows) {
    const bounds = scroll.getBoundingClientRect();
    const first = rows.find(e => {const r=e.getBoundingClientRect(); return r.bottom > bounds.top && r.top < bounds.bottom;});
    result.anchor = first ? {key: first.getAttribute(spec.rowKey || 'data-testid'),
      offset: first.getBoundingClientRect().top - bounds.top} : null;
    if (result.anchor && !result.anchor.key) result.anchor = null;
  }
  const filter = one('filter');
  result.filter = filter ? ((filter.value || filter.getAttribute('aria-label') || filter.innerText || '').trim() || null) : null;
  const footer = one('footer');
  result.actionAlignment = null;
  if (footer) {
    const style = getComputedStyle(footer);
    result.actionAlignment = ['flex-end', 'end'].includes(style.justifyContent) ? 'end' : style.justifyContent;
    const last = [...footer.children].filter(visible).at(-1);
    if (last && Math.abs(last.getBoundingClientRect().right - footer.getBoundingClientRect().right
      + parseFloat(style.paddingRight)) <= 1) result.actionAlignment = 'end';
  }
  const actionSpecs = step.actions ?? spec.actions;
  result.actions = actionSpecs ? actionSpecs.flatMap(a => {
    const e = document.querySelector(a.selector);
    if (!e || !visible(e)) return [{key: a.key, visible: false, owner: null, inScroll: null}];
    const disabled = e.matches(':disabled') || e.getAttribute('aria-disabled') === 'true';
    let activationBlocked = null;
    if (disabled && e.matches(':disabled')) {
      let fired = false;
      const intercept = event => {fired = true; event.preventDefault(); event.stopImmediatePropagation();};
      e.addEventListener('click', intercept, true); e.click(); e.removeEventListener('click', intercept, true);
      activationBlocked = !fired;
    }
    const r=e.getBoundingClientRect();
    const owner = footer?.contains(e) ? 'presenter' : 'body';
    const inScroll = scroll ? scroll.contains(e) : null;
    return [{key: a.key, label: e.getAttribute('aria-label') || e.innerText,
      token: a.tokenSource ? a.token : e.getAttribute('data-system-image'),
      tokenSource: a.tokenSource || null, rect: rect(e), owner, inScroll,
      visible: onScreen(e), disabled, activationBlocked, visualOrder: null, axOrder: null}];
  }) : null;
  if (result.actions) {
    const sorted = [...result.actions].sort((a,b) => Math.abs(a.rect.y-b.rect.y)>1 ?
      a.rect.y-b.rect.y : a.rect.x-b.rect.x);
    sorted.forEach((a,i) => a.visualOrder=i);
  }
  return result;
}"""


def accessibility_order(page, spec, snapshot):
    """Read browser accessibility-tree order for the selected action nodes."""
    if not snapshot.get("actions"):
        return
    session = page.context.new_cdp_session(page)
    try:
        root = session.send("DOM.getDocument")["root"]["nodeId"]
        nodes = session.send("Accessibility.getFullAXTree")["nodes"]
        by_id = {node["nodeId"]: node for node in nodes}
        order = {}

        def visit(node_id):
            node = by_id.get(node_id)
            if not node:
                return
            if not node.get("ignored") and node.get("backendDOMNodeId"):
                order.setdefault(node["backendDOMNodeId"], len(order))
            for child in node.get("childIds", []):
                visit(child)

        if nodes:
            visit(nodes[0]["nodeId"])
        actions = {a["key"]: a for a in snapshot["actions"]}
        for action in spec:
            if action["key"] not in actions:
                continue
            node_id = session.send("DOM.querySelector", {"nodeId": root, "selector": action["selector"]})["nodeId"]
            if node_id:
                backend = session.send("DOM.describeNode", {"nodeId": node_id})["node"]["backendNodeId"]
                actions[action["key"]]["axOrder"] = order.get(backend)
    finally:
        session.detach()


def web_snapshots(url, spec, storage_state=None):
    """Drive the specified active web presenter using an isolated browser context."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport=spec.get("viewport", {"width": 390, "height": 844}),
                                      storage_state=storage_state, color_scheme=spec.get("theme", "light"),
                                      extra_http_headers={"X-Real-IP": "127.0.0.1"})
        page = context.new_page()
        page.goto(url)
        page.wait_for_load_state("networkidle")
        snapshots = []
        for step in spec.get("steps", [{"phase": "root"}]):
            if step.get("click"):
                page.locator(step["click"]).click()
            if step.get("waitFor"):
                page.locator(step["waitFor"]).first.wait_for(state="visible")
            if step.get("waitForHidden"):
                page.locator(step["waitForHidden"]).first.wait_for(state="hidden")
            if "scrollFraction" in step:
                selector = step.get("selectors", {}).get("scroll") or spec["selectors"]["scroll"]
                page.locator(selector).evaluate("(e, f) => { e.scrollTop = (e.scrollHeight-e.clientHeight)*f; }",
                                                step["scrollFraction"])
            page.evaluate("""async () => {
              const animations = document.getAnimations().filter(a => a.effect?.getComputedTiming().endTime < 2000);
              await Promise.race([Promise.allSettled(animations.map(a => a.finished)),
                new Promise(resolve => setTimeout(resolve, 700))]);
              await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            }""")
            snapshot = page.evaluate(WEB_SNAPSHOT, {"spec": spec, "step": step})
            accessibility_order(page, step.get("actions", spec.get("actions", [])), snapshot)
            snapshots.append(snapshot)
        browser.close()
    return snapshots


def report(snapshots, base=None):
    """Evaluate snapshots and compare stable phase/check identities with a prior run."""
    phases = {s.get("phase"): s for s in snapshots}
    for snapshot in snapshots:
        reference = phases.get(snapshot.get("referencePhase"))
        if (reference and reference.get("presenter") == snapshot.get("presenter")
                and reference.get("level") == snapshot.get("level") and not reference.get("subtitle")
                and reference.get("header") and reference.get("title") and reference.get("close")):
            top = reference["header"]["y"]
            title, close = reference["title"]["rect"], reference["close"]["rect"]
            snapshot["headerReference"] = {"titleCenterFromTop": title["y"] + title["h"] / 2 - top,
                                           "closeCenterFromTop": close["y"] + close["h"] / 2 - top}
    findings = []
    for snapshot in snapshots:
        findings.extend({"phase": snapshot.get("phase"), **finding} for finding in sheet_findings(snapshot))
    findings.extend({"phase": "transition", **finding} for finding in transition_findings(snapshots))
    prior = {(f.get("phase"), f["check"]): f.get("candidateStatus", f["status"])
             for f in (base or {}).get("findings", [])}
    for finding in findings:
        if finding["status"] != "block":
            continue
        previous = prior.get((finding["phase"], finding["check"]))
        if previous in {"block", "existing_debt"}:
            finding["status"] = "existing_debt"
        elif previous not in {"pass", "warn"}:
            finding["status"] = "review"
            finding["candidateStatus"] = "block"
            finding["baseline"] = "No comparable measured baseline"
    return {"snapshots": snapshots, "findings": findings}


def read_json(path):
    """Read a supplied measurement or specification file."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main():
    """Measure a web presenter or evaluate native measurements."""
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url")
    source.add_argument("--metrics", help="JSON array of native snapshots")
    parser.add_argument("--spec", help="web selector and transition specification")
    parser.add_argument("--storage-state", help="private Playwright storage state")
    parser.add_argument("--base", help="prior JSON report")
    args = parser.parse_args()
    if args.url and not args.spec:
        parser.error("--url requires --spec")
    snapshots = read_json(args.metrics) if args.metrics else web_snapshots(args.url, read_json(args.spec), args.storage_state)
    result = report(snapshots, read_json(args.base) if args.base else None)
    print(json.dumps(result, indent=2))  # noqa: T201
    return int(any(f["status"] == "block" for f in result["findings"]))


if __name__ == "__main__":
    sys.exit(main())

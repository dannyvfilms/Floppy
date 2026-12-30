"""Measure selection controls in a real Playwright web session.

Selectors identify the actual owner, peers, visible label and optional cue.
Missing evidence is reported as unmeasured. Native measurements require a
separate accessibility/runtime capture.
"""

import argparse
import json
import os
from contextlib import suppress

SEGMENT_LIMIT = 4

MEASURE = """async ({group, option, label, cue}) => {
  const root = document.querySelector(group);
  if (!root) return null;
  const rect = el => {
    const r = el.getBoundingClientRect();
    return {x:r.x, y:r.y, w:r.width, h:r.height};
  };
  const visible = el => !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).opacity !== '0';
  const peers = [...root.querySelectorAll(option)].filter(visible);
  // A complete comparison is restricted to ordinary text-only controls.
  // Generated content, images, shadow roots and SVG need visual review.
  const nodes = [root, ...root.querySelectorAll('*')];
  let simplePaint = null;
  if (nodes.every(n => ['DIV','SPAN','BUTTON'].includes(n.tagName) && !n.shadowRoot) && crypto.subtle) {
    let complete = true;
    function paintProperties(s) {
      return [...s].filter(k => {
        if (['color','background-color'].includes(k)) return false;
        if (k === '-webkit-text-fill-color' && s.getPropertyValue(k) === s.color) return false;
        if (k === 'caret-color' && (s.caretColor === s.color || s.caretColor === 'auto')) return false;
        const side = /^(border-(?:top|right|bottom|left|block-start|block-end|inline-start|inline-end))-color$/.exec(k);
        if (side && (s.getPropertyValue(side[1] + '-width') === '0px' ||
            s.getPropertyValue(side[1] + '-style') === 'none')) return false;
        if (k === '-webkit-text-stroke-color' && s.getPropertyValue('-webkit-text-stroke-width') === '0px') return false;
        if (k === 'outline-color' && s.outlineStyle === 'none') return false;
        if (k === 'text-decoration-color' && s.textDecorationLine === 'none') return false;
        if (k === 'text-emphasis-color' && s.getPropertyValue('text-emphasis-style') === 'none') return false;
        if ((k === 'column-rule-color' || k === 'row-rule-color') &&
            s.getPropertyValue(k.replace('color', 'style')) === 'none') return false;
        return true;
      }).map(k => [k, s.getPropertyValue(k)]);
    }
    const entries = nodes.map(n => {
      const s = getComputedStyle(n), r = rect(n);
      const pseudo = ['::before','::after','::first-line','::first-letter'].map(p => {
        const ps = getComputedStyle(n, p);
        if (['::before','::after'].includes(p) && !['none','normal'].includes(ps.content)) complete = false;
        return paintProperties(ps);
      });
      const properties = paintProperties(s);
      return [n.tagName, n.childNodes.length, n.textContent, r, properties, pseudo];
    });
    if (complete) {
      const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(entries)));
      simplePaint = [...new Uint8Array(bytes)].map(b => b.toString(16).padStart(2, '0')).join('');
    }
  }
  return {
    simplePaint,
    group: rect(root), contentWidth: root.clientWidth, scale: window.devicePixelRatio,
    locale: document.documentElement.lang, direction: getComputedStyle(root).direction,
    peers: peers.map(el => {
      const s = getComputedStyle(el), r = rect(el);
      const l = label ? el.querySelector(label) : null;
      let labelData = null;
      if (l && visible(l)) {
        const ls = getComputedStyle(l), lr = rect(l), range = document.createRange();
        range.selectNodeContents(l);
        const lines = [...range.getClientRects()].map(rect => ({
          x:rect.x, y:rect.y, w:rect.width, h:rect.height
        }));
        const canvas = document.createElement('canvas'), ctx = canvas.getContext('2d');
        ctx.font = ls.font;
        let clip = null;
        for (let p = l; p; p = p.parentElement) {
          const ps = getComputedStyle(p), pr = p.getBoundingClientRect();
          if (['hidden','clip'].includes(ps.overflowX) || ['hidden','clip'].includes(ps.overflowY)) {
            if (lines.some(t => t.x < pr.left - 1 || t.x+t.w > pr.right + 1 ||
                t.y < pr.top - 1 || t.y+t.h > pr.bottom + 1)) {
              clip = {tag:p.tagName, className:p.className, rect:rect(p)};
              break;
            }
          }
        }
        labelData = {text:l.textContent, rect:lr, lines,
          naturalAdvance:ctx.measureText(l.textContent).width,
          available:lr.w - parseFloat(ls.paddingLeft) - parseFloat(ls.paddingRight),
          clip, whiteSpace:ls.whiteSpace, textOverflow:ls.textOverflow};
      }
      const state = ['aria-selected','aria-pressed','aria-checked'].map(k => [k, el.getAttribute(k)])
        .find(([,v]) => v !== null) || null;
      const mark = cue ? el.querySelector(cue) : null;
      const glyph = /[✓✔☑●◉]/u.test(el.textContent || '');
      const shape = [el, ...el.querySelectorAll('*')].map(n => {
        const st = getComputedStyle(n), nr = n.getBoundingClientRect();
        const pseudo = ['::before','::after'].map(p => getComputedStyle(n, p).content);
        return [n.tagName, +(nr.x-r.x).toFixed(1), +(nr.y-r.y).toFixed(1),
          +nr.width.toFixed(1), +nr.height.toFixed(1), st.borderTopWidth, st.borderTopStyle,
          st.borderRightWidth, st.borderBottomWidth, st.borderLeftWidth, st.borderRadius,
          st.outlineStyle, st.outlineWidth, st.transform, st.backgroundImage, st.visibility,
          n.getAttribute('d'), n.getAttribute('points'), pseudo];
      });
      return {rect:r, label:labelData, state, shape, colors:[s.backgroundColor, s.color],
        disabled:el.disabled || el.getAttribute('aria-disabled') === 'true',
        accessibleLabel:el.getAttribute('aria-label') || el.textContent,
        cue:mark ? {visible:visible(mark), rect:rect(mark)} : glyph ? {visible:true, glyph:true} : null,
        outline:{style:s.outlineStyle, width:s.outlineWidth},
        border:{style:s.borderTopStyle, width:s.borderTopWidth}, hitBounds:r};
    })
  };
}"""


def assess(before, after=None):
    """Assess observed geometry. A missing selector never counts as a pass."""
    results = []

    def add(check, status, actual):
        results.append({"check": check, "status": status, "actual": actual})

    if not before or not before.get("peers"):
        add("peers", "unmeasured", "Missing owner or visible options")
        return results
    peers = before["peers"]
    add("segment_count", "warn" if len(peers) > SEGMENT_LIMIT else "pass", len(peers))
    for i, peer in enumerate(peers):
        label = peer.get("label")
        if not label:
            add(f"label_fit_{i}", "unmeasured", "No visible label")
        else:
            lines = len({round(line["y"]) for line in label["lines"]})
            if label.get("clip"):
                status = "block"
            elif lines > 1:
                status = "warn"
            elif label["naturalAdvance"] > label["available"] + 1:
                status = "review"
            else:
                status = "pass"
            add(f"label_fit_{i}", status, label)
        add(f"hit_bounds_{i}", "measured", peer["hitBounds"])
        if not peer.get("state"):
            add(f"selected_state_{i}", "unmeasured", "No accessibility selection state")
    states = [p.get("state") for p in peers]
    if all(states):
        selected = sum(s[1] == "true" for s in states)
        add("exclusive_selected", "pass" if selected == 1 else "block", selected)
    if after is None:
        add("selection_transition", "unmeasured", "No second state")
    elif not after or not after.get("peers"):
        add("selection_transition", "unmeasured", "Missing second owner")
    else:
        def selected_indexes(snapshot):
            return [i for i, p in enumerate(snapshot["peers"]) if p.get("state") and p["state"][1] == "true"]
        old, new = selected_indexes(before), selected_indexes(after)
        if any(not p.get("state") for snapshot in (before, after) for p in snapshot["peers"]):
            add("selection_transition", "unmeasured", "Missing accessibility state")
        elif len(old) != 1 or len(new) != 1 or old == new:
            add("selection_transition", "block", {"before": old, "after": new})
        else:
            a, b = peers[old[0]], after["peers"][new[0]]
            def cue_visible(peer):
                return bool((peer.get("cue") or {}).get("visible"))
            moves = (cue_visible(a) and cue_visible(b) and not cue_visible(peers[new[0]])
                     and not cue_visible(after["peers"][old[0]]))
            if moves:
                add("non_colour_cue", "pass", {"before": a["cue"], "after": b["cue"]})
            else:
                pairs = [(peers[old[0]], after["peers"][old[0]]),
                         (peers[new[0]], after["peers"][new[0]])]
                only_colour = all(x.get("shape") is not None and x["shape"] == y.get("shape")
                                  and x.get("colors") != y.get("colors") for x, y in pairs)
                if only_colour and before.get("simplePaint") and before["simplePaint"] == after.get("simplePaint"):
                    add("non_colour_cue", "block", "Text-only group has unchanged non-colour paint and geometry")
                elif only_colour:
                    add("non_colour_cue", "review", "Both peers change colour with unchanged measured shape; inspect rendered cues")
                else:
                    add("non_colour_cue", "unmeasured", "No identified visible non-colour cue")
            add("selection_transition", "pass", {"before": old, "after": new})
    return results


def menu_size(platform, height, width, trigger_width, system=False):
    """Report documented app-drawn menu dimensions as warnings."""
    if system or None in (height, width, trigger_width):
        return {"status": "review" if system else "unmeasured", "actual": [height, width, trigger_width]}
    target = min(320, max(200, trigger_width))
    limits = {"web": (32, 36), "ios": (44, 44), "android": (48, 48)}
    if platform not in limits:
        return {"status": "unmeasured", "actual": platform}
    low, high = limits[platform]
    return {"status": "pass" if low <= height <= high and width == target else "warn",
            "actual": {"height": height, "width": width, "targetWidth": target}}


def main():
    """Measure a selected control in the existing browser workflow."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--group")
    parser.add_argument("--option")
    parser.add_argument("--label", default="")
    parser.add_argument("--cue", default="")
    parser.add_argument("--width", type=int, default=840)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--theme", choices=["light", "dark"], default="light")
    parser.add_argument("--switch-to", type=int)
    parser.add_argument("--login-url")
    parser.add_argument("--menu-trigger")
    parser.add_argument("--menu-panel")
    parser.add_argument("--menu-item")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        # Reuse the installed Chrome channel when Playwright Chromium is absent.
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": args.width, "height": args.height}, color_scheme=args.theme)
        if args.login_url:
            page.goto(args.login_url)
            page.locator('[name="login"]').fill(os.environ["FLOPPY_REVIEW_USER"])
            page.locator('[name="password"]').fill(os.environ["FLOPPY_REVIEW_PASSWORD"])
            page.locator('button[type="submit"]').click()
        page.goto(args.url)
        page.wait_for_load_state("networkidle")
        if args.menu_trigger:
            trigger = page.locator(args.menu_trigger)
            if not trigger.count():
                print(json.dumps({"platform": "web", "status": "unmeasured", "reason": "Missing menu trigger"}))  # noqa: T201
                browser.close()
                return
            trigger_rect = trigger.bounding_box()
            trigger.click()
            items = page.locator(args.menu_item or '[role="menuitem"]')
            with suppress(Exception):
                items.first.wait_for(state="visible", timeout=5000)
            boxes = [items.nth(i).bounding_box() for i in range(items.count()) if items.nth(i).is_visible()]
            panel = page.locator(args.menu_panel) if args.menu_panel else None
            panel_rect = panel.bounding_box() if panel and panel.count() else None
            measurements = [menu_size("web", box["height"], panel_rect["width"] if panel_rect else None,
                                      trigger_rect["width"] if trigger_rect else None) for box in boxes if box]
            print(json.dumps({"platform": "web", "url": page.url, "viewport": args.width,  # noqa: T201
                              "trigger": trigger_rect, "panel": panel_rect, "items": boxes,
                              "findings": measurements or [{"status": "unmeasured", "actual": "Missing menu items"}]}, indent=2))
            browser.close()
            return
        if not args.group or not args.option:
            parser.error("Supply --group and --option or --menu-trigger")
        selectors = {k: getattr(args, k) for k in ("group", "option", "label", "cue")}
        before = page.evaluate(MEASURE, selectors)
        after = None
        if args.switch_to is not None and before and args.switch_to < len(before["peers"]):
            target = page.locator(args.group).locator(args.option).nth(args.switch_to)
            target.click()
            target.evaluate("(el) => el.blur()")
            page.mouse.move(0, 0)
            page.evaluate("async () => { await document.fonts.ready; await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }")
            after = page.evaluate(MEASURE, selectors)
        print(json.dumps({"platform": "web", "url": page.url, "viewport": args.width,  # noqa: T201
                          "theme": args.theme, "selectors": selectors, "before": before,
                          "after": after, "findings": assess(before, after)}, indent=2))
        browser.close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# ruff: noqa: T201
r"""Measure a web surface and a native screenshot with the same vocabulary.

Web is the ground truth, so a styling fix should start by reading what the
browser computes and end by measuring the same control in a simulator
screenshot. This tool prints those numbers in points instead of asking anyone
to eyeball them.

Examples:
    python scripts/surface_metrics.py web --url http://localhost:8000/accounts/login \
        --theme dark --viewport 390x844 --selector input='input[name="login"]' \
        --selector button='button[type="submit"]' \
        --selector card='.max-w-md > div:last-child'

    python scripts/surface_metrics.py image --file /tmp/duo.png --scale 3 \
        --crop 0:1146 --color input=#39404b --color button=#4f46e5

``web`` prints the rectangle, font, padding, margin, radius, border, background
and colour for each selector. ``image`` prints the connected rectangles of each
exact colour in points, which is enough to compare control heights, widths,
radii and gaps between surfaces.
"""

import argparse
import json
import sys
from pathlib import Path

HEX_LENGTH = 6
PHONE_REFERENCE_WIDTH = 390
INLINE_LABEL_RATIO = 0.6
EDITOR_BREAKPOINT = 1024
EDITOR_LABEL_WIDTH = 104
EDITOR_ROW_HEIGHT = 42


def graphemes(text):
    """Count extended grapheme clusters, including combined and emoji characters."""
    import regex

    return len(regex.findall(r"\X", text))


def row_copy_findings(row):
    """Evaluate measured row slots. Unknown ownership or geometry stays unmeasured."""
    findings = []

    def add(status, check, actual):
        findings.append({"status": status, "check": check, "actual": actual})

    if row.get("owner") != "GroupedRow" or row.get("slot") != "detail":
        add("excluded", "ownership", row.get("owner"))
        return findings
    detail = row.get("detail")
    if row.get("hasDetail") is False:
        return findings
    if not detail or "text" not in detail:
        add("unmeasured", "detail", "Missing detail geometry or source text")
        return findings
    text = detail["text"]
    provenance = row.get("provenance")
    if provenance not in {"authored", "translated", "user", "mixed"}:
        add("review", "provenance", provenance)
    elif provenance == "authored":
        count = graphemes(text)
        limit = 25 if row.get("valuePresent") else 45
        add("warn" if count > limit else "pass", "graphemes", {"count": count, "advisoryLimit": limit})

    platform = row.get("platform")
    scale = row.get("textScale")
    lines = detail.get("lines")
    natural_lines = detail.get("naturalLines")
    clipped = detail.get("clipped")
    explicit_stack = "\n" in text and provenance == "authored" and scale == 1
    if lines is None or natural_lines is None or clipped is None:
        add("unmeasured", "detail_fit", "Missing line boxes or clipping measurement")
        if explicit_stack:
            add("block", "detail_single_line", "Authored detail contains a newline")
    else:
        wrapped = len(lines) > 1 or len(natural_lines) > 1 or "\n" in text
        add("block" if clipped else "pass", "detail_clipping", clipped)
        if wrapped and row.get("variant") == "fact":
            add("block", "fact_single_line", {"lines": len(lines), "naturalLines": len(natural_lines)})
        elif wrapped:
            reference = (row.get("viewportWidth") == PHONE_REFERENCE_WIDTH
                         if platform == "web" else row.get("referenceSize", False))
            if provenance in {"translated", "user", "mixed"} or (scale and scale > 1):
                status = "pass"
            else:
                status = "block" if explicit_stack or (provenance == "authored" and scale == 1 and reference) else "warn"
            add(status, "detail_single_line", {"lines": len(lines), "naturalLines": len(natural_lines)})
        else:
            add("pass", "detail_single_line", {"lines": len(lines), "naturalLines": len(natural_lines)})

    if row.get("variant") == "ordinary" and row.get("valuePresent"):
        advance = row.get("labelAdvance")
        available = row.get("labelValueWidth")
        placement = row.get("valuePlacement")
        if platform == "android" and placement == "below":
            add("pass", "value_placement", "Android supporting value")
        elif advance is None or not available or placement not in {"below", "inline"}:
            add("unmeasured", "value_placement", "Missing natural advance, available width or placement")
        else:
            ratio = advance / available
            status = "warn" if ratio > INLINE_LABEL_RATIO and placement == "inline" else "pass"
            add(status, "value_placement", {"ratio": ratio, "placement": placement})
    if row.get("variant") == "supporting" and row.get("valuePresent"):
        placement = row.get("valuePlacement")
        add("pass" if placement == "below" else "unmeasured" if not placement else "review",
            "supporting_value", placement)
    return findings


def row_layout_findings(row):
    """Check editor ownership and multiline accessory placement from measured slots."""
    findings = []

    def add(status, check, actual):
        findings.append({"status": status, "check": check, "actual": actual})

    layout = row.get("layout")
    if row.get("owner") != "GroupedRow" or not layout:
        return [{"status": "unmeasured", "check": "row_layout", "actual": "Missing row owner or layout"}]
    if row.get("variant") == "fact":
        slots = [row.get("label"), row.get("value")]
        if not all(slot and slot.get("lines") is not None for slot in slots):
            add("unmeasured", "fact_single_line", "Missing label or value line boxes")
        else:
            counts = [len(slot["lines"]) for slot in slots]
            add("pass" if counts == [1, 1] and row.get("valuePlacement") == "inline" else "block",
                "fact_single_line", counts)
    if row.get("variant") == "editor" and row.get("platform") == "web":
        width = row.get("viewportWidth")
        if width is None:
            add("unmeasured", "editor_breakpoint", "Missing window width")
        elif width >= EDITOR_BREAKPOINT:
            required = ("groupOwner", "labelColumnWidth", "valueAlignment", "hasLead", "rowHeight")
            if any(key not in layout for key in required):
                add("unmeasured", "editor_column", "Missing editor slot geometry or owner")
            else:
                valid = (
                    layout["groupOwner"] == "RowGroup"
                    and layout["labelColumnWidth"] == EDITOR_LABEL_WIDTH
                    and layout["valueAlignment"] in {"left", "start"}
                    and not layout["hasLead"]
                )
                if not valid:
                    add("review" if layout["groupOwner"] is None else "block", "editor_column", layout)
                elif row.get("textScale") == 1:
                    add("pass" if layout["rowHeight"] == EDITOR_ROW_HEIGHT else "block",
                        "editor_row_height", layout["rowHeight"])
                else:
                    add("pass", "editor_column", layout)
        elif layout.get("valuePlacement") != "inline":
            add("block" if "valuePlacement" in layout else "unmeasured", "editor_trailing", layout)
        else:
            add("pass", "editor_trailing", "Inline value below 1024")
    lines = (row.get("label") or {}).get("lines")
    if lines and len(lines) > 1:
        first = lines[0]
        for slot in ("leading", "trailing"):
            item = layout.get(slot)
            if item:
                center = item["y"] + item["h"] / 2
                aligned = first["y"] <= center <= first["y"] + first["h"]
                add("pass" if aligned else "block", f"{slot}_first_line", {"center": center, "line": first})
    return findings


ROW_GEOMETRY = """(specs) => specs.map(spec => {
  const slots = spec.selectors || {};
  const element = name => slots[name] ? document.querySelector(slots[name]) : null;
  const rect = r => ({x: r.x, y: r.y, w: r.width, h: r.height});
  const lines = el => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const boxes = [];
    while (walker.nextNode()) {
      const range = document.createRange();
      range.selectNodeContents(walker.currentNode);
      for (const r of range.getClientRects()) {
        if (r.width && r.height && !boxes.some(b => Math.abs(b.y - r.y) <= 1)) boxes.push(rect(r));
      }
    }
    return boxes.sort((a, b) => a.y - b.y);
  };
  const clip = el => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const boxes = [...range.getClientRects()];
    const ancestors = [];
    for (let p = el; p && p !== document.documentElement; p = p.parentElement) {
      const s = getComputedStyle(p), r = p.getBoundingClientRect();
      if (s.clipPath !== 'none' || (s.maskImage && s.maskImage !== 'none')) {
        return {clipped: null, ancestor: p.tagName + ' has mask or clip-path'};
      }
      if (['hidden', 'clip'].includes(s.overflowX) || ['hidden', 'clip'].includes(s.overflowY)
          || s.webkitLineClamp !== 'none' && s.webkitLineClamp !== undefined) {
        ancestors.push(p.tagName + '.' + String(p.className).slice(0, 100));
        if (boxes.some(b =>
          (['hidden', 'clip'].includes(s.overflowX) && (b.left < r.left - 1 || b.right > r.right + 1)) ||
          (['hidden', 'clip'].includes(s.overflowY) && (b.top < r.top - 1 || b.bottom > r.bottom + 1))
        )) return {clipped: true, ancestor: ancestors.at(-1)};
      }
    }
    return {clipped: false, ancestor: ancestors[0] || null};
  };
  const detail = element('detail'), label = element('label'), value = element('value');
  const result = {...spec, platform: 'web', viewportWidth: window.innerWidth};
  delete result.selectors;
  if (detail) {
    const original = detail.getBoundingClientRect();
    const clone = detail.cloneNode(true), style = getComputedStyle(detail);
    for (const property of style) clone.style.setProperty(property, style.getPropertyValue(property));
    Object.assign(clone.style, {position: 'fixed', left: '-10000px', top: '0',
      width: original.width + 'px', boxSizing: 'border-box', height: 'auto', maxHeight: 'none',
      minHeight: '0', maxWidth: 'none', overflow: 'visible', whiteSpace: 'pre-wrap',
      display: 'block', webkitLineClamp: 'unset', textOverflow: 'clip', visibility: 'hidden'});
    document.body.appendChild(clone);
    const clipping = clip(detail);
    result.detail = {text: detail.textContent, lines: lines(detail), naturalLines: lines(clone),
      clipped: clipping.clipped, clippingAncestor: clipping.ancestor, rect: rect(original)};
    clone.remove();
  }
  if (label) {
    const s = getComputedStyle(label), span = document.createElement('span');
    Object.assign(span.style, {position: 'fixed', left: '-10000px', top: '0', visibility: 'hidden',
      whiteSpace: 'pre', font: s.font, letterSpacing: s.letterSpacing, textTransform: s.textTransform});
    span.textContent = label.textContent.replace(/\\s+/g, ' ');
    document.body.appendChild(span);
    result.labelAdvance = span.getBoundingClientRect().width;
    span.remove();
    result.label = {text: label.textContent, lines: lines(label)};
  }
  const available = element('available');
  if (available) result.labelValueWidth = available.getBoundingClientRect().width;
  if (label && value) {
    const l = label.getBoundingClientRect(), v = value.getBoundingClientRect();
    result.valuePlacement = v.top >= l.bottom - 1 ? 'below' : 'inline';
    result.value = {text: value.textContent, lines: lines(value)};
  }
  const row = element('row'), column = element('labelColumn'), leading = element('leading');
  const trailing = element('trailing');
  if (row) {
    result.layout = {rowHeight: row.getBoundingClientRect().height};
    if (spec.groupOwner) result.layout.groupOwner = spec.groupOwner;
    if (column) result.layout.labelColumnWidth = column.getBoundingClientRect().width;
    if (value) result.layout.valueAlignment = getComputedStyle(value).textAlign;
    if (spec.hasLead === false || leading) result.layout.hasLead = Boolean(leading);
    if (leading) result.layout.leading = rect(leading.getBoundingClientRect());
    if (trailing) result.layout.trailing = rect(trailing.getBoundingClientRect());
    if (result.valuePlacement) result.layout.valuePlacement = result.valuePlacement;
  }
  return result;
})"""


def measured_rows(rows):
    """Evaluate measured web or native rows without treating missing slots as passes."""
    return [
        {"name": row.get("name"), "measurement": row, "copy": row_copy_findings(row),
         "layout": row_layout_findings(row)}
        for row in rows
    ]


def compare_rows(rows, base):
    """Keep existing debt and missing baseline evidence out of the blocking path."""
    prior = {}
    for row in base:
        for kind in ("copy", "layout"):
            for finding in row[kind]:
                key = (row["name"], finding["check"])
                if prior.get(key) != "block":
                    prior[key] = finding["status"]
    for row in rows:
        for kind in ("copy", "layout"):
            for finding in row[kind]:
                if finding["status"] != "block":
                    continue
                old = prior.get((row["name"], finding["check"]))
                if old == "block":
                    finding["status"] = "existing_debt"
                elif old not in {"pass", "warn"}:
                    finding["status"] = "review"
                    finding["baseline"] = "No comparable measured baseline"
    return rows


def rows_exit_code(rows):
    """Only confirmed new violations block after comparison with the base."""
    return int(any(f["status"] == "block" for row in rows for kind in ("copy", "layout") for f in row[kind]))


def report_rows(rows, base_file=None):
    """Print measurements and compare stable occurrence names with an optional base."""
    base = []
    if base_file:
        with Path(base_file).open(encoding="utf-8") as source:
            base = json.load(source)
    return compare_rows(measured_rows(rows), base)

DEFAULT_SELECTORS = {
    "card": ".max-w-md > div:last-child",
    "title": ".text-center p",
    "input": 'input[name="login"]',
    "button": 'button[type="submit"]',
    "label": "label",
}


def web_metrics(args):
    """Print computed geometry and type for selectors on a web page."""
    from playwright.sync_api import sync_playwright

    width, _, height = args.viewport.partition("x")
    selectors = dict(DEFAULT_SELECTORS)
    selectors.update(parse_pairs(args.selector))
    script = """
    (selectors) => {
      const pick = el => {
        if (!el) return null;
        const s = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return {
          rect: { x: +r.x.toFixed(2), y: +r.y.toFixed(2), w: +r.width.toFixed(2), h: +r.height.toFixed(2) },
          fontSize: s.fontSize, fontWeight: s.fontWeight, lineHeight: s.lineHeight,
          padding: [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft].join(' '),
          margin: [s.marginTop, s.marginRight, s.marginBottom, s.marginLeft].join(' '),
          radius: s.borderRadius, borderWidth: s.borderWidth, borderColor: s.borderColor,
          background: s.backgroundColor, color: s.color, gap: s.gap,
        };
      };
      return Object.fromEntries(Object.entries(selectors).map(([name, sel]) => [name, pick(document.querySelector(sel))]));
    }
    """
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": int(width), "height": int(height)},
            device_scale_factor=args.scale,
            extra_http_headers={"X-Real-IP": "127.0.0.1"},
            storage_state=args.storage_state,
        )
        page = context.new_page()
        page.goto(args.url)
        page.wait_for_load_state("networkidle")
        for selector in args.click or []:
            page.locator(selector).click()
        if args.wait_for:
            page.locator(args.wait_for).first.wait_for(state="visible")
        if args.theme:
            page.evaluate("theme => { document.documentElement.className = theme; }", args.theme)
            page.wait_for_timeout(200)
        result = page.evaluate(script, selectors)
        if args.row_spec:
            with Path(args.row_spec).open(encoding="utf-8") as source:
                specs = json.load(source)
            rows = page.evaluate(ROW_GEOMETRY, specs)
            result["rows"] = report_rows(rows, args.row_base)
        if args.screenshot:
            page.screenshot(path=args.screenshot)
        browser.close()
    print(json.dumps(result, indent=2))
    return rows_exit_code(result.get("rows", []))


def image_metrics(args):
    """Print connected rectangles of exact colours in a screenshot, in points."""
    from PIL import Image
    image = Image.open(args.file).convert("RGB")
    result = {"file": args.file, "size": list(image.size), "scale": args.scale, "colors": {}}
    if args.color:
        import numpy as np
        from scipy import ndimage

        pixels = np.array(image)
        if args.crop:
            start, _, end = args.crop.partition(":")
            pixels = pixels[:, int(start):int(end) or None]
    if args.row_metrics:
        with Path(args.row_metrics).open(encoding="utf-8") as source:
            rows = json.load(source)
        result["rows"] = report_rows(rows, args.row_base)
    for name, value in parse_pairs(args.color).items():
        rgb = hex_to_rgb(value)
        mask = np.abs(pixels.astype(int) - np.array(rgb)).sum(axis=2) <= args.tolerance
        labels, count = ndimage.label(mask)
        regions = []
        for index in range(1, count + 1):
            ys, xs = np.where(labels == index)
            if len(xs) < args.min_pixels:
                continue
            regions.append({
                "x": round(xs.min() / args.scale, 2),
                "y": round(ys.min() / args.scale, 2),
                "w": round((xs.max() - xs.min() + 1) / args.scale, 2),
                "h": round((ys.max() - ys.min() + 1) / args.scale, 2),
                "pixels": len(xs),
            })
        regions.sort(key=lambda region: (region["y"], region["x"]))
        result["colors"][name] = regions
    print(json.dumps(result, indent=2))
    return rows_exit_code(result.get("rows", []))


def parse_pairs(values):
    """Turn repeated ``name=value`` arguments into a dictionary."""
    pairs = {}
    for value in values or []:
        name, _, rest = value.partition("=")
        if not name or not rest:
            message = f"expected name=value, got {value!r}"
            raise SystemExit(message)
        pairs[name] = rest
    return pairs


def hex_to_rgb(value):
    """Return an RGB tuple for a six-digit hex colour."""
    text = value.lstrip("#")
    if len(text) != HEX_LENGTH:
        message = f"expected a 6-digit hex colour, got {value!r}"
        raise SystemExit(message)
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def main():
    """Parse arguments and run the requested mode."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="command", required=True)

    web = subparsers.add_parser("web", help="print computed styles for a web URL")
    web.add_argument("--url", required=True)
    web.add_argument("--viewport", default="390x844")
    web.add_argument("--scale", type=int, default=3)
    web.add_argument("--theme", help="override the html class, e.g. dark")
    web.add_argument("--selector", action="append", help="name=CSS selector; repeatable")
    web.add_argument("--screenshot")
    web.add_argument("--storage-state", help="private Playwright storage-state file")
    web.add_argument("--click", action="append", help="open a read-only UI state before measuring")
    web.add_argument("--wait-for", help="wait for a visible selector after opening the state")
    web.add_argument("--row-spec", help="JSON list of named row owners, provenance and slot selectors")
    web.add_argument("--row-base", help="JSON list of measured_rows results from the base")
    web.set_defaults(func=web_metrics)

    image = subparsers.add_parser("image", help="measure colour rectangles in a screenshot")
    image.add_argument("--file", required=True)
    image.add_argument("--scale", type=int, default=3)
    image.add_argument("--crop", help="pixel range x0:x1, for example 0:1146")
    image.add_argument("--tolerance", type=int, default=6)
    image.add_argument("--min-pixels", type=int, default=500)
    image.add_argument("--color", action="append", help="name=#rrggbb; repeatable")
    image.add_argument("--row-metrics", help="JSON row metrics from native text layout instrumentation")
    image.add_argument("--row-base", help="JSON list of measured_rows results from the base")
    image.set_defaults(func=image_metrics)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

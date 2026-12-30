"""Evaluate F-COLOR.2 from resolved surface observations."""
import argparse
import json
import re
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

IDENTITY = ("rule", "owner", "occurrence", "platform", "scenario", "state")
RGBA_CHANNELS = 4
SRGB_MAX = 255
SRGB_LINEAR_BREAK = 0.04045
LARGE_REGULAR_PX = 24
LARGE_BOLD_NUMERATOR = 56
BOLD_WEIGHT = 700

def valid_source(sample):
    """Require a measurement source compatible with the platform."""
    platform, source = sample.get("platform"), sample.get("source")
    return platform in ("web", "ios", "android") and (
        source == "composited-pixels" or (source == "web-computed" and platform == "web")
        or (source == "native-resolved" and platform in ("ios", "android"))
    )


def color(value):
    """Parse sRGB CSS colors or RGB(A) channels in the 0-255 range."""
    if isinstance(value, (list, tuple)):
        if len(value) not in (3, 4):
            msg = "Expected RGB or RGBA"
            raise ValueError(msg)
        rgba = tuple(float(v) for v in value)
        rgba = rgba if len(rgba) == RGBA_CHANNELS else (*rgba, 1.0)
    elif value == "transparent":
        rgba = (0, 0, 0, 0)
    elif isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{3,4}|#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", value):
        digits = value[1:]
        if len(digits) in (3, 4):
            digits = "".join(c * 2 for c in digits)
        channels = [int(digits[i:i + 2], 16) for i in range(0, len(digits), 2)]
        rgba = (*channels[:3], channels[3] / SRGB_MAX if len(channels) == RGBA_CHANNELS else 1)
    elif isinstance(value, str) and (match := re.fullmatch(r"rgba?\(([^)]+)\)", value)):
        parts = re.split(r"[, /]+", match[1].strip())
        if len(parts) not in (3, 4):
            msg = "Expected RGB or RGBA"
            raise ValueError(msg)
        channels = [float(p[:-1]) * 255 / 100 if p.endswith("%") else float(p) for p in parts[:3]]
        alpha = parts[3] if len(parts) == RGBA_CHANNELS else "1"
        rgba = (*channels, float(alpha[:-1]) / 100 if alpha.endswith("%") else float(alpha))
    else:
        msg = "Unsupported color space or missing color"
        raise ValueError(msg)
    if any(not 0 <= v <= SRGB_MAX for v in rgba[:3]) or not 0 <= rgba[3] <= 1:
        msg = "Invalid color channels"
        raise ValueError(msg)
    return rgba


def over(front, back):
    """Composite straight-alpha sRGB paint in source-over order."""
    alpha = front[3] + back[3] * (1 - front[3])
    if not alpha:
        return (0, 0, 0, 0)
    return (*((front[i] * front[3] + back[i] * back[3] * (1 - front[3])) / alpha
              for i in range(3)), alpha)


def luminance(rgb):
    """WCAG sRGB relative luminance."""
    def linear(channel):
        c = channel / SRGB_MAX
        return c / 12.92 if c <= SRGB_LINEAR_BREAK else ((c + 0.055) / 1.055) ** 2.4
    return sum(w * linear(c) for w, c in zip((0.2126, 0.7152, 0.0722), rgb, strict=False))


def supported_paint(paint):
    """Reject explicit unresolved paint metadata at any level."""
    space = paint.get("color_space", "srgb")
    return (isinstance(space, str) and space.lower() == "srgb"
            and paint.get("blend_mode", "normal") == "normal"
            and paint.get("composite_operation", "source-over") == "source-over"
            and not any(paint.get(k) for k in ("unmeasured", "background_image", "filter", "mask")))


def resolved(point):
    """Resolve full-coverage foreground and its adjacent backdrop."""
    for paint in [point, *point.get("layers", []), *point.get("adjacent_layers", [])]:
        if not supported_paint(paint):
            raise ValueError(paint.get("unmeasured") or "Unsupported paint metadata")
    if "foreground_luminance" in point and "backdrop_luminance" in point:
        fg, bg = (Decimal(str(point[k])) for k in ("foreground_luminance", "backdrop_luminance"))
        if not all(v.is_finite() and 0 <= v <= 1 for v in (fg, bg)):
            msg = "Invalid luminance"
            raise ValueError(msg)
        return fg, bg, "exact luminance fixture", "exact luminance fixture"
    fg = color(point["foreground"])
    opacity = float(point.get("foreground_opacity", 1))
    if not 0 <= opacity <= 1:
        msg = "Invalid foreground opacity"
        raise ValueError(msg)
    fg = (*fg[:3], fg[3] * opacity)
    bg = (0, 0, 0, 0)
    layers = point["layers"]
    adjacent = point.get("adjacent_layers", layers)
    if len(layers) != len(adjacent):
        msg = "Adjacent layers must match foreground layer groups"
        raise ValueError(msg)
    for layer, other in zip(layers, adjacent, strict=False):
        opacity = float(layer.get("opacity", 1))
        if not 0 <= opacity <= 1:
            msg = "Invalid group opacity"
            raise ValueError(msg)
        fg = over(fg, color(layer["background"]))
        bg = over(bg, color(other["background"]))
        fg = (*fg[:3], fg[3] * opacity)
        bg = (*bg[:3], bg[3] * opacity)
    if fg[3] < 1 or bg[3] < 1:
        if "canvas" not in point or color(point["canvas"])[3] != 1:
            msg = "Missing opaque base"
            raise ValueError(msg)
        fg, bg = over(fg, color(point["canvas"])), over(bg, color(point["canvas"]))
    return Decimal(str(luminance(fg))), Decimal(str(luminance(bg))), fg[:3], bg[:3]


def threshold(sample):
    """Return the applicable minimum or None for unknown text classification."""
    kind = sample.get("kind")
    if kind in ("icon", "border"):
        return Decimal(3)
    if kind != "text":
        return None
    if sample.get("platform") in ("ios", "android") and not sample.get("font_conversion"):
        return None
    try:
        size = Decimal(str(sample["font_size"]))
    except (KeyError, ValueError, ArithmeticError):
        return None
    if not size.is_finite() or size <= 0:
        return None
    if size >= LARGE_REGULAR_PX:
        return Decimal(3)
    if size * 3 < LARGE_BOLD_NUMERATOR:
        return Decimal("4.5")
    try:
        weight = Decimal(str(sample["font_weight"]))
    except (KeyError, ValueError, ArithmeticError):
        return None
    if not weight.is_finite():
        return None
    return Decimal(3) if weight >= BOLD_WEIGHT else Decimal("4.5")


def measure(sample):
    """Measure all covered locations. One verified failure suffices."""
    if sample.get("excluded"):
        return {"observation": "excluded", "reason": sample["excluded"], "points": []}
    if sample.get("kind") not in ("text", "icon", "border"):
        return {"observation": "unmeasured", "reason": "Unknown visual role", "points": []}
    minimum = threshold(sample)
    points = []
    for point in sample.get("points", []):
        if point.get("covered") is False:
            continue
        loc = point.get("location")
        if not loc or point.get("covered") is not True:
            points.append({"location": loc, "observation": "unmeasured", "reason": "Covered location not established"})
            continue
        if not supported_paint(sample):
            points.append({"location": loc, "observation": "unmeasured",
                           "reason": sample.get("unmeasured") or "Unsupported sample paint metadata"})
            continue
        try:
            fg, bg, foreground, backdrop = resolved(point)
            light, dark = max(fg, bg), min(fg, bg)
            numerator, denominator = light + Decimal(".05"), dark + Decimal(".05")
            ratio = numerator / denominator
            if minimum is None:
                status = "fail" if numerator < 3 * denominator else "pass" if numerator >= Decimal("4.5") * denominator else "review"
            else:
                status = "pass" if numerator >= minimum * denominator else "fail"
            points.append({"location": loc, "observation": status, "ratio": float(ratio),
                           "minimum": float(minimum) if minimum else None,
                           "foreground": foreground, "backdrop": backdrop})
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            points.append({"location": loc, "observation": "unmeasured", "reason": str(exc)})
    measured = [p for p in points if "ratio" in p]
    incomplete = not sample.get("complete") or not points or any(p["observation"] == "unmeasured" for p in points)
    if sample.get("kind") == "border":
        sides = {p.get("side") for p in sample.get("points", []) if p.get("covered") is True}
        incomplete |= not {"inner", "outer"} <= sides
    status = ("fail" if any(p["observation"] == "fail" for p in points)
              else "review" if any(p["observation"] == "review" for p in points)
              else "unmeasured" if incomplete else "pass")
    worst = min(measured, key=lambda p: p["ratio"]) if measured else None
    return {"observation": status, "minimum": float(minimum) if minimum else None,
            "worst": worst, "points": points, "complete": not incomplete}


def identity(sample):
    """Return a stable identity for a fully identified observation."""
    values = [sample.get(k) for k in IDENTITY]
    return json.dumps(values, separators=(",", ":")) if all(isinstance(v, str) and v for v in values) else None


def contrast_findings(samples, base=None):
    """Evaluate observations and compare only matching baseline occurrences."""
    if not isinstance(samples, list) or (base is not None and not isinstance(base, list)):
        msg = "Expected arrays of observations"
        raise ValueError(msg)
    prior = {}
    for sample in base or []:
        key = identity(sample)
        if key and valid_source(sample):
            prior.setdefault(key, []).append(measure(sample)["observation"])
    results = []
    counts = Counter(identity(sample) for sample in samples)
    for sample in samples:
        key = identity(sample)
        result = measure(sample)
        observation = result["observation"]
        if not key or counts[key] != 1 or sample.get("rule") != "F-COLOR.2" or not valid_source(sample):
            action = "review"
        elif observation == "fail":
            previous = prior.get(key, [])
            action = ("block" if previous == ["pass"] else
                      "existing_debt" if previous == ["fail"] else "review")
        else:
            action = {"pass": "none", "excluded": "none", "review": "review",
                      "unmeasured": "unmeasured"}[observation]
        results.append({"id": key, "rule": sample.get("rule"), "owner": sample.get("owner"),
                        "occurrence": sample.get("occurrence"), "platform": sample.get("platform"),
                        "scenario": sample.get("scenario"), "state": sample.get("state"),
                        "source": sample.get("source"), "kind": sample.get("kind"),
                        "action": action, **result})
    return results


# Call from the existing Playwright review flow after its state has settled.
# The sampler intentionally declines complex paint rather than inventing a base.
WEB_OBSERVATION = r"""({selector, kind, channel}) => {
  const el = document.querySelector(selector);
  const unavailable = reason => ({complete:false, points:[{location:selector, covered:true, unmeasured:reason}]});
  if (!el) return unavailable('Missing selector');
  const style = getComputedStyle(el), box = el.getBoundingClientRect();
  // Ask the browser to convert modern CSS colors to sRGB. Out-of-gamut
  // results are left unresolved because gamut mapping can change paint.
  const paint = value => {
    if (/^(rgb|rgba)\(/.test(value) || value === 'transparent') return value;
    const expression = 'color(from ' + value + ' srgb r g b / alpha)';
    if (!CSS.supports('color', expression)) return value;
    const probe = document.createElement('span');
    probe.style.cssText = 'display:none!important';
    probe.style.color = expression;
    document.documentElement.appendChild(probe);
    const converted = getComputedStyle(probe).color;
    probe.remove();
    const match = converted.match(/^color\(srgb\s+([^\s/]+)\s+([^\s/]+)\s+([^\s/]+)(?:\s*\/\s*([^\s)]+))?\s*\)$/);
    if (!match) return value;
    const channels = match.slice(1, 4).map(Number), alpha = match[4] == null ? 1 : Number(match[4]);
    if (![...channels,alpha].every(v => Number.isFinite(v) && v >= 0 && v <= 1)) return value;
    return [...channels.map(v => v*255), alpha];
  };
  if (!box.width || !box.height || style.visibility !== 'visible') return unavailable('Not rendered');
  if (kind === 'text' && el.children.length) return unavailable('Select the leaf text owner');
  let foreground, opacity = 1;
  if (kind === 'text') foreground = style.webkitTextFillColor || style.color;
  else if (kind === 'icon') {
    if (!el.matches('path,circle,rect,polygon,polyline,line,ellipse,text'))
      return unavailable('Select a resolved SVG shape');
    if (!['fill','stroke'].includes(channel) || style[channel] === 'none')
      return unavailable('Specify the painted SVG channel');
    foreground = style[channel];
    opacity = Number(style[channel + 'Opacity']);
  }
  const layers = [];
  for (let node = el; node; node = node.parentElement) {
    const s = getComputedStyle(node);
    if (s.visibility !== 'visible' || s.display === 'none' || Number(s.opacity) === 0)
      return unavailable('Hidden ancestor');
    if (s.backgroundImage !== 'none' || s.mixBlendMode !== 'normal' || s.filter !== 'none' ||
        s.textShadow !== 'none' || s.boxShadow !== 'none' ||
        (s.backdropFilter && s.backdropFilter !== 'none') || s.maskImage !== 'none')
      return unavailable('Image, blend, filter or mask requires composited samples');
    for (const pseudo of ['::before','::after']) {
      const content = getComputedStyle(node, pseudo).content;
      if (content !== 'none' && content !== 'normal')
        return unavailable('Generated paint requires composited samples');
    }
    layers.push({background:paint(s.backgroundColor), opacity:Number(s.opacity)});
  }
  const sides = ['top','right','bottom','left'];
  const points = [];
  if (kind === 'border') {
    for (const side of sides) {
      const cap = side[0].toUpperCase() + side.slice(1);
      if (parseFloat(style['border' + cap + 'Width']) === 0 || style['border' + cap + 'Style'] === 'none') continue;
      const fg = style['border' + cap + 'Color'];
      for (const edge of ['inner','outer']) {
        const adjacent = layers.map((l, i) => i === 0 && edge === 'outer' ? {...l,background:'transparent'} : l);
        points.push({location:selector + ':' + side + ':' + edge, side:edge, covered:true,
          foreground:paint(fg), layers, adjacent_layers:adjacent});
      }
    }
  } else {
    points.push({location:selector, covered:true, foreground:paint(foreground), foreground_opacity:opacity, layers});
  }
  const range = document.createRange();
  range.selectNodeContents(el);
  const rects = kind === 'text' ? [...range.getClientRects()] : [box];
  let visible = rects.length > 0;
  for (const r of rects) {
    if (r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight) visible = false;
    const hit = document.elementFromPoint((r.left+r.right)/2, (r.top+r.bottom)/2);
    if (!hit || !(hit === el || el.contains(hit) || hit.contains(el))) visible = false;
    const stack = document.elementsFromPoint((r.left+r.right)/2, (r.top+r.bottom)/2);
    if (stack.some(node => node !== el && !el.contains(node) && !node.contains(el)))
      return unavailable('Overlapping paint requires composited samples');
    for (let p = el.parentElement; p; p = p.parentElement) {
      const s = getComputedStyle(p), b = p.getBoundingClientRect();
      if (['hidden','clip','scroll','auto'].includes(s.overflowX) && (r.left < b.left || r.right > b.right)) visible = false;
      if (['hidden','clip','scroll','auto'].includes(s.overflowY) && (r.top < b.top || r.bottom > b.bottom)) visible = false;
    }
  }
  if (!visible) return unavailable('Clipped or occluded paint requires review');
  return {complete:points.length > 0, points, font_size:parseFloat(style.fontSize),
    font_weight:Number(style.fontWeight) || (style.fontWeight === 'bold' ? 700 : 400)};
}"""


def web_observation(page, selector, kind, identity_fields, channel=None):
    """Collect a solid-paint observation from an existing settled review page."""
    if kind not in ("text", "icon", "border"):
        msg = "Unknown visual role"
        raise ValueError(msg)
    observed = page.evaluate(WEB_OBSERVATION, {"selector": selector, "kind": kind, "channel": channel})
    return {**identity_fields, **observed, "kind": kind, "source": "web-computed"}


def main():
    """Run the contrast measurement CLI."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measured", required=True, help="JSON array of surface observations")
    parser.add_argument("--base", help="Matched baseline observation array")
    args = parser.parse_args()
    with Path(args.measured).open(encoding="utf8") as f:
        samples = json.load(f)
    base = None
    if args.base:
        with Path(args.base).open(encoding="utf8") as f:
            base = json.load(f)
    results = contrast_findings(samples, base)
    sys.stdout.write(json.dumps(results, indent=2) + "\n")
    return int(any(r["action"] == "block" for r in results))


if __name__ == "__main__":
    sys.exit(main())

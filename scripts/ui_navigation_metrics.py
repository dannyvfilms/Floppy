"""Measure selected destination visibility and navigation transitions in the review workflow."""

import argparse
import json
import sys
from contextlib import suppress
from pathlib import Path


def contains(outer, inner, scale=1):
    """Compare painted bounds after rounding to physical pixels."""
    if not outer or not inner:
        return None
    def edge(v):
        return round(v * scale)

    return (
        edge(outer["left"]) <= edge(inner["left"])
        and edge(outer["top"]) <= edge(inner["top"])
        and edge(outer["right"]) >= edge(inner["right"])
        and edge(outer["bottom"]) >= edge(inner["bottom"])
    )


def evaluate_snapshots(snapshots):
    """Evaluate independent visibility, cue and transition observations."""
    findings = []
    for s in snapshots:
        checks = {}
        scale = s.get("scale", 1)
        for field in ("target", "label"):
            rect = s.get(field)
            visible = s.get(field + "Visible")
            result = contains(visible, rect, scale)
            occluded = s.get(field + "Occluded")
            if result is True:
                result = None if occluded is None else not occluded
            if result is False and s.get("viewport") and rect:
                viewport = s["viewport"]
                if rect["right"] - rect["left"] > viewport["right"] - viewport["left"]:
                    result = None
            checks[field + "-visible"] = result
        checks["selected-announcement"] = s.get("selected")
        checks["independent-cue"] = s.get("cueVisible")
        overflow = s.get("overflow")
        if overflow:
            if not overflow["overflowing"]:
                checks["overflow-affordance"] = True
            elif (
                overflow.get("scrollable") is False
                or overflow.get("more") is True
                or overflow.get("fade") is False
            ):
                checks["overflow-affordance"] = False
            else:
                checks["overflow-affordance"] = (
                    True
                    if (
                        overflow.get("scrollable")
                        and overflow.get("fade")
                        and overflow.get("more") is False
                    )
                    else None
                )
        for key, expected in s.get("expected", {}).items():
            actual = s.get("actual", {}).get(key)
            checks["transition-" + key] = None if actual is None else actual == expected
        for check, result in checks.items():
            identity = {k: s.get(k) for k in ("owner", "occurrence", "platform", "scenario", "state",
                                               "source", "contentKey", "viewport", "scale")}
            findings.append(
                {
                    "scenario": s["scenario"],
                    "check": check,
                    "identity": identity,
                    "observation": "unmeasured"
                    if result is None
                    else "pass"
                    if result
                    else "fail",
                }
            )
    return findings


# The viewport and every clipping ancestor contribute to the visible rectangle.
SNAPSHOT = """({region, target, label, cue, cueKind, peerTarget, peerCue, scrollport, fade, more, occluders}) => {
 const get = s => s ? document.querySelector(s) : null;
 const box = r => ({left:r.left,top:r.top,right:r.right,bottom:r.bottom});
 const intersect = (a,b) => ({left:Math.max(a.left,b.left),top:Math.max(a.top,b.top),
   right:Math.min(a.right,b.right),bottom:Math.min(a.bottom,b.bottom)});
 const viewport = {left:0,top:0,right:innerWidth,bottom:innerHeight};
 const visible = (el, initial=null) => {
   if (!el) return null;
   let r = intersect(initial || box(el.getBoundingClientRect()),viewport);
   for(let p=el;p;p=p.parentElement){
     const c=getComputedStyle(p);
     if(c.display==='none'||c.visibility==='hidden'||Number(c.opacity)===0) return null;
     if((p!==el || initial) && /(hidden|clip|auto|scroll)/.test(c.overflowX+' '+c.overflowY)) {
       const b=p.getBoundingClientRect();
       r=intersect(r,{left:/hidden|clip|auto|scroll/.test(c.overflowX)?b.left+p.clientLeft:r.left,
         right:/hidden|clip|auto|scroll/.test(c.overflowX)?b.left+p.clientLeft+p.clientWidth:r.right,
         top:/hidden|clip|auto|scroll/.test(c.overflowY)?b.top+p.clientTop:r.top,
         bottom:/hidden|clip|auto|scroll/.test(c.overflowY)?b.top+p.clientTop+p.clientHeight:r.bottom});
     }
   }
   return r.right>r.left&&r.bottom>r.top?r:null;
 };
 const el=get(target), lab=get(label)||el, c=get(cue), reg=get(region);
 const labelRect = lab ? (()=>{const range=document.createRange();range.selectNodeContents(lab);
   return box(range.getBoundingClientRect());})() : null;
 const paintedCue = el => {
   if(!el || !visible(el)) return false;
   if(cueKind==='underline') {const s=getComputedStyle(el); return parseFloat(s.borderBottomWidth)>0
     && s.borderBottomStyle!=='none' && !/rgba\\([^)]*,\\s*0\\s*\\)$|transparent/.test(s.borderBottomColor);}
   return ['shape','check','word'].includes(cueKind);
 };
 const signature = el => cueKind==='underline' ? 'underline' : JSON.stringify([
   el.tagName,el.textContent.trim(),el.getAttribute('d'),el.getAttribute('viewBox'),
   [...el.querySelectorAll('path')].map(p=>p.getAttribute('d')),getComputedStyle(el).borderRadius]);
 let cueVisible=null;
 if(cue && peerCue && peerTarget && get(peerTarget)) {
   const peer=get(peerCue); cueVisible=paintedCue(c) && (!paintedCue(peer) || signature(c)!==signature(peer));
 }
 const selected=!el && target ? false : el && document.querySelectorAll(target).length===1 ? (el.hasAttribute('aria-selected') ? el.getAttribute('aria-selected')==='true'
   : el.hasAttribute('aria-current') ? el.getAttribute('aria-current')!=='false' : null) : null;
 const occluded = (node, rect) => {
   if(!node || !rect) return null;
   const overlays=(occluders||[]).flatMap(s=>[...document.querySelectorAll(s)]);
   for(const overlay of overlays){
     if(overlay.contains(node)||node.contains(overlay))continue;
     const o=visible(overlay); if(o && Math.min(o.right,rect.right)>Math.max(o.left,rect.left)
       && Math.min(o.bottom,rect.bottom)>Math.max(o.top,rect.top))return true;
   }
   for(const x of [0.05,0.5,0.95])for(const y of [0.05,0.5,0.95]){
     const hit=document.elementFromPoint(rect.left+(rect.right-rect.left)*x,rect.top+(rect.bottom-rect.top)*y);
     if(hit && !node.contains(hit) && !hit.contains(node))return true;
   }
   return Array.isArray(occluders)?false:null;
 };
 const port=get(scrollport);
 let fadeVisible=null;
 if(port && fade){
   const r=port.getBoundingClientRect(), tabs=[...port.querySelectorAll('[role=tab]')].map(t=>t.getBoundingClientRect());
   const fades=[...document.querySelectorAll(fade)].map(e=>visible(e)).filter(Boolean);
   const left=tabs.some(t=>t.left<r.left-1), right=tabs.some(t=>t.right>r.right+1);
   fadeVisible=(!left||fades.some(f=>f.left<=r.left+1&&f.right>r.left))
     &&(!right||fades.some(f=>f.right>=r.right-1&&f.left<r.right));
 }
 const overflow=port ? {overflowing:port.scrollWidth>port.clientWidth,
   scrollable:/auto|scroll/.test(getComputedStyle(port).overflowX),fade:fadeVisible,
   more:more?!!visible(get(more)):null} : null;
 return {scale:devicePixelRatio,viewport,target:el?box(el.getBoundingClientRect()):null,targetVisible:visible(el),
   targetOccluded:occluded(el,visible(el)),labelOccluded:occluded(lab,visible(lab,labelRect)),
   label:labelRect,labelVisible:visible(lab,labelRect),regionVisible:visible(reg),selected,cueVisible,overflow};
}"""


def capture(url, spec, state=None):
    """Capture settled navigation observations from the review browser."""
    from playwright.sync_api import sync_playwright

    snapshots = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            viewport=spec.get("viewport", {"width": 390, "height": 844}),
            **({"storage_state": state} if state else {}),
        )
        page = context.new_page()
        page.goto(url, wait_until="networkidle")
        for step in spec["steps"]:
            action = step.get("action")
            if action == "click":
                page.locator(step["selector"]).click()
            elif action == "back":
                page.go_back(wait_until="networkidle")
            elif action == "reload":
                page.reload(wait_until="networkidle")
            elif action == "resize":
                page.set_viewport_size(step["viewport"])
            elif action == "navigate":
                page.goto(step["url"], wait_until="networkidle")
            elif action == "key":
                page.keyboard.press(step["key"])
            elif action:
                raise ValueError(action)
            page.wait_for_load_state("networkidle")
            page.evaluate("document.fonts.ready")
            selectors = {
                k: step.get(k, spec.get(k))
                for k in (
                    "region",
                    "target",
                    "label",
                    "cue",
                    "cueKind",
                    "peerTarget",
                    "peerCue",
                    "scrollport",
                    "fade",
                    "more",
                    "occluders",
                )
            }
            if selectors["target"]:
                from playwright.sync_api import TimeoutError as PlaywrightTimeout

                with suppress(PlaywrightTimeout):
                    page.locator(selectors["target"]).wait_for(
                        state="visible", timeout=5000
                    )
            settled = page.evaluate(
                """async ({target,scrollport}) => {
              let previous='', stable=0;
              for(let i=0;i<120;i++) {await new Promise(requestAnimationFrame);
                const t=target&&document.querySelector(target), p=scrollport&&document.querySelector(scrollport);
                const r=t&&t.getBoundingClientRect(); const value=JSON.stringify([r&&[r.x,r.y,r.width,r.height],p&&p.scrollLeft,scrollX,scrollY]);
                stable=value===previous?stable+1:0; previous=value; if(stable>=3)return true;
              } return false;
            }""",
                selectors,
            )
            s = page.evaluate(SNAPSHOT, selectors)
            s.update(spec.get("identity", {}))
            s.update({k: step[k] for k in ("contentKey", "state") if k in step})
            if not settled:
                for key in ("targetVisible", "labelVisible", "selected", "cueVisible"):
                    s[key] = None
            s["scenario"] = step["scenario"]
            s["expected"] = step.get("expected", {})
            # Only a named route comparison is retained, never the URL or its query.
            if "path" in step or "destination" in step:
                from urllib.parse import urlsplit

                s["actual"] = {}
                if "path" in step:
                    url = urlsplit(page.url)
                    matches = url.path == step["path"] and (
                        "query" not in step or url.query == step["query"]
                    )
                    s["actual"]["route"] = (
                        step["routeKey"] if matches else "<different>"
                    )
                if "destination" in step:
                    s["actual"]["destination"] = (
                        step["destinationKey"]
                        if page.locator(step["destination"]).is_visible()
                        else "<different>"
                    )
            snapshots.append(s)
        browser.close()
    return snapshots


def baseline_key(finding):
    """Match only fully identified observations from the same environment."""
    identity = finding["identity"]
    if any(value is None for value in identity.values()):
        return None
    return json.dumps(identity, sort_keys=True), finding["check"]


def main():
    """Run the navigation observation CLI."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--storage-state")
    parser.add_argument("--metrics", type=Path)
    parser.add_argument("--base", type=Path)
    args = parser.parse_args()
    if args.metrics:
        snapshots = json.loads(args.metrics.read_text())
    elif args.url and args.spec:
        snapshots = capture(
            args.url, json.loads(args.spec.read_text()), args.storage_state
        )
    else:
        parser.error("Provide --metrics or --url and --spec")
    findings = evaluate_snapshots(snapshots)
    raw_base = json.loads(args.base.read_text()) if args.base else []
    if isinstance(raw_base, dict):
        raw_base = raw_base["snapshots"]
    base = evaluate_snapshots(raw_base)
    previous = {baseline_key(f): f["observation"] for f in base if baseline_key(f) is not None}
    for f in findings:
        old = previous.get(baseline_key(f))
        f["action"] = (
            ("block" if old == "pass" else "debt" if old == "fail" else "review")
            if f["observation"] == "fail"
            else f["observation"]
        )
        if f["check"] == "overflow-affordance" and f["observation"] == "fail":
            f["action"] = "warn"
    sys.stdout.write(json.dumps({"snapshots": snapshots, "findings": findings}, indent=2) + "\n")
    return int(any(f["action"] == "block" for f in findings))


if __name__ == "__main__":
    raise SystemExit(main())

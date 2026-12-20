import{a as y}from"./chunk-PZX52DAG.js";import"./chunk-BIAQY2ST.js";import"./chunk-DGJLNCDH.js";import"./chunk-SUP4IDJR.js";import"./chunk-TDUVS5H7.js";import{a as x}from"./chunk-U3FJHDYP.js";import"./chunk-NQI7C6G6.js";import"./chunk-QA66JX52.js";import"./chunk-UKQOCHIY.js";import"./chunk-CHBBXAVJ.js";import"./chunk-WB57YBC4.js";import"./chunk-OC7LLPQK.js";import"./chunk-XRYX2GJW.js";import"./chunk-LDGRLLZ4.js";import"./chunk-B3FQUYZE.js";import"./chunk-BT2LMN45.js";import"./chunk-LZ7ZMFV5.js";import"./chunk-CJ7CBNX6.js";import"./chunk-MBE7SCTN.js";import"./chunk-ZJLFHPXT.js";import{d as w,f as b}from"./chunk-LYRGKU64.js";import{c as h}from"./chunk-VJDDX3DO.js";import"./chunk-J36GPVJM.js";import{a as g,c as u}from"./chunk-TFHLQ7R6.js";import{b as i}from"./chunk-SQE76S5B.js";var X=i(g());var s=i(g());var n=i(u()),m=document.createElement("canvas");m.width=m.height=1;var d=m.getContext("2d");function E(o,t){if(!o)return t;if(/^(?:#|rgba?\()/i.test(o.trim()))return o.trim();if(!d)return t;d.clearRect(0,0,1,1),d.fillStyle=t,d.fillStyle=o,d.fillRect(0,0,1,1);let[e,c,a,f]=d.getImageData(0,0,1,1).data;return`rgba(${e}, ${c}, ${a}, ${f/255})`}function v(){let o=w(),t=(c,a)=>o.getPropertyValue(c).trim()||a,e=(c,a)=>E(t(c,a),a);return{card:e("--color-surface","#27272a"),text:e("--color-text","#fafafa"),textSecondary:e("--color-text-secondary","#d4d4d8"),textMuted:e("--color-text-muted","#a1a1aa"),border:e("--color-surface-border","#3f3f46"),link:e("--color-link","#818cf8"),star:e("--color-warning","#facc15"),chipBackground:"rgba(24, 24, 27, 0.92)",chipText:"#ffffff",placeholder:e("--color-surface-strong","#3f3f46"),progressTrack:"rgba(24, 24, 27, 0.6)",progressFill:e("--color-accent","#6366f1"),progressPaused:"rgba(99, 102, 241, 0.4)",rating:{lit:e("--color-warning","#facc15"),unlit:e("--color-surface-muted","#52525b"),muted:e("--color-text-muted","#a1a1aa"),focusStyle:{}},menu:{surface:e("--color-surface","#27272a"),surfaceStrong:e("--color-surface-strong","#3f3f46"),surfaceMuted:e("--color-surface-muted","#52525b"),background:e("--color-background","#18181b"),border:e("--color-surface-border","#3f3f46"),text:e("--color-text","#fafafa"),textMuted:e("--color-text-muted","#a1a1aa"),accent:e("--color-accent","#6366f1"),accentStrong:e("--color-accent-strong","#4f46e5"),accentContrast:"#ffffff",link:e("--color-link","#818cf8"),danger:e("--color-danger","#f87171"),overlay:"rgba(0, 0, 0, 0.5)",radius:12,radiusSmall:8}}}var O=`
  [data-detail-related-root] [data-detail-related-active="true"] {
    border-radius: 10px;
    outline: 2px solid #4338ca;
    outline-offset: 0;
  }
  [data-detail-related-root] .media-card-year {
    max-height: 0;
    margin-top: 0;
    overflow: hidden;
    opacity: 0;
    color: rgba(255, 255, 255, 0.82);
    font-weight: 400;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.9);
    transition: max-height 0.2s ease, margin-top 0.2s ease, opacity 0.2s ease;
  }
  [data-detail-related-root] .media-card:hover .media-card-year {
    max-height: 2lh;
    margin-top: 0.25rem;
    opacity: 1;
  }
  [data-detail-related-root] .media-card .media-card-visual {
    aspect-ratio: 2 / 3;
  }
  [data-detail-related-root] .media-card .media-card-poster {
    height: auto !important;
    aspect-ratio: auto !important;
  }
  [data-detail-related-root] .media-card .media-card-body {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 10;
  }
  [data-detail-related-root] .media-card-title {
    display: block;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    -webkit-line-clamp: unset;
    line-clamp: unset;
  }
  #detail-secondary-content [data-detail-section="recommendations"] ul {
    margin-top: 0;
    margin-bottom: 0;
  }
  #detail-secondary-content [data-detail-section="recommendations"] h3 {
    line-height: 28px;
  }
`;function C(o,t){if(t){if(t.kind==="link"){t.href&&window.location.assign(t.href);return}if(t.kind==="post"){window.htmx?.ajax("POST",t.url,{target:t.target,swap:t.swap,values:t.vals,headers:{"X-CSRFToken":o?.csrfToken||o?.actions?.csrfToken||""}});return}x(t)}}function P(o,t){let e=o?.rating?.rateUrl;e&&window.htmx?.ajax("POST",e,{swap:"none",headers:{"X-CSRFToken":o.csrfToken||""},values:{score:t??o.rating.value,toggle:!0}})}var S=o=>`floppy:related-title-modes:v1:${o||"device"}`;function D(o){try{let t=JSON.parse(window.localStorage.getItem(S(o))||"null");return t&&typeof t=="object"?t:{}}catch{return{}}}function A({props:o}){let[t,e]=(0,s.useState)(v),c=o.model?.mediaType||"",a=o.model?.preferenceScope||"device",[f,T]=(0,s.useState)(()=>D(a)),M=r=>{let l={...f,[c]:r};T(l);try{window.localStorage.setItem(S(a),JSON.stringify(l))}catch{}};return(0,s.useEffect)(()=>{let r=()=>e(v());r();let l=new MutationObserver(r);l.observe(document.documentElement,{attributes:!0,attributeFilter:["class","style"]});let p=window.matchMedia("(prefers-color-scheme: dark)");return p.addEventListener("change",r),()=>{l.disconnect(),p.removeEventListener("change",r)}},[]),(0,n.jsxs)(n.Fragment,{children:[(0,n.jsx)("style",{children:O}),(0,n.jsx)(y,{model:o.model,labels:o.labels,palette:t,menuPalette:t.menu,web:!0,onOpen:r=>{r?.href&&window.location.assign(r.href)},onOpenLink:r=>{r&&window.location.assign(r)},onOpenExternal:r=>{r&&window.open(r,"_blank","noopener,noreferrer")},onAction:C,onRate:P,mode:f[c]||"all",onModeChange:M,renderActionIcon:r=>(0,n.jsx)(h,{spec:r.icon})})]})}function k({host:o,props:t}){return(0,n.jsx)(A,{host:o,props:t})}var R=i(u());function B(o,t){return b(o,(0,R.jsx)(k,{host:o,props:t}))}export{B as mountDetailRelated};

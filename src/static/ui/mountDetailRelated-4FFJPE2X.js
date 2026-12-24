import{a as k}from"./chunk-HY7SYATC.js";import"./chunk-CF5VE5GM.js";import{b as v}from"./chunk-TYATLF7J.js";import"./chunk-ZZPBMOX2.js";import"./chunk-WE76YSHI.js";import{a as S}from"./chunk-CBJ2NMVY.js";import"./chunk-EUXV7RBO.js";import"./chunk-WGBYMTRU.js";import"./chunk-5K3GTBUH.js";import"./chunk-SB4V2MGH.js";import{a as y}from"./chunk-YZZFW6OH.js";import"./chunk-YEZE4XGW.js";import"./chunk-NQI7C6G6.js";import"./chunk-IJWYUED3.js";import"./chunk-IMP4WV3J.js";import"./chunk-UKQOCHIY.js";import"./chunk-T45KJ774.js";import"./chunk-OC7LLPQK.js";import"./chunk-ORKTQEQD.js";import"./chunk-QM3QWLEG.js";import"./chunk-R3PW77AY.js";import"./chunk-WSW2JSFA.js";import"./chunk-Q7X3WYTY.js";import"./chunk-MRFKDJ3F.js";import"./chunk-GQ7MXJQ7.js";import"./chunk-HZQ7WKDF.js";import"./chunk-WOULN45L.js";import"./chunk-ZLZSW4QF.js";import"./chunk-YDT3VGGO.js";import"./chunk-YWXXQM7O.js";import"./chunk-LZ7ZMFV5.js";import"./chunk-QTVH6M2J.js";import"./chunk-6TLXWNJ5.js";import"./chunk-UWBXGPFV.js";import{d as b,f as w}from"./chunk-LYRGKU64.js";import{c as x}from"./chunk-VJDDX3DO.js";import"./chunk-J36GPVJM.js";import{a as h,c as u}from"./chunk-TFHLQ7R6.js";import{b as d}from"./chunk-SQE76S5B.js";var B=d(h());var s=d(h());var n=d(u()),m=document.createElement("canvas");m.width=m.height=1;var i=m.getContext("2d");function P(o,t){if(!o)return t;if(/^(?:#|rgba?\()/i.test(o.trim()))return o.trim();if(!i)return t;i.clearRect(0,0,1,1),i.fillStyle=t,i.fillStyle=o,i.fillRect(0,0,1,1);let[e,c,a,f]=i.getImageData(0,0,1,1).data;return`rgba(${e}, ${c}, ${a}, ${f/255})`}function R(){let o=b(),t=(c,a)=>o.getPropertyValue(c).trim()||a,e=(c,a)=>P(t(c,a),a);return{card:e("--color-surface","#27272a"),text:e("--color-text","#fafafa"),textSecondary:e("--color-text-secondary","#d4d4d8"),textMuted:e("--color-text-muted","#a1a1aa"),border:e("--color-surface-border","#3f3f46"),link:e("--color-link","#818cf8"),star:e("--color-warning","#facc15"),chipBackground:"rgba(24, 24, 27, 0.92)",chipText:"#ffffff",placeholder:e("--color-surface-strong","#3f3f46"),progressTrack:"rgba(24, 24, 27, 0.6)",progressFill:e("--color-accent","#6366f1"),progressPaused:"rgba(99, 102, 241, 0.4)",rating:{lit:e("--color-warning","#facc15"),unlit:e("--color-surface-muted","#52525b"),muted:e("--color-text-muted","#a1a1aa"),focusStyle:{}},rail:{text:e("--color-text","#fafafa"),textSecondary:e("--color-text-secondary","#d4d4d8"),textMuted:e("--color-text-muted","#a1a1aa"),surface:e("--color-surface","#27272a"),surfaceHover:e("--color-surface-strong","#3f3f46"),border:e("--color-surface-border","#3f3f46"),accent:e("--color-accent","#6366f1"),arrow:e("--color-text-secondary","#d4d4d8"),arrowDisabled:e("--color-surface-muted","#52525b"),focus:e("--color-accent","#6366f1")},menu:{surface:e("--color-surface","#27272a"),surfaceStrong:e("--color-surface-strong","#3f3f46"),surfaceMuted:e("--color-surface-muted","#52525b"),background:e("--color-background","#18181b"),border:e("--color-surface-border","#3f3f46"),text:e("--color-text","#fafafa"),textMuted:e("--color-text-muted","#a1a1aa"),accent:e("--color-accent","#6366f1"),accentStrong:e("--color-accent-strong","#4f46e5"),accentContrast:"#ffffff",link:e("--color-link","#818cf8"),danger:e("--color-danger","#f87171"),overlay:"rgba(0, 0, 0, 0.5)",radius:12,radiusSmall:8}}}var D=`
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
`;function A(o,t){if(t){if(t.kind==="link"){t.href&&window.location.assign(t.href);return}if(t.kind==="post"){window.htmx?.ajax("POST",t.url,{target:t.target,swap:t.swap,values:t.vals,headers:{"X-CSRFToken":o?.csrfToken||o?.actions?.csrfToken||""}});return}y(t)}}function I(o,t){let e=o?.rating?.rateUrl;e&&window.htmx?.ajax("POST",e,{swap:"none",headers:{"X-CSRFToken":o.csrfToken||""},values:{score:t??o.rating.value,toggle:!0}})}var T=o=>`floppy:related-title-modes:v1:${o||"device"}`;function $(o){try{let t=JSON.parse(window.localStorage.getItem(T(o))||"null"),e=t&&typeof t=="object"?t.modes??t:{};return e&&typeof e=="object"?e:{}}catch{return{}}}function F({props:o}){let[t,e]=(0,s.useState)(R),c=v(),a=o.model?.mediaType||"",f=o.model?.preferenceScope||"device",[p,E]=(0,s.useState)(()=>$(f)),O=r=>{let l={...p,[a]:r};E(l);try{window.localStorage.setItem(T(f),JSON.stringify({modes:l}))}catch{}};return(0,s.useEffect)(()=>{let r=()=>e(R());r();let l=new MutationObserver(r);l.observe(document.documentElement,{attributes:!0,attributeFilter:["class","style"]});let g=window.matchMedia("(prefers-color-scheme: dark)");return g.addEventListener("change",r),()=>{l.disconnect(),g.removeEventListener("change",r)}},[]),(0,n.jsxs)(n.Fragment,{children:[(0,n.jsx)("style",{children:D}),(0,n.jsx)(k,{model:o.model,labels:o.labels,palette:t,menuPalette:t.menu,RailComponent:S,cardWidth:c,railPalette:t.rail,web:!0,onOpen:r=>{r?.href&&window.location.assign(r.href)},onOpenLink:r=>{r&&window.location.assign(r)},onOpenExternal:r=>{r&&window.open(r,"_blank","noopener,noreferrer")},onAction:A,onRate:I,mode:p[a]||"all",onModeChange:O,renderActionIcon:r=>(0,n.jsx)(x,{spec:r.icon})})]})}function M({host:o,props:t}){return(0,n.jsx)(F,{host:o,props:t})}var C=d(u());function V(o,t){return w(o,(0,C.jsx)(M,{host:o,props:t}))}export{V as mountDetailRelated};

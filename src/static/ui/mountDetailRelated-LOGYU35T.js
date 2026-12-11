import{a as b}from"./chunk-5USNCQ53.js";import"./chunk-GYZ2AYBV.js";import"./chunk-NFSSB4FO.js";import"./chunk-CKWK3HAH.js";import{a as y}from"./chunk-NY5DNICT.js";import"./chunk-NQI7C6G6.js";import"./chunk-CP2OEQPT.js";import"./chunk-WB57YBC4.js";import"./chunk-OC7LLPQK.js";import"./chunk-54ZQEQVF.js";import"./chunk-GWXHAKCI.js";import"./chunk-6BJZ5CCP.js";import"./chunk-2RQ3OEU5.js";import"./chunk-L7RK4OTC.js";import"./chunk-GEKVSYAP.js";import"./chunk-MBE7SCTN.js";import"./chunk-FAVZ6S2G.js";import"./chunk-CANKEZ7X.js";import"./chunk-PLCLY5UO.js";import"./chunk-FXGUU2S4.js";import"./chunk-MWCVPKA3.js";import"./chunk-XYJ6TEE2.js";import{c as h}from"./chunk-NUXTE2AT.js";import{d as w,f as x}from"./chunk-DCWKSNBL.js";import"./chunk-J36GPVJM.js";import{a as g,c as f}from"./chunk-TFHLQ7R6.js";import{b as d}from"./chunk-SQE76S5B.js";var X=d(g());var s=d(g());var n=d(f()),p=document.createElement("canvas");p.width=p.height=1;var c=p.getContext("2d");function E(t,e){if(!t)return e;if(/^(?:#|rgba?\()/i.test(t.trim()))return t.trim();if(!c)return e;c.clearRect(0,0,1,1),c.fillStyle=e,c.fillStyle=t,c.fillRect(0,0,1,1);let[o,i,a,m]=c.getImageData(0,0,1,1).data;return`rgba(${o}, ${i}, ${a}, ${m/255})`}function v(){let t=w(),e=(i,a)=>t.getPropertyValue(i).trim()||a,o=(i,a)=>E(e(i,a),a);return{card:o("--color-surface","#27272a"),text:o("--color-text","#fafafa"),textSecondary:o("--color-text-secondary","#d4d4d8"),textMuted:o("--color-text-muted","#a1a1aa"),border:o("--color-surface-border","#3f3f46"),link:o("--color-link","#818cf8"),star:o("--color-warning","#facc15"),chipBackground:"rgba(24, 24, 27, 0.92)",chipText:"#ffffff",placeholder:o("--color-surface-strong","#3f3f46"),progressTrack:"rgba(24, 24, 27, 0.6)",progressFill:o("--color-accent","#6366f1"),progressPaused:"rgba(99, 102, 241, 0.4)",rating:{lit:o("--color-warning","#facc15"),unlit:o("--color-surface-muted","#52525b"),muted:o("--color-text-muted","#a1a1aa"),focusStyle:{}}}}var O=`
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
`;function C(t,e){if(e){if(e.kind==="link"){e.href&&window.location.assign(e.href);return}if(e.kind==="post"){window.htmx?.ajax("POST",e.url,{target:e.target,swap:e.swap,values:e.vals,headers:{"X-CSRFToken":t?.csrfToken||t?.actions?.csrfToken||""}});return}y(e)}}function D(t,e){let o=t?.rating?.rateUrl;o&&window.htmx?.ajax("POST",o,{swap:"none",headers:{"X-CSRFToken":t.csrfToken||""},values:{score:e??t.rating.value,toggle:!0}})}var S=t=>`floppy:related-title-modes:v1:${t||"device"}`;function P(t){try{let e=JSON.parse(window.localStorage.getItem(S(t))||"null");return e&&typeof e=="object"?e:{}}catch{return{}}}function A({props:t}){let[e,o]=(0,s.useState)(v),i=t.model?.mediaType||"",a=t.model?.preferenceScope||"device",[m,T]=(0,s.useState)(()=>P(a)),M=r=>{let l={...m,[i]:r};T(l);try{window.localStorage.setItem(S(a),JSON.stringify(l))}catch{}};return(0,s.useEffect)(()=>{let r=()=>o(v());r();let l=new MutationObserver(r);l.observe(document.documentElement,{attributes:!0,attributeFilter:["class","style"]});let u=window.matchMedia("(prefers-color-scheme: dark)");return u.addEventListener("change",r),()=>{l.disconnect(),u.removeEventListener("change",r)}},[]),(0,n.jsxs)(n.Fragment,{children:[(0,n.jsx)("style",{children:O}),(0,n.jsx)(b,{model:t.model,labels:t.labels,palette:e,web:!0,onOpen:r=>{r?.href&&window.location.assign(r.href)},onOpenLink:r=>{r&&window.location.assign(r)},onOpenExternal:r=>{r&&window.open(r,"_blank","noopener,noreferrer")},onAction:C,onRate:D,mode:m[i]||"all",onModeChange:M,renderActionIcon:r=>(0,n.jsx)(h,{spec:r.icon})})]})}function R({host:t,props:e}){return(0,n.jsx)(A,{host:t,props:e})}var k=d(f());function B(t,e){return x(t,(0,k.jsx)(R,{host:t,props:e}))}export{B as mountDetailRelated};

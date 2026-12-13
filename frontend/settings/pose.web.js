import { resolvePose } from '../ui/devicePose.js';

// The PWA's device pose (docs/architecture/device-poses.md). The web has no hinge API, so the pose comes from the
// window's size: a small screen is `closed`, a window with room for two screens is `open`. It is written on <html>
// as data-pose, data-pose-fold and data-pose-orientation and kept current on resize and rotation, so CSS and
// scripts can address a pose. The same thresholds are the Tailwind variants pose-closed, pose-open, pose-vertical
// and pose-horizontal in input.css, which a first paint can use before this script runs.
//
// After a rotation in the installed PWA, WebKit can commit an inset layout
// viewport (innerHeight 869pt on the 951pt-tall Duo display, env() insets 0):
// the available space shrinks by the safe-area sum while the device's fold
// does not change (#2354, Duo-recorded; the inset sizes match Safari 27.1's
// documented small-viewport dimensions within 2pt). The fold therefore
// cannot be re-derived from the short side alone in that state: a rotation
// does not fold the hinge, so the last settled fold is retained across an
// orientation flip when the short side moved by no more than the insets in
// play. Viewport Segments / Device Posture, where the browser offers them
// (Safari 27.1 behind feature flags), override that inference directly;
// nothing here depends on those flags being on.
function orientationType() {
  return window.screen?.orientation?.type || '';
}

function systemOrientation() {
  const type = orientationType();
  if (type.startsWith('portrait')) return 'vertical';
  if (type.startsWith('landscape')) return 'horizontal';
  return null;
}

function insetSum() {
  const style = globalThis.getComputedStyle?.(document.documentElement);
  if (!style) return 0;
  return ['top', 'right', 'bottom', 'left'].reduce(
    (sum, side) => sum + (parseFloat(style.getPropertyValue(`--safe-${side}`)) || 0),
    0,
  );
}

// The last settled pose, for fold retention across a rotation (see above).
let settled = null;

function currentPose() {
  const width = window.innerWidth;
  const height = window.innerHeight;
  const base = resolvePose({ width, height });
  // Orientation: trust the system's only on iOS, where the dimensions can
  // lag/transpose after a rotation; desktop Chromium reports
  // landscape-primary in a portrait window, so there the dimensions win.
  const system = systemOrientation();
  const iosPwa = window.matchMedia?.('(display-mode: standalone)').matches
    || window.navigator?.standalone
    || /iPhone|iPad/.test(window.navigator?.userAgent || '');
  const orientation = iosPwa && system ? system : base.orientation;

  let fold = base.fold;
  const posture = window.navigator?.devicePosture?.type || '';
  const segments = window.viewport?.segments?.length || 0;
  if (posture === 'folded') {
    fold = 'partial';
  } else if (segments >= 2) {
    fold = 'open';
  } else if (fold === 'closed' && settled?.fold === 'open') {
    // A rotation does not fold the hinge. Retain the settled open fold
    // across an orientation flip when the short side moved by no more
    // than the safe-area insets (the inset-viewport deficit); a real
    // fold moves it far more, and folding without rotating never flips
    // the orientation type, so neither is mistaken for a rotation.
    const type = orientationType();
    if (type && settled.type && type !== settled.type) {
      const tolerance = Math.max(settled.insetSum, insetSum());
      if (Math.abs(Math.min(width, height) - settled.minSide) <= tolerance) fold = 'open';
    }
  }
  return { ...base, fold, orientation, key: `${fold}-${orientation}` };
}

// The readout is CSS: html[data-pose-debug]::after draws data-pose and data-pose-size (controls.css), so this
// adapter only sets attributes. `?pose=debug` turns it on and `?pose=off` turns it off; the choice is kept.
function syncDebug() {
  const params = new URLSearchParams(window.location.search);
  if (params.get('pose') === 'off') window.localStorage?.removeItem('floppy:pose-debug');
  if (params.get('pose') === 'debug') window.localStorage?.setItem('floppy:pose-debug', '1');
  const root = document.documentElement;
  if (window.localStorage?.getItem('floppy:pose-debug') === '1') root.dataset.poseDebug = '';
  else delete root.dataset.poseDebug;
}

// After a rotation an installed iOS PWA can keep a window shorter than the
// large viewport (inner 951x587 while 100lvh is 669) and draw it that much
// lower; the strip above it is painted with the page's canvas colour. The
// difference is the only signal: getBoundingClientRect still says top 0.
function viewportInset() {
  if (!document.body || typeof document.createElement !== 'function') return 0;
  const standalone = window.navigator?.standalone || window.matchMedia?.('(display-mode: standalone)')?.matches;
  if (!standalone) return 0;
  const probe = document.createElement('div');
  probe.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:100lvh;visibility:hidden;pointer-events:none';
  document.body.appendChild(probe);
  const lvh = probe.offsetHeight;
  probe.remove();
  const gap = lvh - window.innerHeight;
  return gap >= 4 ? gap : 0;
}

function apply() {
  const pose = currentPose();
  const root = document.documentElement;
  const inset = viewportInset();
  if (inset) root.dataset.viewportInset = String(inset);
  else delete root.dataset.viewportInset;
  if (root.dataset.pose !== pose.key) {
    root.dataset.pose = pose.key;
    root.dataset.poseFold = pose.fold;
    root.dataset.poseOrientation = pose.orientation;
    window.dispatchEvent(new CustomEvent('devicepose', { detail: pose }));
  }
  const size = `${pose.width}x${pose.height}`;
  if (root.dataset.poseSize !== size) root.dataset.poseSize = size;
  window.__devicePose = pose;
  syncDebug();
}

function rememberSettled() {
  const pose = currentPose();
  settled = {
    fold: pose.fold,
    type: orientationType(),
    minSide: Math.min(window.innerWidth, window.innerHeight),
    insetSum: insetSum(),
  };
}

// Rotation settles in stages on iOS: orientationchange can fire while the
// window still reports the old size, and the size then keeps changing
// through the rotation animation, in either event order, with no promise of
// a final event at the settled size. Re-applying on each frame until the
// size and orientation type have been stable for several frames makes the
// settled pose the last one written; stopping at a fixed frame count would
// latch an intermediate pose.
let settleFrame = null;
let settleSize = '';
let settleStableFrames = 0;
let settleFrames = 0;

const SETTLE_STABLE_FRAMES = 5;
const SETTLE_MAX_FRAMES = 240;

function settleStep() {
  settleFrame = null;
  apply();
  const size = `${window.innerWidth}x${window.innerHeight}/${orientationType()}`;
  if (size === settleSize) settleStableFrames += 1;
  else {
    settleSize = size;
    settleStableFrames = 0;
  }
  settleFrames += 1;
  if (settleStableFrames >= SETTLE_STABLE_FRAMES || settleFrames >= SETTLE_MAX_FRAMES) {
    settleSize = '';
    settleStableFrames = 0;
    settleFrames = 0;
    rememberSettled();
    return;
  }
  settleFrame = requestAnimationFrame(settleStep);
}

function invalidate() {
  if (settleFrame === null) settleFrame = requestAnimationFrame(settleStep);
}

export function watchDevicePose() {
  apply();
  rememberSettled();
  const onViewportChange = () => {
    apply();
    invalidate();
  };
  window.addEventListener('resize', onViewportChange);
  window.addEventListener('orientationchange', onViewportChange);
  window.visualViewport?.addEventListener('resize', onViewportChange);
  window.screen?.orientation?.addEventListener?.('change', onViewportChange);
}

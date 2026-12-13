import assert from 'node:assert/strict';
import test from 'node:test';

// A minimal browser whose size the test moves through a rotation the way
// iOS reports it (#2354): orientationchange with the old size, sizes that
// keep changing through the animation, a final settled size that arrives
// with no event at all, and the inset layout viewport WebKit commits after
// rotating in the installed PWA (env() insets collapse to 0 and the short
// side shrinks by their sum). requestAnimationFrame is a manual queue.
const listeners = new Map();
const frameQueue = [];
let envValues = {};

globalThis.window = {
  innerWidth: 951,
  innerHeight: 669,
  location: { search: '' },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  addEventListener: (type, listener) => listeners.set(type, listener),
  dispatchEvent: () => true,
  visualViewport: null,
  matchMedia: query => ({ matches: query.includes('standalone') }),
  navigator: { userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 27_1 like Mac OS X)', standalone: true },
  screen: {
    orientation: {
      type: 'landscape-primary',
      addEventListener: (type, listener) => listeners.set(`screen-${type}`, listener),
    },
  },
};
globalThis.document = { documentElement: { dataset: {} } };
globalThis.getComputedStyle = () => ({
  getPropertyValue: name => envValues[name] || '0px',
});
globalThis.CustomEvent = class {
  constructor(type, init) {
    this.type = type;
    this.detail = init?.detail;
  }
};
globalThis.requestAnimationFrame = callback => {
  frameQueue.push(callback);
  return frameQueue.length;
};
globalThis.cancelAnimationFrame = () => {};

function setEnv(safe) {
  envValues = {
    '--safe-top': `${safe.top || 0}px`,
    '--safe-right': `${safe.right || 0}px`,
    '--safe-bottom': `${safe.bottom || 0}px`,
    '--safe-left': `${safe.left || 0}px`,
  };
}

const { watchDevicePose } = await import('../frontend/settings/pose.web.js');
const root = globalThis.document.documentElement;

function stepFrames(count) {
  for (let i = 0; i < count; i += 1) {
    const callback = frameQueue.shift();
    if (!callback) return;
    callback();
  }
}

function setSize(width, height) {
  globalThis.window.innerWidth = width;
  globalThis.window.innerHeight = height;
  globalThis.window.screen.orientation.type = width > height ? 'landscape-primary' : 'portrait-primary';
}

test('a rotation settles on the final pose, not an intermediate one', () => {
  setEnv({ right: 84, bottom: 34 });
  watchDevicePose();
  assert.equal(root.dataset.pose, 'open-horizontal');

  // Landscape to upright: the first event still reports the old size, then
  // the size moves through the animation (669x648 reads open-horizontal).
  listeners.get('orientationchange')();
  setSize(800, 800);
  stepFrames(2);
  setSize(669, 648);
  stepFrames(2);
  assert.equal(root.dataset.pose, 'open-horizontal');

  // The settled size arrives silently, as an eventless final update can.
  setSize(669, 930);
  setEnv({ top: 61, bottom: 34 });
  stepFrames(20);

  assert.equal(root.dataset.pose, 'open-vertical');
  assert.equal(root.dataset.poseSize, '669x930');
  assert.equal(frameQueue.length, 0);
});

test('stale transposed dimensions do not override the system orientation', () => {
  // innerWidth keeps reporting the landscape size after the rotation while
  // the layout is already portrait. The fold (short side) is unaffected;
  // the orientation must follow the system type on iOS.
  setSize(951, 648);
  setEnv({ right: 84, bottom: 34 });
  listeners.get('resize')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'open-horizontal');

  globalThis.window.screen.orientation.type = 'portrait-primary';
  listeners.get('screen-change')();
  stepFrames(20);

  assert.equal(root.dataset.pose, 'open-vertical');
  assert.equal(root.dataset.poseSize, '951x648');
});

test('an inset viewport after rotation does not un-open the device', () => {
  // Fresh landscape, full-bleed: settled fold is open.
  setSize(951, 669);
  setEnv({ right: 84, bottom: 34 });
  listeners.get('resize')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'open-horizontal');

  // Rotate to portrait: WebKit commits the inset viewport (env() collapses
  // to 0, height 869 instead of 930). Dimensions alone still read open.
  setSize(669, 869);
  setEnv({});
  listeners.get('orientationchange')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'open-vertical');

  // Rotate back: the inset landscape viewport is 951x587, whose short side
  // alone would misread closed. The fold is retained across the rotation.
  setSize(951, 587);
  setEnv({ right: 84, bottom: 34 });
  listeners.get('resize')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'open-horizontal');

  // A later resize at the same size is not a fold either.
  listeners.get('resize')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'open-horizontal');

  // Folding while staying in landscape is a real fold, not a rotation:
  // the closed size wins immediately.
  setSize(678, 445);
  setEnv({ left: 84, bottom: 34 });
  listeners.get('resize')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'closed-horizontal');
});

test('folding while rotating does not retain the open fold', () => {
  // Re-open in landscape and let it settle.
  setSize(951, 669);
  setEnv({ right: 84, bottom: 34 });
  listeners.get('resize')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'open-horizontal');

  // Rotate and fold at the same time: the short side moves far more than
  // any inset sum, so the closed dimensions must win over retention.
  setSize(466, 657);
  setEnv({ right: 84, bottom: 34 });
  listeners.get('orientationchange')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'closed-vertical');

  // And unfolding while rotating back opens again from dimensions.
  setSize(951, 669);
  listeners.get('resize')();
  stepFrames(20);
  assert.equal(root.dataset.pose, 'open-horizontal');
});

test('a window shorter than the large viewport is marked, and the mark clears when it recovers', () => {
  const doc = globalThis.document;
  let lvh = 669;
  doc.body = { appendChild: () => {} };
  doc.createElement = () => ({ style: {}, remove: () => {}, get offsetHeight() { return lvh; } });
  try {
    setEnv({});
    setSize(951, 587);
    watchDevicePose();
    stepFrames(10);
    assert.equal(root.dataset.viewportInset, '82');
    setSize(951, 669);
    listeners.get('resize')();
    stepFrames(10);
    assert.equal(root.dataset.viewportInset, undefined);
  } finally {
    delete doc.body;
    delete doc.createElement;
  }
});

import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { watchAlpine } from '../frontend/ui/alpineScope.web.js';

function fakeAlpine(scope) {
  const released = [];
  return {
    released,
    $data: () => scope,
    effect(run) { run(); return run; },
    release: runner => released.push(runner),
  };
}

function page() {
  globalThis.window = {};
  globalThis.document = new EventTarget();
}

afterEach(() => { delete globalThis.window; delete globalThis.document; });

test('an island drawn before Alpine starts still picks up the page state', () => {
  page();
  const seen = [];
  watchAlpine({}, scope => seen.push(scope.selectedMedia));
  assert.deepEqual(seen, []);
  window.Alpine = fakeAlpine({ selectedMedia: 'movie' });
  document.dispatchEvent(new Event('alpine:initialized'));
  assert.deepEqual(seen, ['movie']);
});

test('an island drawn after Alpine starts reads it at once and lets go on cleanup', () => {
  page();
  window.Alpine = fakeAlpine({ selectedMedia: 'anime' });
  const seen = [];
  const stop = watchAlpine({}, scope => seen.push(scope.selectedMedia));
  assert.deepEqual(seen, ['anime']);
  stop();
  assert.equal(window.Alpine.released.length, 1);
});

test('an island removed before Alpine starts never binds', () => {
  page();
  const seen = [];
  watchAlpine({}, scope => seen.push(scope))();
  window.Alpine = fakeAlpine({});
  document.dispatchEvent(new Event('alpine:initialized'));
  assert.deepEqual(seen, []);
});

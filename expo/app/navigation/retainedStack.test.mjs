import assert from 'node:assert/strict';
import test from 'node:test';
import { FRESH_MS, retainedLayers, returnAction } from './retainedStack.mjs';
import { getWriteVersion, noteRequest } from '../data/writeVersion.mjs';

const stack = ids => ids.map(id => ({ id, screen: 'Detail' }));
const keys = layers => layers.map(layer => layer.key);

test('the screen underneath stays mounted and only the top one is focused', () => {
  const layers = retainedLayers('tab:home', stack([1]));
  assert.deepEqual(keys(layers), ['tab:home', 'entry:1']);
  assert.deepEqual(layers.map(layer => layer.focused), [false, true]);
});

test('retention is bounded and always keeps the tab root', () => {
  assert.deepEqual(keys(retainedLayers('tab:home', stack([1, 2, 3, 4, 5]))),
    ['tab:home', 'entry:3', 'entry:4', 'entry:5']);
});

test('going back keeps each remaining screen under the same key', () => {
  const before = keys(retainedLayers('tab:home', stack([1, 2])));
  assert.deepEqual(keys(retainedLayers('tab:home', stack([1]))), before.slice(0, 2));
});

test('a fresh, unwritten screen is left alone on return', () => {
  const hidden = { at: 1000, writes: 2 };
  for (const canRevalidate of [true, false]) {
    assert.equal(returnAction({ hidden, now: 2000, writes: 2, canRevalidate }), 'keep');
  }
});

test('a write or old data revalidates in place; other screens rebuild after a write', () => {
  const hidden = { at: 0, writes: 0 };
  assert.equal(returnAction({ hidden, now: 10, writes: 1, canRevalidate: true }), 'revalidate');
  assert.equal(returnAction({ hidden, now: FRESH_MS + 1, writes: 0, canRevalidate: true }), 'revalidate');
  assert.equal(returnAction({ hidden, now: 10, writes: 1, canRevalidate: false }), 'rebuild');
  assert.equal(returnAction({ hidden, now: FRESH_MS + 1, writes: 0, canRevalidate: false }), 'keep');
});

test('only writes move the write version', () => {
  const start = getWriteVersion();
  noteRequest();
  noteRequest('get');
  assert.equal(getWriteVersion(), start);
  noteRequest('PATCH');
  assert.equal(getWriteVersion(), start + 1);
});

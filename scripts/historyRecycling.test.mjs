import assert from 'node:assert/strict';
import test from 'node:test';
import { blockCollapsed, blockSignature, itemsPerRow, recycledBlocks } from '../frontend/ui/historyRecycling.js';

const entries = Array.from({ length: 160 }, (_, index) => ({ key: `e${index}` }));

test('blocks keep every entry in order and break between rows', () => {
  const blocks = recycledBlocks(entries, 3, 6);
  assert.deepEqual(blocks.flat(), entries);
  assert.equal(blocks.every(block => block.length % 3 === 0 || block === blocks.at(-1)), true);
});

test('a list is one entry per row and a grid fits what the width holds', () => {
  assert.equal(itemsPerRow(350, undefined), 1);
  assert.equal(itemsPerRow(360, 112, 12), 3);
  assert.equal(itemsPerRow(0, 112, 12), 1);
});

test('only a far block whose current contents were measured is emptied', () => {
  const signature = blockSignature(entries.slice(0, 6));
  const measured = { signature, height: 540 };
  assert.equal(blockCollapsed('far', measured, signature), true);
  assert.equal(blockCollapsed('near', measured, signature), false);
  assert.equal(blockCollapsed(null, measured, signature), false);
  assert.equal(blockCollapsed('far', null, signature), false);
  assert.equal(blockCollapsed('far', measured, blockSignature(entries.slice(0, 7))), false);
});

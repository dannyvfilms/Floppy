// F-ICON.2: an info icon never outgrows the text it follows.
import assert from 'node:assert/strict';
import test from 'node:test';
import { infoIconSize } from '../frontend/ui/infoIconSize.js';

test('the info icon matches the capitals of the text beside it, down to a readable minimum', () => {
  assert.deepEqual([20, 18, 16].map(infoIconSize), [16, 14, 12]);
  assert.equal(infoIconSize(11), 12);
});

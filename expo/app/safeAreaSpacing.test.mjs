import assert from 'node:assert/strict';
import test from 'node:test';
import { horizontalContentPadding, topRowPadding, usesTopRow } from './safeAreaSpacing.mjs';

test('content margins mirror as the system rail changes sides', () => {
  for (const minimum of [16, 22]) {
    const leftRail = { left: 84, right: 0 };
    const rightRail = { left: 0, right: 84 };
    const left = horizontalContentPadding(leftRail, minimum);
    const right = horizontalContentPadding(rightRail, minimum);
    assert.deepEqual(left, { paddingLeft: 0, paddingRight: minimum });
    assert.deepEqual(right, { paddingLeft: minimum, paddingRight: 0 });
    assert.equal(horizontalContentPadding({ left: 0, right: 0 }, minimum).paddingLeft, minimum);
    assert.equal(horizontalContentPadding({ left: 0, right: 0 }, minimum).paddingRight, minimum);
    assert.deepEqual(horizontalContentPadding({ left: 10, right: 4 }, minimum),
      { paddingLeft: minimum - 10, paddingRight: minimum - 4 });
  }
});

test('only an open, upright Duo shares its top row with the top bar', () => {
  const duo = { hasHinge: true, key: 'open-vertical' };
  const insets = { top: 61, left: 0, right: 0 };
  assert.equal(usesTopRow(duo, insets), true);
  assert.equal(usesTopRow({ ...duo, hasHinge: false }, insets), false);
  for (const key of ['open-horizontal', 'closed-vertical', 'closed-horizontal', 'partial-vertical']) {
    assert.equal(usesTopRow({ ...duo, key }, insets), false);
  }
  assert.equal(usesTopRow(duo, { top: 0, left: 0, right: 84 }), false);
});

test('the top bar stays beside the clock only where there is room', () => {
  const insets = { top: 61 };
  assert.deepEqual(topRowPadding(insets, 669), { paddingTop: 16, paddingLeft: 16, paddingRight: 132, paddingBottom: 16 });
  assert.deepEqual(topRowPadding(insets, 380), { paddingTop: 61, paddingLeft: 16, paddingRight: 16, paddingBottom: 16 });
});

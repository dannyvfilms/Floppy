import assert from 'node:assert/strict';
import test from 'node:test';
import { dateRowLayout, numericDateText } from '../frontend/ui/dateRowLayout.js';

const row = {
  label: 'Published',
  dateText: 'Sep 30, 2026',
  numericText: '9/30/26',
  time: { clock: '12:00', meridiem: 'PM' },
  clearable: false,
};

test('a wide row keeps the full-size pills and the written date', () => {
  const layout = dateRowLayout({ ...row, width: 338 });
  assert.equal(layout.fontSize, 17);
  assert.equal(layout.numeric, false);
});

test('a 390px phone sheet tightens the pills but keeps the written date', () => {
  const layout = dateRowLayout({ ...row, width: 284 });
  assert.equal(layout.fontSize, 15);
  assert.equal(layout.numeric, false);
});

test('a narrower sheet shortens the date instead of wrapping', () => {
  assert.equal(dateRowLayout({ ...row, width: 254 }).numeric, true);
});

test('the clear button moves under the row only when nothing else holds it', () => {
  assert.equal(dateRowLayout({ ...row, width: 284, clearable: true }).clearInPanel, false);
  assert.equal(dateRowLayout({ ...row, width: 214, clearable: true }).clearInPanel, true);
});

test('the short date is month, day and two-digit year', () => {
  assert.equal(numericDateText({ year: 2026, month: 8, day: 30 }), '9/30/26');
});

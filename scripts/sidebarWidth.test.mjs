import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { SIDEBAR_WIDTH, clampSidebarWidth } from '../frontend/ui/sidebarWidth.mjs';

test('a sidebar width stays within its limits', () => {
  assert.equal(clampSidebarWidth(50), SIDEBAR_WIDTH.min);
  assert.equal(clampSidebarWidth(9000), SIDEBAR_WIDTH.max);
  assert.equal(clampSidebarWidth(300.4), 300);
});

test('the pre-paint script in base.html uses the same key and limits', () => {
  const base = readFileSync(new URL('../src/templates/base.html', import.meta.url), 'utf8');
  assert.ok(base.includes(`localStorage.getItem("${SIDEBAR_WIDTH.key}")`));
  assert.ok(base.includes(`width >= ${SIDEBAR_WIDTH.min} && width <= ${SIDEBAR_WIDTH.max}`));
});

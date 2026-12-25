import assert from 'node:assert/strict';
import test from 'node:test';
import { createChangeCheck, LIVE_PATH } from './libraryChangesCore.mjs';

const live = { isCurrent: () => true };

test('reloads only when the stamp moves, and asks again when told to wait', async () => {
  const stamps = ['a', 'a', 'b', 'b', 'b'];
  let ready = false;
  let reloads = 0;
  const check = createChangeCheck({
    request: async path => { assert.equal(path, LIVE_PATH); return { stamp: stamps.shift() }; },
    onChange: () => { if (!ready) return false; reloads += 1; return true; },
  });
  await check(live);
  await check(live);
  assert.equal(reloads, 0);
  await check(live);
  assert.equal(reloads, 0, 'a save is running');
  ready = true;
  await check(live);
  assert.equal(reloads, 1);
  await check(live);
  assert.equal(reloads, 1);
});

test('an older server ends the check; other failures are retried', async () => {
  const failing = status => createChangeCheck({
    request: async () => { throw Object.assign(new Error('x'), { status }); }, onChange: () => {},
  });
  assert.equal(await failing(404)(live), false);
  await assert.rejects(failing(503)(live));
});

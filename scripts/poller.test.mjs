import assert from 'node:assert/strict';
import test from 'node:test';
import { createPoller, MAX_BACKOFF_MS } from '../frontend/ui/poller.mjs';

// A hand-driven clock: `advance` fires timers in order and lets promises settle.
function harness(options) {
  let time = 0;
  let id = 0;
  const timers = new Map();
  const listeners = new Set();
  const page = { active: true };
  const settle = async () => { for (let i = 0; i < 8; i += 1) await null; };
  const poller = createPoller({
    now: () => time,
    setTimer: (fn, ms) => { timers.set(id += 1, { fn, at: time + ms }); return id; },
    clearTimer: key => timers.delete(key),
    environment: {
      isActive: () => page.active,
      subscribe: listener => { listeners.add(listener); return () => listeners.delete(listener); },
    },
    ...options,
  });
  return {
    poller, listeners, timers,
    async show(active) { page.active = active; listeners.forEach(fn => fn()); await settle(); },
    tick(ms) { time += ms; },
    settle,
    async advance(ms) {
      const end = time + ms;
      for (;;) {
        const next = [...timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!next) break;
        timers.delete(next[0]);
        time = Math.max(time, next[1].at);
        next[1].fn();
        await settle();
      }
      time = end;
    },
  };
}

test('checks on the interval and stops when told to', async () => {
  let runs = 0;
  const h = harness({ intervalMs: 1000, run: async () => { runs += 1; return runs < 3; } });
  await h.advance(10000);
  assert.equal(runs, 3);
  assert.equal(h.listeners.size, 0);
});

test('never overlaps a slow check, then spaces out until answers are quick again', async () => {
  let release;
  let runs = 0;
  const h = harness({ intervalMs: 1000, run: () => { runs += 1; return new Promise(r => { release = r; }); } });
  await h.advance(1000);
  await h.advance(5000);
  h.poller.checkNow();
  await h.advance(5000);
  assert.equal(runs, 1);
  release();
  await h.settle();
  await h.advance(1999);
  assert.equal(runs, 1);
  await h.advance(1);
  assert.equal(runs, 2);
  release();
  await h.settle();
  await h.advance(1000);
  assert.equal(runs, 3);
});

test('sends nothing while hidden and checks at once on return', async () => {
  let runs = 0;
  const h = harness({ intervalMs: 15000, run: async () => { runs += 1; } });
  await h.advance(15000);
  assert.equal(runs, 1);
  await h.show(false);
  await h.advance(60 * 60 * 1000);
  assert.equal(runs, 1);
  await h.show(true);
  await h.advance(0);
  assert.equal(runs, 2);
  await h.show(false);
  await h.show(true);
  await h.advance(0);
  assert.equal(runs, 2, 'flicking between tabs does not send another');
});

test('a background check keeps going while hidden', async () => {
  let runs = 0;
  const h = harness({ intervalMs: 1000, background: true, run: async () => { runs += 1; } });
  await h.show(false);
  await h.advance(3000);
  assert.equal(runs, 3);
});

test('failures back off, honour Retry-After, stay bounded and recover', async () => {
  const at = [];
  let time = 0;
  let mode = { retryAfterMs: 0 };
  const h = harness({ intervalMs: 1000, run: async () => { at.push(time); if (mode) throw mode; } });
  const step = async ms => { time += ms; await h.advance(ms); };
  await step(1000);
  await step(1999);
  assert.equal(at.length, 1);
  mode = { retryAfterMs: 60000 };
  await step(1);
  assert.equal(at.length, 2);
  await step(59999);
  assert.equal(at.length, 2);
  mode = null;
  await step(1);
  assert.equal(at.length, 3);
  await step(1000);
  assert.equal(at.length, 4, 'back to the normal interval');
  mode = new Error('down');
  for (let i = 0; i < 20; i += 1) await step(MAX_BACKOFF_MS);
  assert.ok(at.length > 20, 'still retrying at the longest wait');
});

test('gives up after maxChecks', async () => {
  let runs = 0;
  let limited = 0;
  const h = harness({ intervalMs: 10, maxChecks: 3, onLimit: () => { limited += 1; }, run: async () => { runs += 1; } });
  await h.advance(1000);
  assert.deepEqual([runs, limited], [3, 1]);
});

test('stop during a check schedules nothing more', async () => {
  let release;
  const h = harness({ intervalMs: 10, run: () => new Promise(r => { release = r; }) });
  await h.advance(10);
  h.poller.stop();
  release();
  await h.settle();
  assert.equal(h.timers.size, 0);
});

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

// The Discover page's state, shared by web and Expo.
const root = resolve(import.meta.dirname, '..');
let dir, kit, doc;

before(async () => {
  doc = installFakeDom();
  dir = await mkdtemp(join(tmpdir(), 'discover-page-'));
  const outfile = join(dir, 'test.mjs');
  await build({ stdin: { contents: `export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { useDiscoverPage } from '${root}/frontend/pages/useDiscoverPage.js';`, resolveDir: root },
    outfile, bundle: true, format: 'esm', platform: 'node', jsx: 'automatic',
    define: { 'process.env.NODE_ENV': '"development"' },
    plugins: [{ name: 'manual-poller', setup(builder) {
      builder.onResolve({ filter: /ui\/usePoller$/ }, args => ({ path: args.path, namespace: 'poller' }));
      builder.onLoad({ filter: /.*/, namespace: 'poller' }, () => ({ loader: 'js',
        contents: 'export function usePoller(run, options) { globalThis.testPoll = options.enabled ? run : null; }' }));
    } }] });
  kit = await import(pathToFileURL(outfile).href);
});
after(() => rm(dir, { recursive: true, force: true }));

const card = key => ({ cardKey: key, title: key });
const shelf = (key, ...cards) => ({ key, items: cards.map(card) });
const titles = view => view.rows.map(row => row.items.map(item => item.title));
const deferred = () => { const d = {}; d.promise = new Promise((ok, no) => { d.resolve = ok; d.reject = no; }); return d; };

async function open(options) {
  const { React, act, createRoot, useDiscoverPage } = kit;
  const seen = {};
  const Probe = props => { Object.assign(seen, useDiscoverPage({ labels: { error: 'No load', actionFailed: 'No go', refreshDone: 'Done' }, ...props })); return null; };
  const mounted = createRoot(doc.createElement('div'));
  const render = props => act(async () => { mounted.render(React.createElement(Probe, props)); });
  await render(options);
  return { seen, render, run: fn => act(async () => { await fn(); }), close: () => act(async () => mounted.unmount()) };
}

test('the page sent with the document is shown without asking again', async () => {
  let loads = 0;
  const page = await open({ transport: { load: async () => { loads += 1; return {}; } },
    initial: { mediaType: 'movie', showMore: true, rows: [shelf('a', 'one')] } });
  assert.equal(loads, 0);
  assert.equal(page.seen.viewProps.selectedMediaType, 'movie');
  assert.equal(page.seen.viewProps.showMore, true);
  assert.deepEqual(titles(page.seen.viewProps), [['one']]);
  await page.close();
});

test('the last shelves stay until the chosen tab arrives, and a slower older tab is dropped', async () => {
  const waiting = { tv: deferred(), anime: deferred() };
  const page = await open({ transport: { load: tab => waiting[tab.mediaType].promise },
    initial: { mediaType: 'all', rows: [shelf('a', 'one')] } });
  await page.run(() => page.seen.viewProps.onSelectMedia('tv'));
  await page.run(() => page.seen.viewProps.onSelectMedia('anime'));
  assert.equal(page.seen.viewProps.shownMediaType, 'all');
  assert.deepEqual(titles(page.seen.viewProps), [['one']]);
  await page.run(() => waiting.anime.resolve({ rows: [shelf('b', 'anime')] }));
  await page.run(() => waiting.tv.resolve({ rows: [shelf('c', 'tv')] }));
  assert.equal(page.seen.viewProps.shownMediaType, 'anime');
  assert.deepEqual(titles(page.seen.viewProps), [['anime']]);
  await page.close();
});

test('a tab that cannot load says so instead of showing another tab, and Retry recovers', async () => {
  let fail = true;
  const page = await open({ transport: { load: async () => { if (fail) throw new Error('Offline'); return { rows: [shelf('b', 'tv')] }; } },
    initial: { mediaType: 'all', rows: [shelf('a', 'one')] } });
  await page.run(() => page.seen.viewProps.onSelectMedia('tv'));
  assert.equal(page.seen.viewProps.error, 'Offline');
  assert.deepEqual(page.seen.viewProps.rows, []);
  fail = false;
  await page.run(() => page.seen.viewProps.onRetry());
  assert.equal(page.seen.viewProps.error, '');
  assert.deepEqual(titles(page.seen.viewProps), [['tv']]);
  await page.close();
});

test('hiding a title shows its answer, and a load from before it cannot bring it back', async () => {
  const slow = deferred();
  const page = await open({ transport: { load: () => slow.promise },
    initial: { mediaType: 'all', rows: [shelf('a', 'one', 'two')] } });
  await page.run(() => page.seen.reload());
  await page.run(() => page.seen.act(async () => ({ message: 'Hidden', undo: async () => ({ page: { mediaType: 'all', rows: [shelf('a', 'one', 'two')] } }),
    page: { mediaType: 'all', rows: [shelf('a', 'two')] } })));
  await page.run(() => slow.resolve({ rows: [shelf('a', 'one', 'two')] }));
  assert.deepEqual(titles(page.seen.viewProps), [['two']]);
  assert.equal(page.seen.toastProps.toast.message, 'Hidden');
  await page.run(() => page.seen.toastProps.onUndo());
  assert.deepEqual(titles(page.seen.viewProps), [['one', 'two']]);
  assert.equal(page.seen.toastProps.toast.visible, false);
  await page.close();
});

test('two quick hides answered out of order keep the later one', async () => {
  const first = deferred(), second = deferred();
  const page = await open({ transport: {}, initial: { mediaType: 'all', rows: [shelf('a', 'one', 'two', 'three')] } });
  await page.run(() => { page.seen.act(() => first.promise); page.seen.act(() => second.promise); });
  await page.run(() => second.resolve({ message: 'b', page: { mediaType: 'all', rows: [shelf('a', 'three')] } }));
  await page.run(() => first.resolve({ message: 'a', page: { mediaType: 'all', rows: [shelf('a', 'two', 'three')] } }));
  assert.deepEqual(titles(page.seen.viewProps), [['three']]);
  await page.close();
});

test('a failed action puts the card back and says why', async () => {
  const page = await open({ transport: { load: async () => ({ rows: [shelf('a', 'one')] }) },
    initial: { mediaType: 'all', rows: [shelf('a', 'one')] } });
  await page.run(async () => {
    page.seen.dropCard('one');
    await page.seen.act(async () => { throw Object.assign(new Error('Not now'), { reload: true }); });
  });
  assert.deepEqual(titles(page.seen.viewProps), [['one']]);
  assert.equal(page.seen.toastProps.toast.message, 'Not now');
  await page.close();
});

test('Refresh waits for the rebuild, then shows the new shelves and says so', async () => {
  let refreshing = true;
  const page = await open({ transport: { refresh: async () => {}, status: async () => ({ refreshing }), load: async () => ({ rows: [shelf('a', 'new')] }) },
    initial: { mediaType: 'all', rows: [shelf('a', 'old')] } });
  await page.run(() => page.seen.viewProps.onRefresh());
  assert.equal(page.seen.viewProps.refreshing, true);
  let again;
  await page.run(async () => { again = await globalThis.testPoll({ isCurrent: () => true }); });
  assert.equal(again, true);
  assert.deepEqual(titles(page.seen.viewProps), [['old']]);
  refreshing = false;
  await page.run(async () => { again = await globalThis.testPoll({ isCurrent: () => true }); });
  assert.equal(again, false);
  assert.equal(page.seen.viewProps.refreshing, false);
  assert.deepEqual(titles(page.seen.viewProps), [['new']]);
  assert.deepEqual(page.seen.toastProps.refreshStatus, { visible: true, message: 'Done' });
  await page.close();
});

test('signing out clears the shelves', async () => {
  const transport = { load: async () => ({ rows: [shelf('a', 'mine')] }) };
  const page = await open({ transport });
  assert.deepEqual(titles(page.seen.viewProps), [['mine']]);
  await page.render({ transport: {}, enabled: false, unavailable: 'Sign in' });
  assert.deepEqual(page.seen.viewProps.rows, []);
  assert.equal(page.seen.viewProps.error, 'Sign in');
  await page.close();
});

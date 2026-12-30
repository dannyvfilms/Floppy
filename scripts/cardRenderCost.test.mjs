// Render cost of card grids: a change to one shelf or one card re-renders only
// that shelf's or that card's MediaCard, and a changed card still re-renders.
// Renders the real shared components with react-dom over a minimal DOM.
import assert from 'node:assert/strict';
import { readFile, mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');
const support = join(root, 'scripts', 'test-support');

// Counts each MediaCard render by title, without changing the component.
const countRenders = {
  name: 'count-media-card-renders',
  setup(b) {
    b.onLoad({ filter: /frontend\/ui\/MediaCard\.jsx$/ }, async args => {
      const source = await readFile(args.path, 'utf8');
      const start = source.indexOf('export const MediaCard = React.memo(function MediaCard(');
      assert.ok(start >= 0, 'MediaCard is memoized');
      const body = source.indexOf(') {\n', start) + ') {\n'.length;
      return {
        contents: `${source.slice(0, body)}  globalThis.__cardRenders?.push(props.model?.title);\n${source.slice(body)}`,
        loader: 'jsx',
      };
    });
  },
};

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'card-render-'));
  const entry = join(dir, 'entry.jsx');
  await writeFile(entry, `
    export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { HomeShelves } from ${JSON.stringify(join(root, 'frontend/ui/HomeShelves.jsx'))};
    export { MediaCard } from ${JSON.stringify(join(root, 'frontend/ui/MediaCard.jsx'))};
    export { ArtworkImage } from ${JSON.stringify(join(root, 'frontend/ui/ArtworkImage.native.jsx'))};
  `);
  const outfile = join(dir, 'out.mjs');
  await build({
    entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')],
    resolveExtensions: ['.native.jsx', '.native.js', '.jsx', '.js', '.mjs'],
    alias: {
      'react-native': join(support, 'reactNativeStub.mjs'),
      'react-native-svg': join(support, 'reactNativeSvgStub.mjs'),
      'expo-image': join(support, 'expoImageStub.mjs'),
    },
    define: { 'process.env.NODE_ENV': '"development"' },
    plugins: [countRenders],
    logLevel: 'error',
  });
  const mod = await import(pathToFileURL(outfile).href);
  await rm(dir, { recursive: true, force: true });
  return mod;
}

const doc = installFakeDom();
const { React, act, createRoot, HomeShelves, MediaCard, ArtworkImage } = await load();
const card = title => ({ title, href: `/x/${title}`, image: { src: `https://example.test/${title}.jpg` }, shape: 'poster' });
const row = (id, count) => ({
  rowId: id, title: `Row ${id}`, total: count, loadedCount: count,
  items: Array.from({ length: count }, (_, i) => ({ id: `${id}${i}`, card: card(`${id}${i}`) })),
});
const tick = () => new Promise(done => setTimeout(done, 10));

async function mount(element) {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const view = createRoot(container);
  await act(async () => { view.render(element); await tick(); });
  return view;
}

// The text Home shows with these props.
async function shelfText(props) {
  const view = await mount(React.createElement(HomeShelves, props));
  const text = doc.body.textContent;
  await act(async () => view.unmount());
  return text;
}

function counting() {
  globalThis.__cardRenders = [];
  return globalThis.__cardRenders;
}

test('a shelf holding the same item twice shows both without a duplicate key', async () => {
  // Two plays of one episode are two Home items with one item id.
  const shelf = row('replay', 2);
  shelf.items.push({ ...shelf.items[0] });
  const errors = [];
  const original = console.error;
  console.error = (...args) => errors.push(args.join(' '));
  const renders = counting();
  try {
    const view = await mount(React.createElement(HomeShelves, {
      groups: [{ mediaType: 'tv', rows: [shelf] }],
    }));
    await act(async () => view.unmount());
  } finally {
    console.error = original;
  }
  assert.equal(renders.length, 3);
  assert.deepEqual(errors.filter(message => message.includes('same key')), []);
});

test('a Home shelf arriving renders only its own cards', async () => {
  const pending = {};
  const onLoadRow = id => new Promise(done => { pending[id] = done; });
  const renders = counting();
  const view = await mount(React.createElement(HomeShelves, {
    groups: [{ mediaType: 'movie', rows: [row('a', 5), row('b', 5)] }],
    deferredGroups: [{ mediaType: 'tv', rowIds: ['c', 'd'] }],
    onLoadRow, deferredDelayMs: 0,
  }));
  assert.equal(renders.length, 10, 'each built card renders once on mount');
  for (let wait = 0; wait < 50 && !(pending.c && pending.d); wait += 1) await act(tick);
  assert.ok(pending.c && pending.d, 'both deferred rows were requested');
  renders.length = 0;
  await act(async () => { pending.c(row('c', 4)); await tick(); });
  assert.deepEqual([...renders].sort(), ['c0', 'c1', 'c2', 'c3']);
  renders.length = 0;
  await act(async () => { pending.d(row('d', 3)); await tick(); });
  assert.deepEqual([...renders].sort(), ['d0', 'd1', 'd2']);
  await act(async () => view.unmount());
});

test('a waiting Home row shows its title before its cards arrive', async () => {
  let finish;
  const view = await mount(React.createElement(HomeShelves, {
    deferredGroups: [{ mediaType: 'tv', rowIds: ['c', 'd'], label: 'TV Shows', icon: { label: 'tv' }, rowTitles: { c: { titleMain: 'In Progress', titleDetail: 'Drama', summaryInline: 'Upcoming' } } }],
    onLoadRow: id => (id === 'c' ? new Promise(done => { finish = done; }) : new Promise(() => {})),
    deferredDelayMs: 0,
  }));
  const container = doc.body;
  assert.ok(container.textContent.includes('In Progress'));
  assert.ok(container.textContent.includes('Drama'));
  assert.ok(container.textContent.includes('Upcoming') && !container.textContent.includes('▼'), 'the sort shows without its arrow while the row waits');
  // No icon renderer is installed here, so the icon draws as its letter.
  assert.ok(container.textContent.includes('TIn Progress'), 'the media type icon sits before the title');
  for (let wait = 0; wait < 50 && !finish; wait += 1) await act(tick);
  // An empty row still disappears, title included.
  await act(async () => { finish(null); await tick(); });
  assert.ok(!container.textContent.includes('In Progress'));
  await act(async () => view.unmount());
});

test('a media type header carries the icon instead of its rows', async () => {
  const icon = { label: 'tv' };
  const props = {
    groups: [{ mediaType: 'tv', label: 'TV Shows', rows: [{ ...row('a', 1), titleMain: 'Loaded' }], icon }],
    deferredGroups: [{ mediaType: 'tv', label: 'Later Shows', icon, rowIds: ['c'], rowTitles: { c: { titleMain: 'Waiting' } } }],
    onLoadRow: () => new Promise(() => {}),
  };
  const drawn = showMediaTypeHeaders => shelfText({ ...props, showMediaTypeHeaders });
  // No icon renderer is installed here, so an icon draws as its letter.
  const withHeaders = await drawn(true);
  assert.ok(withHeaders.includes('TTV Shows') && withHeaders.includes('TLater Shows'));
  assert.ok(!withHeaders.includes('TLoaded') && !withHeaders.includes('TWaiting'));
  const without = await drawn(false);
  assert.ok(without.includes('TLoaded') && without.includes('TWaiting'));
});

test('Home ends with a link to its settings only when the person can change them', async () => {
  const text = props => shelfText({ groups: [{ mediaType: 'movie', rows: [row('a', 1)] }], ...props });
  const link = 'Want different rows?Configure Home Screen';
  assert.ok((await text({ onOpenSettings() {} })).includes(link));
  assert.ok((await text({ onOpenSettings() {}, settingsLinkProps: { href: '/settings' } })).includes(link));
  assert.ok(!(await text({ onOpenSettings() {}, readOnly: true })).includes(link));
  assert.ok(!(await text({})).includes(link), 'other shelf pages do not show it');
});

test('a changed card re-renders and its neighbours do not', async () => {
  const shelf = row('a', 4);
  const renders = counting();
  const props = { groups: [{ mediaType: 'movie', rows: [shelf] }] };
  const view = await mount(React.createElement(HomeShelves, props));
  renders.length = 0;
  // A rating saved or a cover arriving gives that card a new model.
  const items = shelf.items.map((item, index) => (index === 2
    ? { ...item, card: { ...item.card, title: 'a2 rated', image: { src: 'https://example.test/late.jpg' } } }
    : item));
  await act(async () => {
    view.render(React.createElement(HomeShelves, { groups: [{ mediaType: 'movie', rows: [{ ...shelf, items }] }] }));
    await tick();
  });
  assert.deepEqual(renders, ['a2 rated']);
  await act(async () => view.unmount());
});

test('MediaCard skips identical props and renders a new model', async () => {
  const renders = counting();
  const model = card('solo');
  const onOpen = () => {};
  const view = await mount(React.createElement(MediaCard, { model, onOpen }));
  await act(async () => { view.render(React.createElement(MediaCard, { model, onOpen })); await tick(); });
  assert.deepEqual(renders, ['solo']);
  await act(async () => { view.render(React.createElement(MediaCard, { model: { ...model, title: 'solo 2' }, onOpen })); await tick(); });
  assert.deepEqual(renders, ['solo', 'solo 2']);
  await act(async () => view.unmount());
});

test('native artwork falls back when the card-size image is missing', async () => {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const view = createRoot(container);
  await act(async () => {
    view.render(React.createElement(ArtworkImage, {
      src: 'https://images.igdb.com/igdb/image/upload/t_cover_big_2x/missing.jpg',
      fallback: 'https://example.test/fallback.jpg',
      title: 'Fallback Game',
    }));
  });
  for (let step = 0; step < 4; step += 1) await act(tick);
  const img = container.childNodes[0].childNodes.find(node => node.tagName === 'IMG');
  assert.equal(img?.getAttribute('data-src'), 'https://example.test/fallback.jpg');
  assert.ok(!container.textContent.includes('Fallback Game'), 'the loaded fallback replaces the placeholder title');
  await act(async () => view.unmount());
});

test('native artwork shows the unavailable state when every source fails', async () => {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const view = createRoot(container);
  await act(async () => {
    view.render(React.createElement(ArtworkImage, { src: 'https://example.test/missing.jpg' }));
  });
  for (let step = 0; step < 4; step += 1) await act(tick);
  const labels = [];
  const walk = node => { labels.push(node.attributes?.['aria-label']); node.childNodes.forEach(walk); };
  walk(container);
  // The state is announced, not printed: a card shows its title below the artwork already.
  assert.ok(labels.includes('Artwork unavailable'));
  assert.equal(container.textContent, '');
  await act(async () => view.unmount());
});

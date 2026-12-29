// A failed picture has one owner. ArtworkImage used to share it with image-fallback.js: the script swapped the image's
// address while React removed it, so the same failure showed a picture on one page load and a title on the next.
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import vm from 'node:vm';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'artwork-image-'));
  await writeFile(join(dir, 'entry.jsx'), `
    export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { ArtworkImage } from ${JSON.stringify(join(root, 'frontend/ui/ArtworkImage.web.jsx'))};
  `);
  const outfile = join(dir, 'out.mjs');
  await build({
    entryPoints: [join(dir, 'entry.jsx')], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')], resolveExtensions: ['.web.jsx', '.web.js', '.jsx', '.js', '.mjs'],
    alias: { 'react-native': join(root, 'scripts/test-support/reactNativeStub.mjs') },
    define: { 'process.env.NODE_ENV': '"development"' }, logLevel: 'error',
  });
  const mod = await import(pathToFileURL(outfile).href);
  await rm(dir, { recursive: true, force: true });
  return mod;
}

const doc = installFakeDom();
const proto = Object.getPrototypeOf(doc.createElement('img'));
// The page script reads `dataset`, and React listens for load and error on the image itself.
Object.defineProperty(proto, 'dataset', { get() {
  const attr = key => 'data-' + key.replace(/[A-Z]/g, letter => '-' + letter.toLowerCase());
  return new Proxy({}, { get: (_, key) => this.getAttribute(attr(key)) ?? undefined, set: (_, key, value) => { this.setAttribute(attr(key), value); return true; } });
} });
Object.defineProperty(proto, 'src', { configurable: true, get() { return this.getAttribute('src'); }, set(value) { this.setAttribute('src', value); } });
proto.addEventListener = function listen(type, listener) { (this.listeners ||= []).push([type, listener]); };

const pageListeners = [];
vm.runInNewContext(await readFile(join(root, 'src/static/js/image-fallback.js'), 'utf8'), { document: {
  documentElement: { dataset: { imgNone: 'data:none' } }, readyState: 'complete', querySelectorAll: () => [],
  addEventListener: (type, listener) => pageListeners.push([type, listener]),
} });
const { React, act, createRoot, ArtworkImage } = await load();

const find = (node, tag) => (node.tagName === tag ? node : node.childNodes.map(child => find(child, tag)).find(Boolean));

// The page script captures first, as it does in a browser.
async function fire(img, type, naturalWidth = 0) {
  img.naturalWidth = naturalWidth;
  const event = { type, target: img, currentTarget: img, bubbles: false, stopPropagation() {}, preventDefault() {} };
  await act(async () => {
    for (const [name, listener] of [...pageListeners, ...(img.listeners || [])]) if (name === type) listener.call(img, event);
  });
}

async function show(props) {
  const host = doc.createElement('div');
  doc.body.appendChild(host);
  const view = createRoot(host);
  const render = next => act(async () => view.render(React.createElement(ArtworkImage, next)));
  await render(props);
  return { host, render, img: () => find(host, 'IMG'), missing: () => find(host, 'SVG') };
}

test('a failed image always ends as the missing-artwork picture, with no words in the frame', async () => {
  const { host, img, missing } = await show({ src: '/broken.jpg', title: 'Sample Book' });
  assert.equal(host.textContent, '');
  const failed = img();
  await fire(failed, 'error');
  assert.equal(failed.src, '/broken.jpg', 'the page script leaves the image alone');
  assert.equal(img(), undefined);
  assert.equal(missing().getAttribute('aria-label'), 'Sample Book');
  assert.equal(host.textContent, '');
});

test('the fallback is tried once, then the missing-artwork picture', async () => {
  const { img, missing } = await show({ src: '/broken.jpg', fallback: '/also-broken.jpg', title: 'Sample' });
  await fire(img(), 'error');
  assert.equal(img().src, '/also-broken.jpg');
  await fire(img(), 'error');
  assert.ok(missing());
});

test('a 120px video placeholder uses the fallback', async () => {
  const { img } = await show({ src: '/max.jpg', fallback: '/small.jpg', fallbackOnSmall: true });
  await fire(img(), 'load', 120);
  assert.equal(img().src, '/small.jpg');
  await fire(img(), 'load', 120);
  assert.deepEqual([img().src, img().dataset.artworkState], ['/small.jpg', 'loaded']);
});

test('new artwork starts over after a failure', async () => {
  const { render, img, missing } = await show({ src: '/broken.jpg' });
  await fire(img(), 'error');
  await render({ src: '/good.jpg' });
  assert.equal(missing(), undefined);
  assert.equal(img().src, '/good.jpg');
});

test('the page script still covers images it owns', () => {
  const img = doc.createElement('img');
  img.src = '/broken.jpg';
  for (const [type, listener] of pageListeners) if (type === 'error') listener({ target: Object.assign(img, {}) });
  assert.equal(img.src, 'data:none');
});

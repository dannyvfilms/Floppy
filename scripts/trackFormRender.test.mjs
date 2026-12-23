// The shared Track form must settle when a caller leaves out the optional props
// (the Expo music and quick-track forms do).
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');
const support = join(root, 'scripts', 'test-support');

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'track-form-'));
  const entry = join(dir, 'entry.jsx');
  await writeFile(entry, `
    export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { TrackForm } from ${JSON.stringify(join(root, 'frontend/ui/TrackForm.jsx'))};
  `);
  const outfile = join(dir, 'out.mjs');
  await build({
    entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')],
    resolveExtensions: ['.jsx', '.js', '.mjs'],
    alias: {
      'react-native': join(support, 'reactNativeStub.mjs'),
      'react-native-svg': join(support, 'reactNativeSvgStub.mjs'),
      'expo-image': join(support, 'expoImageStub.mjs'),
    },
    define: { 'process.env.NODE_ENV': '"development"' },
    logLevel: 'error',
  });
  const mod = await import(pathToFileURL(outfile).href);
  await rm(dir, { recursive: true, force: true });
  return mod;
}

test('the form settles without the list of changed rows', async () => {
  const container = installFakeDom();
  const { React, act, createRoot, TrackForm } = await load();
  // The form reads its labels once per render, so this counts renders and stops a loop.
  let renders = 0;
  const labels = {
    get title() {
      renders += 1;
      if (renders > 50) throw new Error('The form keeps rendering');
      return 'Tracking';
    },
  };
  const view = createRoot(container);
  await act(async () => view.render(React.createElement(TrackForm, {
    fields: [], values: {}, labels, onChange() {}, onSubmit() {}, onClose() {},
  })));
  await act(async () => view.unmount());
  assert.ok(renders > 0 && renders < 10, `rendered ${renders} times`);
});

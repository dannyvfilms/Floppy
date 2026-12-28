import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');
const support = join(root, 'scripts/test-support');

test('music steps consume shell Back in order and release it before leaving the destination', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'music-back-'));
  try {
    const entry = join(dir, 'entry.jsx');
    const from = path => JSON.stringify(join(root, path));
    await writeFile(entry, `
      export { createElement, act, useState } from 'react';
      export { createRoot } from 'react-dom/client';
      export { renderToStaticMarkup } from 'react-dom/server';
      export { PageBack, ShellBackContext } from ${from('frontend/ui/PageBack.jsx')};
      export { claimBack, runClaimedBack } from ${from('expo/app/surfaces/shellContext.js')};
    `);
    const outfile = join(dir, 'out.mjs');
    await build({
      entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
      nodePaths: [join(root, 'node_modules')], resolveExtensions: ['.native.jsx', '.native.js', '.jsx', '.js', '.mjs'],
      alias: {
        'react-native': join(support, 'reactNativeStub.mjs'),
        'react-native-svg': join(support, 'reactNativeSvgStub.mjs'),
        'expo-image': join(support, 'expoImageStub.mjs'),
        '@react-native-masked-view/masked-view': join(support, 'maskedViewStub.mjs'),
      },
      banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
      define: { 'process.env.NODE_ENV': '"test"' }, logLevel: 'silent',
    });
    installFakeDom();
    const ui = await import(pathToFileURL(outfile));
    const rootView = ui.createRoot(document.body);
    let destination = 'music';
    function Steps() {
      const [step, setStep] = ui.useState('track');
      return ui.createElement(ui.ShellBackContext.Provider, { value: { shown: true, claim: ui.claimBack } },
        step !== 'artist' && ui.createElement(ui.PageBack, {
          claimOnly: true, onPress: () => setStep(step === 'track' ? 'album' : 'artist'),
        }), step);
    }
    ui.act(() => rootView.render(ui.createElement(Steps)));
    const back = () => ui.act(() => { if (!ui.runClaimedBack()) destination = 'previous'; });
    assert.equal(document.body.textContent, 'track');
    back();
    assert.equal(document.body.textContent, 'album');
    assert.equal(destination, 'music');
    back();
    assert.equal(document.body.textContent, 'artist');
    assert.equal(destination, 'music');
    back();
    assert.equal(destination, 'previous');
    ui.act(() => rootView.unmount());
    const render = shown => ui.renderToStaticMarkup(ui.createElement(ui.ShellBackContext.Provider,
      { value: { shown } }, ui.createElement(ui.PageBack, { onPress() {} })));
    assert.match(render(false), /Back/);
    assert.doesNotMatch(render(true), /Back/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

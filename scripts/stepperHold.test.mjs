// Holding a stepper button keeps stepping until it is let go or reaches the end of the range (#2468).
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test, { mock } from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');
const support = join(root, 'scripts', 'test-support');

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'stepper-hold-'));
  const entry = join(dir, 'entry.jsx');
  await writeFile(entry, `
    export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { NumberStepper } from ${JSON.stringify(join(root, 'frontend/ui/NumberPickerRow.jsx'))};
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


const palette = {};
const label = 'Score';

async function mount(props, start) {
  const container = installFakeDom();
  const { React, act, createRoot, NumberStepper } = await load();
  const seen = [];
  function Host() {
    const [value, setValue] = React.useState(start);
    return React.createElement(NumberStepper, { label, palette, ...props, value, onChange: next => { seen.push(Number(next)); setValue(next); } });
  }
  const view = createRoot(container);
  await act(async () => view.render(React.createElement(Host)));
  const button = name => globalThis.__pressables[name];
  const run = async callback => { await act(async () => callback()); };
  return { seen, button, run, hold: async (name, ms) => {
    await run(() => button(name).onPressIn());
    for (let passed = 0; passed < ms; passed += 20) await run(() => mock.timers.tick(20));
    await run(() => { button(name).onPressOut(); button(name).onPress(); });
  }, unmount: () => act(async () => view.unmount()) };
}

const variants = [
  ['the score field', { variant: 'field', field: { label, min: 0, max: 10, step: 0.5 } }, `Increase ${label}`],
  ['the plus and minus buttons', { min: 0, max: 10, step: 0.5 }, `${label}: increase`],
];

for (const [name, props, increase] of variants) {
  test(`${name}: a tap steps once and a hold keeps stepping`, async () => {
    const stepper = await mount(props, 5);
    mock.timers.enable({ apis: ['setTimeout'] });
    try {
      await stepper.hold(increase, 100);
      assert.deepEqual(stepper.seen, [5.5]);
      await stepper.hold(increase, 600);
      assert.deepEqual(stepper.seen, [5.5, 6, 6.5, 7]);
      const after = stepper.seen.length;
      await stepper.run(() => mock.timers.tick(1000));
      assert.equal(stepper.seen.length, after);
    } finally { mock.timers.reset(); }
    await stepper.unmount();
  });

  test(`${name}: a hold stops at the highest value`, async () => {
    const stepper = await mount(props, 9);
    mock.timers.enable({ apis: ['setTimeout'] });
    try { await stepper.hold(increase, 1500); } finally { mock.timers.reset(); }
    assert.deepEqual(stepper.seen, [9.5, 10]);
    await stepper.unmount();
  });
}

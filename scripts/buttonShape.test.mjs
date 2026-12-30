// F-SHAPE: the shared Button owns its corner. A screen cannot reshape it, and
// server-rendered `.ui-button` shares the same rule.
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { shapedButtons } from './templateButtons.mjs';

const root = resolve(import.meta.dirname, '..');

async function render(file, os, name = 'Button') {
  const directory = await mkdtemp(join(tmpdir(), 'button-shape-'));
  const outfile = join(directory, 'bundle.mjs');
  await build({
    stdin: {
      contents: `import { createElement } from 'react';
        import { renderToStaticMarkup } from 'react-dom/server.browser';
        import { ${name} as Control } from ${JSON.stringify(join(root, file))};
        export default props => renderToStaticMarkup(createElement(Control, props));`,
      resolveDir: root,
    },
    bundle: true, outfile, format: 'esm', platform: 'browser', jsx: 'automatic',
    resolveExtensions: os === 'web' ? ['.web.jsx', '.web.js', '.jsx', '.js'] : ['.jsx', '.js', '.web.js'],
    define: { 'process.env.NODE_ENV': '"production"', global: 'globalThis' },
    plugins: [{
      name: 'react-native',
      setup(b) {
        b.onResolve({ filter: /^react-native$/ }, () => ({ path: 'rn', namespace: 'rn' }));
        b.onLoad({ filter: /.*/, namespace: 'rn' }, () => ({
          contents: `export * from 'react-native-web'; export const Platform = { OS: ${JSON.stringify(os)} };`,
          resolveDir: root,
        }));
      },
    }],
  });
  try {
    return (await import(pathToFileURL(outfile))).default;
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

const radius = markup => markup.match(/border(?:-top-left)?-radius:\s*([^;"]+)/)?.[1];
const pill = { label: 'Save', onPress() {}, palette: { radius: 9999, radiusSmall: 6 } };

test('web Button leaves its corner to the stylesheet', async () => {
  const web = await render('frontend/ui/Button.web.jsx', 'web');
  assert.equal(radius(web(pill)), undefined);
});

test('the native file picker takes the button corner, not the screen card radius', async () => {
  const picker = await render('frontend/ui/controls/FilePicker.jsx', 'ios', 'FilePicker');
  assert.equal(radius(picker({ label: 'Select File', pickFiles() {}, palette: { radius: 10, radiusSmall: 6 } })), '6px');
});

// Metro and the web build pick Button.web.jsx on web; this file is the native one.
for (const os of ['ios', 'android']) {
  test(`shared Button on ${os} ignores a screen radius`, async () => {
    const shared = await render('frontend/ui/Button.jsx', os);
    assert.equal(radius(shared(pill)), '6px');
  });
}

test('server-rendered buttons share the corner, and only a custom theme changes it', async () => {
  const css = await readFile(join(root, 'frontend/ui/controls.css'), 'utf8');
  assert.match(css, /\.ui-button \{[^}]*border-radius: var\(--button-radius, \.375rem\);/);
  assert.match(css, /html\.custom \{\s*--button-radius: var\(--theme-radius\);/);
  // No other button rule may set a corner; only the icon-only circles do.
  const reshaping = [...css.matchAll(/([^{}]*\.ui-button[^{}]*)\{[^{}]*border-radius:\s*([^;}]+)/g)]
    .filter(([, selector, value]) => !selector.includes('ui-button-icon-only') && !value.includes('--button-radius'))
    .map(([, selector]) => selector.trim());
  assert.deepEqual(reshaping, []);
});

test('hand-written template buttons use the shared corner', async () => {
  const css = await readFile(join(root, 'src/static/css/input.css'), 'utf8');
  assert.match(css, /\.ui-corner \{\s*border-radius: var\(--button-radius, 0\.375rem\);/);
  const offenders = (await shapedButtons(root)).map(({ file, line }) => `${file}:${line}`);
  assert.deepEqual(offenders, [], 'Use `ui-corner`, not a themed `rounded*` class, on a template button (F-SHAPE)');
});

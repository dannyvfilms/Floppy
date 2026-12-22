// F-SHAPE: the shared Button owns its corner. A screen's palette cannot reshape
// it (icon-only controls excepted, so they can be circles), server-rendered
// `.ui-button` shares the same rule, and no button palette declares a corner.
import assert from 'node:assert/strict';
import { mkdtemp, readFile, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, relative, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { parse } from '@babel/parser';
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
const circle = { iconOnly: true, accessibilityLabel: 'Menu', onPress() {}, palette: { radius: 9999 } };

test('web Button ignores a screen radius, except to make an icon-only control a circle', async () => {
  const web = await render('frontend/ui/Button.web.jsx', 'web');
  assert.equal(radius(web(pill)), 'var(--button-radius, 6px)');
  assert.equal(radius(web(circle)), '9999px');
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
    assert.equal(radius(shared(circle)), '9999px');
  });
}

test('server-rendered buttons share the corner, and only a custom theme changes it', async () => {
  const css = await readFile(join(root, 'frontend/ui/controls.css'), 'utf8');
  assert.match(css, /\.ui-button \{[^}]*border-radius: var\(--button-radius, \.375rem\);/);
  assert.match(css, /html\.custom \{ --button-radius: var\(--theme-radius\); \}/);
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

async function sources(directory) {
  const entries = await readdir(join(root, directory), { withFileTypes: true });
  const nested = await Promise.all(entries.map(entry => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return entry.name === 'node_modules' ? [] : sources(path);
    return /\.(js|jsx)$/.test(entry.name) ? [path] : [];
  }));
  return nested.flat();
}

// Any object named as a button palette (buttonPalette, defaultButtons, ...).
const buttonPaletteName = /button.*palette|^(default)?buttons$/i;

test('no button palette declares a corner', async () => {
  const offenders = [];
  for (const file of [...await sources('frontend'), ...await sources('expo/app')]) {
    const { program } = parse(await readFile(join(root, file), 'utf8'), { sourceType: 'module', plugins: ['jsx'] });
    (function walk(node, name) {
      if (!node || typeof node !== 'object') return;
      let owner = name;
      if (node.type === 'VariableDeclarator' || node.type === 'FunctionDeclaration') owner = node.id?.name || name;
      if (node.type === 'JSXAttribute') owner = node.name.name;
      if (node.type === 'ObjectProperty' && (node.key.name || node.key.value) === 'radius' && buttonPaletteName.test(owner)) {
        offenders.push(`${relative(root, join(root, file))}:${node.loc.start.line} ${owner}`);
      }
      // A tone or nested object keeps its owner's name.
      for (const [key, value] of Object.entries(node)) {
        if (['loc', 'leadingComments', 'trailingComments', 'innerComments'].includes(key)) continue;
        if (Array.isArray(value)) value.forEach(child => walk(child, owner));
        else if (value && typeof value === 'object') walk(value, owner);
      }
    })(program, '');
  }
  assert.deepEqual(offenders, [], 'Button owns its corner (F-SHAPE); drop radius from these button palettes');
});

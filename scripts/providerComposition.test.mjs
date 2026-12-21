// Surface ownership and navigation placement on provider pages (L-SURFACE, L-NAV
// in docs/architecture/ui-design-layouts.md). Renders the real shared page with
// a host-element stub so every computed style can be read back.
import assert from 'node:assert/strict';
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const root = resolve(import.meta.dirname, '..');

const nativeStub = `
  import React from 'react';
  const flat = style => Array.isArray(style) ? Object.assign({}, ...style.map(flat)) : style || {};
  const host = name => React.forwardRef(function Host({ children, style, testID, role }, ref) {
    const resolved = typeof style === 'function' ? style({ pressed: false, focused: false }) : style;
    return React.createElement(name, { 'data-testid': testID, role, 'data-style': JSON.stringify(flat(resolved)) },
      typeof children === 'function' ? children({ pressed: false, focused: false }) : children);
  });
  export const View = host('div'), Text = host('span'), Pressable = host('button'), ScrollView = host('div'),
    Image = host('img'), TextInput = host('input'), Modal = host('div'), Switch = host('input'),
    ActivityIndicator = host('span');
  // Only imported by the grouped rows' menus and spinners; nothing here renders them.
  export const Animated = { View: host('div'), Value: class {}, timing: () => ({}) }, Easing = {}, AccessibilityInfo = {};
  export const StyleSheet = { create: styles => styles, flatten: flat, hairlineWidth: 1, absoluteFill: {}, absoluteFillObject: {} };
  export const Platform = { OS: 'web', select: map => map.web ?? map.default };
  export const useColorScheme = () => 'dark';
  export const useWindowDimensions = () => ({ width: 390, height: 844, fontScale: 1 });
`;

async function renderProviderPage() {
  const dir = await mkdtemp(join(tmpdir(), 'provider-composition-'));
  const entry = join(dir, 'entry.jsx');
  const stub = join(dir, 'native.mjs');
  await writeFile(stub, nativeStub);
  await writeFile(entry, `
    import React from 'react';
    import { renderToStaticMarkup } from 'react-dom/server';
    import { ProviderPageView } from ${JSON.stringify(join(root, 'frontend/providers/ProviderPageView.jsx'))};
    const tabs = ['overview', 'sync'].map(key => ({ key, label: key, url: '/' + key }));
    export const html = renderToStaticMarkup(<ProviderPageView
      model={{ contentOwner: 'react', tab: 'sync', tabs, urls: {}, provider: { label: 'Plex', media: [] } }}
      slots={{ sync: <marker-body /> }} palette={{ background: '#111111', surface: '#111111', page: '#000000' }}
      onNavigate={() => {}} />);
  `);
  const outfile = join(dir, 'out.cjs');
  await build({
    entryPoints: [entry], bundle: true, format: 'cjs', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')], resolveExtensions: ['.web.jsx', '.web.js', '.jsx', '.js', '.mjs'],
    alias: { 'react-native': stub, 'react-native-svg': join(root, 'scripts/test-support/reactNativeSvgStub.mjs') },
    define: { 'process.env.NODE_ENV': '"production"' }, logLevel: 'error',
  });
  const { html } = (await import(pathToFileURL(outfile).href)).default;
  await rm(dir, { recursive: true, force: true });
  return html;
}

// The elements open around `marker`, outermost first, with their styles.
function ancestors(html, marker) {
  const open = [];
  for (const [tag, closing, name, rest] of html.matchAll(/<(\/?)([a-z-]+)([^>]*)>/g)) {
    if (tag.includes(marker)) return open;
    if (closing) { open.pop(); continue; }
    if (rest.endsWith('/') || name === 'img') continue;
    const style = /data-style="([^"]*)"/.exec(rest)?.[1].replaceAll('&quot;', '"');
    open.push({ name, style: style ? JSON.parse(style) : {} });
  }
  throw new Error(marker + ' was not rendered');
}

const surfaceKeys = ['backgroundColor', 'borderWidth', 'borderColor', 'borderRadius', 'padding'];

test('the provider page paints no surface around its tabs or section bodies', async () => {
  const html = await renderProviderPage();
  for (const marker of ['role="tablist"', 'marker-body']) {
    const painted = ancestors(html, marker).flatMap(({ style }) => surfaceKeys.filter(key => style[key]));
    assert.deepEqual(painted, [], marker + ' sits inside a painted wrapper');
  }
});

test('provider screens do not recolour a section to lift it off a parent', async () => {
  const files = [
    ...(await readdir(join(root, 'frontend/providers'))).map(name => 'frontend/providers/' + name),
    'frontend/pages/ProviderDetailView.jsx', 'frontend/ui/SetupGuide.jsx',
  ].filter(name => name.endsWith('.jsx'));
  // Value and code boxes inside a setup guide are the one nested case (L-SURFACE.3).
  const allowed = 'const inner = { ...colors, surface: colors.surfaceDim || colors.surface };';
  const found = [];
  for (const file of files) {
    for (const [line, text] of (await readFile(join(root, file), 'utf8')).split('\n').entries()) {
      // A palette object spread over another one is an override; a default palette literal is not.
      if (/\.\.\.[\w.]+,[^}]*\b(background|surface):\s*[\w.]+\.surface(Strong|Dim)\b/.test(text) && text.trim() !== allowed) {
        found.push(`${file}:${line + 1}`);
      }
    }
  }
  assert.deepEqual(found, []);
});

test('the server-rendered provider wrapper is layout only', async () => {
  const css = await readFile(join(root, 'frontend/providers/provider-page.css'), 'utf8');
  const rule = /^\.provider-page \{([^}]*)\}/m.exec(css)[1];
  assert.doesNotMatch(rule, /background|border|padding|box-shadow/);
});

// The theme is the one place shared components get their colours: no component keeps a copy.
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { parse } from '@babel/parser';
import { build } from 'esbuild';
import { darkTokens } from '../frontend/ui/themeTokens.js';
import { DARK, resolveTheme } from '../expo/app/themeState.js';

const root = resolve(import.meta.dirname, '..');
// './theme' picks a platform file, so bundle it as the apps do.
async function load(platform) {
  const { outputFiles } = await build({
    stdin: { contents: "export * from './theme'; export * from './themePalette';", resolveDir: join(root, 'frontend/ui') },
    bundle: true, write: false, format: 'esm', resolveExtensions: [`.${platform}.js`, '.js'],
  });
  return import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].contents).toString('base64')}`);
}
const { setTheme, theme, themePalette, onArtwork } = await load('native');
const { theme: webTheme } = await load('web');

test('the apps and the shared components read one set of dark colours', () => {
  assert.equal(DARK, darkTokens);
  assert.deepEqual(Object.keys(webTheme).sort(), Object.keys(theme).sort(), 'theme.native.js and theme.web.js name the same colours');
});

test('the dark colours match the web stylesheet', async () => {
  const css = await readFile(join(root, 'src/static/css/input.css'), 'utf8');
  const web = { background: 'page-bg', surface: 'surface', surfaceStrong: 'surface-strong', surfaceBorder: 'surface-border',
    text: 'text', textSecondary: 'text-secondary', textMuted: 'text-muted', accent: 'accent', link: 'link', dangerText: 'error-text' };
  for (const [key, name] of Object.entries(web)) {
    assert.equal(css.match(new RegExp(`--color-${name}:\\s*(#[0-9a-f]{6})`, 'i'))?.[1], darkTokens[key], key);
  }
});

test('a palette follows the theme and keeps what is its own', () => {
  const palette = themePalette(['text', 'badgeBackground', 'fill:success'], { radius: 8 });
  assert.deepEqual({ ...palette }, { text: theme.text, badgeBackground: theme.surfaceStrong, fill: theme.success, radius: 8 });
  const { tokens } = resolveTheme({ theme: 'light' });
  setTheme(() => tokens);
  assert.equal({ ...palette }.text, tokens.text, 'a new theme reaches a palette made before it');
  setTheme(() => darkTokens);
  assert.throws(() => themePalette(['nope']), /Unknown theme colour/);
});

test('text over artwork stays light in the light theme', () => {
  setTheme(() => resolveTheme({ theme: 'light' }).tokens);
  assert.equal(onArtwork.text, darkTokens.text);
  assert.equal(onArtwork.textMuted, darkTokens.textSecondary);
  setTheme(() => darkTokens);
});

test('text on an accent fill is the colour that goes with that fill', () => {
  assert.equal(themePalette(['accentStrong', 'accentText']).accentText, theme.onAccentStrong);
  assert.equal(themePalette(['accentText', 'accentStrong:accent']).accentText, theme.accentContrast);
  assert.equal(themePalette(['accentStrong:accent', 'accentText:text']).accentText, theme.text);
});

// These draw their own picture, not the page: text over artwork, and the statistics charts' night-sky panels.
const OWN_LOOK = new Set(['frontend/ui/ProgressShowCard.jsx', 'frontend/ui/StatisticsCharts.jsx', 'frontend/ui/StatisticsSections.jsx']);
// statusTones.js pairs a pale and a dark text for the same status, picked by the card behind it.
const SOURCES = new Set(['frontend/settings/statusTones.js', 'frontend/ui/themeTokens.js', 'frontend/ui/theme.js',
  'frontend/ui/theme.web.js', 'frontend/ui/buttonTones.js']);
const names = new Set([...Object.keys(theme), 'card', 'muted', 'badgeBackground', 'badgeText', 'badgeBorder', 'badgeHover', 'accentText']);
const literalColor = /^(#[0-9a-f]{3,8}|rgba?\(.*\)|var\(--color-[^)]*\))$/i;

async function sources(directory) {
  const entries = await readdir(join(root, directory), { withFileTypes: true });
  return (await Promise.all(entries.map(entry => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return entry.name === 'node_modules' ? [] : sources(path);
    return /\.jsx?$/.test(entry.name) ? [path] : [];
  }))).flat();
}

function walk(node, visit) {
  if (!node || typeof node !== 'object') return;
  if (Array.isArray(node)) { node.forEach(child => walk(child, visit)); return; }
  if (node.type) visit(node);
  Object.entries(node).forEach(([key, value]) => { if (key !== 'loc' && !key.endsWith('Comments')) walk(value, visit); });
}

test('no shared component restates the theme', async () => {
  const copies = [];
  for (const file of await sources('frontend')) {
    if (OWN_LOOK.has(file) || SOURCES.has(file)) continue;
    walk(parse(await readFile(join(root, file), 'utf8'), { sourceType: 'module', plugins: ['jsx'] }).program, node => {
      if (node.type !== 'ObjectExpression') return;
      const set = node.properties.filter(({ key, value }) => names.has(key?.name ?? key?.value)
        && value?.type === 'StringLiteral' && literalColor.test(value.value));
      if (set.length > 2) copies.push(`${file}:${node.loc.start.line} sets ${set.map(({ key }) => key.name ?? key.value).join(', ')}`);
    });
  }
  assert.deepEqual(copies, [], 'Take these from themePalette([...]) in frontend/ui/themePalette.js');
});

test('the mounted native shell and search follow preset, custom and system changes', async () => {
  const { outputFiles } = await build({
    stdin: {
      contents: `export * from './expo/app/theme';
        export { setThemeSetting, setSystemScheme } from './expo/app/themeState';
        export { theme } from './frontend/ui/theme';`,
      resolveDir: root,
    },
    bundle: true, write: false, format: 'esm',
    plugins: [{ name: 'device-scheme', setup(builder) {
      builder.onResolve({ filter: /^react-native$/ }, () => ({ path: 'scheme', namespace: 'mock' }));
      builder.onLoad({ filter: /.*/, namespace: 'mock' }, () => ({ contents: 'export const Appearance = {};' }));
    } }],
  });
  const { shellPalette, searchPalette, theme, setThemeSetting, setSystemScheme } =
    await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].contents).toString('base64')}`);
  setSystemScheme('light');
  const custom = { page_bg: '#143639', surface: '#294952', text: '#7cfff1', muted: '#6ddddd' };
  for (const setting of [{ theme: 'gruvbox' }, { theme: 'custom', custom }, { theme: 'system' }]) {
    setThemeSetting(setting);
    const { tokens } = resolveTheme(setting, 'light');
    assert.equal(shellPalette.background, tokens.background);
    assert.equal(shellPalette.sidebar, tokens.sidebar);
    assert.equal(shellPalette.text, tokens.text);
    assert.equal(theme.link, tokens.link);
    assert.equal(theme.textMuted, tokens.textMuted);
    assert.equal({ ...searchPalette }.panel, tokens.surface);
    assert.equal(searchPalette.errorBorder, tokens.surfaceMuted);
  }
});

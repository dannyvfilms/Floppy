// C-ACTION.2: the shared Button owns the colours of its tones. A screen names a tone; only a theme sets a colour.
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { parse } from '@babel/parser';
import { BUTTON_TONES, buttonChip, buttonTone, setButtonTheme } from '../frontend/ui/buttonTones.js';
import { PRESETS, buttonThemeFor, resolveTheme } from '../expo/app/themeState.js';

const root = resolve(import.meta.dirname, '..');
const indigo = { action: '#4f46e5', actionPressed: '#4338ca', onAction: '#ffffff' };
const themeOf = (theme, custom) => {
  const resolved = resolveTheme({ theme, custom });
  return { ...resolved.tokens, ...indigo, ...buttonThemeFor(resolved) };
};

const channels = hex => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16) / 255);
const luminance = hex => channels(hex).map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  .reduce((sum, c, index) => sum + c * [0.2126, 0.7152, 0.0722][index], 0);
const contrast = (a, b) => {
  const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y);
  return (high + 0.05) / (low + 0.05);
};

test('every tone is readable in every built-in theme', () => {
  const weak = [];
  for (const theme of ['light', 'dark', ...Object.keys(PRESETS)]) {
    const colors = themeOf(theme);
    setButtonTheme(() => colors);
    for (const tone of BUTTON_TONES) {
      const { background, text } = buttonTone(tone);
      const ratio = contrast(text, background === 'transparent' ? colors.surface : background);
      if (ratio < 4.5) weak.push(`${theme} ${tone} ${ratio.toFixed(2)}`);
    }
  }
  assert.deepEqual(weak, []);
});

test('a custom palette colours the buttons from its own colours, light or dark', () => {
  const custom = { surface: '#fffaf0', text: '#1a1a1a', accent: '#0b6e4f', accent_text: '#ffffff', surface_opacity: 82 };
  const colors = themeOf('custom', custom);
  setButtonTheme(() => colors);
  assert.deepEqual([buttonTone('primary').background, buttonTone('primary').text], ['#0b6e4f', '#ffffff']);
  assert.equal(buttonTone('text').text, '#0b6e4f');
  assert.ok(contrast(buttonTone('surface').text, buttonTone('surface').background) >= 4.5);
  for (const [surface, text] of [['#fffaf0', '#1a1a1a'], ['#ffffff', '#1f2937'], ['#2a2f35', '#f3f4f6'], ['#101018', '#ffffff']]) {
    const mine = themeOf('custom', { ...custom, surface, text });
    setButtonTheme(() => mine);
    for (const tone of ['surface', 'ghost', 'ghost-danger']) {
      const { background, text: label } = buttonTone(tone);
      const ratio = contrast(label, background === 'transparent' ? surface : background);
      assert.ok(ratio >= 4.5, `${tone} on ${surface}: ${ratio.toFixed(2)}`);
    }
  }
});

test('Cancel in a sheet never looks like the primary beside it', async () => {
  const sheet = await readFile(join(root, 'expo/app/components/AdaptivePresentationSheet.jsx'), 'utf8');
  assert.equal(sheet.match(/label=\{cancelLabel\} tone="text-quiet"/g)?.length, 2);
  for (const theme of ['light', 'dark', ...Object.keys(PRESETS)]) {
    const colors = themeOf(theme);
    setButtonTheme(() => colors);
    assert.notEqual(buttonTone('text-quiet').text, buttonTone('text').text, theme);
  }
});

test('a value chip has no edge and takes the platform grey where there is one', async () => {
  const colors = themeOf('light');
  setButtonTheme(() => colors);
  assert.deepEqual(buttonChip(null), { background: colors.surfaceStrong, pressed: colors.surfaceStrong, text: colors.text, border: 'transparent' });
  assert.equal(buttonChip('system').background, 'system');
  assert.match(await readFile(join(root, 'frontend/ui/controls.css'), 'utf8'), /\.ui-button\.ui-button-chip \{ border-color: transparent; \}/);
});

test('the web draws the same tones from theme variables', async () => {
  const css = await readFile(join(root, 'frontend/ui/controls.css'), 'utf8');
  for (const tone of BUTTON_TONES.filter(name => name !== 'primary')) {
    assert.match(css, new RegExp(`\\.ui-button\\.ui-button-tone-${tone}(,[^{]*)? \\{[^}]*background: [^}]*color: |\\.ui-button\\.ui-button-tone-${tone}(,[^{]*)? \\{[^}]*color: [^}]*background: `), tone);
  }
  // The danger label is the same mix as buttonThemeFor's: a fixed red vanishes on a light custom palette.
  assert.match(css, /html\.custom \{[^}]*--button-danger-text: color-mix\(in srgb, #ef4444 50%, var\(--color-text\)\)/);
  assert.match(css, /\.ui-button-tone-ghost-danger \{[^}]*color: var\(--button-danger-text, var\(--color-error-text\)\)/);
  const web = await readFile(join(root, 'frontend/ui/Button.web.jsx'), 'utf8');
  assert.doesNotMatch(web, /palette|borderColor|#[0-9a-f]{3,6}\b/i, 'web colours belong in controls.css');
});

async function sources(directory) {
  const entries = await readdir(join(root, directory), { withFileTypes: true });
  return (await Promise.all(entries.map(entry => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return entry.name === 'node_modules' ? [] : sources(path);
    return /\.jsx?$/.test(entry.name) ? [path] : [];
  }))).flat();
}

const quiet = ['loc', 'leadingComments', 'trailingComments', 'innerComments'];
function walk(node, visit) {
  if (!node || typeof node !== 'object') return;
  if (Array.isArray(node)) { node.forEach(child => walk(child, visit)); return; }
  if (node.type) visit(node);
  Object.entries(node).forEach(([key, value]) => { if (!quiet.includes(key)) walk(value, visit); });
}

// What a screen may not hand to Button, and the colours it may not redefine.
const LOOKS = new Set(['palette', 'style', 'color', 'colors', 'background', 'backgroundColor', 'borderColor']);
const strings = node => {
  const found = [];
  if (node?.type === 'StringLiteral') found.push(node.value);
  else if (node?.type === 'JSXExpressionContainer') found.push(...strings(node.expression));
  else if (node?.type === 'ConditionalExpression') found.push(...strings(node.consequent), ...strings(node.alternate));
  return found;
};

test('screens name a tone and never a colour', async () => {
  const offenders = [];
  for (const file of [...await sources('frontend'), ...await sources('expo/app')]) {
    if (/ui\/(Button(\.\w+)?\.jsx|buttonTones\.js)$/.test(file)) continue;
    const { program } = parse(await readFile(join(root, file), 'utf8'), { sourceType: 'module', plugins: ['jsx'] });
    const names = new Set();
    walk(program, node => {
      if (node.type !== 'ImportDeclaration') return;
      if (/\/Button\.jsx$/.test(node.source.value)) offenders.push(`${file}: import './Button', so each platform gets its own`);
      if (/\/Button(\.jsx)?$/.test(node.source.value)) node.specifiers.forEach(item => names.add(item.local.name));
    });
    walk(program, node => {
      const at = `${file}:${node.loc?.start.line}`;
      if (node.type === 'ObjectProperty' && /^(danger-solid|danger-deep|ghost-danger)$/.test(node.key.value)
        && node.value.type === 'ObjectExpression') offenders.push(`${at}: redefines the ${node.key.value} tone`);
      if (node.type !== 'JSXOpeningElement' || !names.has(node.name.name)) return;
      for (const attribute of node.attributes) {
        const name = attribute.name?.name;
        if (LOOKS.has(name)) offenders.push(`${at}: ${name}`);
        if (name === 'tone') strings(attribute.value).filter(tone => !BUTTON_TONES.includes(tone))
          .forEach(tone => offenders.push(`${at}: unknown tone ${tone}`));
      }
    });
  }
  assert.deepEqual(offenders, [], 'Button owns its colours (C-ACTION.2): choose a tone');
});

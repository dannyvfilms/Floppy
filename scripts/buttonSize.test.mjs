// C-ACTION.2: the shared Button owns its height and touch target. The numbers live in
// frontend/ui/buttonSize(.native).js and, for browsers, in controls.css; no other rule or screen sets them.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { build } from 'esbuild';

const root = resolve(import.meta.dirname, '..');

// Loads a module as `os` would, with a Pressable that reports the size and touch area it was given.
async function load(contents, os) {
  const { outputFiles } = await build({
    stdin: { contents, resolveDir: root }, bundle: true, write: false, format: 'esm', platform: 'browser', jsx: 'automatic',
    resolveExtensions: os === 'web' ? ['.web.jsx', '.web.js', '.jsx', '.js'] : [`.${os}.js`, '.native.js', '.jsx', '.js'],
    define: { 'process.env.NODE_ENV': '"production"', global: 'globalThis' },
    plugins: [{
      name: 'react-native',
      setup(b) {
        b.onResolve({ filter: /^react-native$/ }, () => ({ path: 'rn', namespace: 'rn' }));
        b.onLoad({ filter: /.*/, namespace: 'rn' }, () => ({
          contents: `import { createElement } from 'react';
            import { StyleSheet } from 'react-native-web';
            export { StyleSheet, Text, View, Animated, Easing, ActivityIndicator, AccessibilityInfo } from 'react-native-web';
            export const Platform = { OS: ${JSON.stringify(os)}, select: o => o[${JSON.stringify(os)}] ?? o.native ?? o.default };
            export const PlatformColor = name => name;
            export const Pressable = ({ style, hitSlop }) => {
              const { height, minHeight } = StyleSheet.flatten(style({}));
              return createElement('i', null, JSON.stringify({ height: height ?? minHeight, hitSlop }).replaceAll('"', '~'));
            };`,
          resolveDir: root,
        }));
      },
    }],
  });
  return (await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].contents).toString('base64')}`)).default;
}

const native = os => load(`import { createElement } from 'react';
  import { renderToStaticMarkup } from 'react-dom/server.edge';
  import { Button } from './frontend/ui/Button.jsx';
  import { IconButton } from './frontend/ui/IconButton.jsx';
  const read = element => JSON.parse(renderToStaticMarkup(element).replace(/<\\/?i>/g, '').replaceAll('~', '"'));
  export default { button: props => read(createElement(Button, { label: 'Save', ...props })),
    icon: props => read(createElement(IconButton, { label: 'More', ...props })) };`, os);

for (const [os, target] of [['ios', 44], ['android', 48]]) {
  test(`${os} buttons are 36, 44 and 50 high and always reach a ${target} touch target`, async () => {
    const { button, icon } = await native(os);
    const heights = [undefined, 'sm', 'md', 'lg'].map(size => button({ size }).height);
    assert.deepEqual(heights, [36, 36, 44, 50]);
    for (const props of [{}, { size: 'md' }, { size: 'lg' }, { iconOnly: true }]) {
      const { height, hitSlop } = button(props);
      assert.ok(height + hitSlop.top + hitSlop.bottom >= target, JSON.stringify(props));
      // Text buttons sit 8 apart, so a sideways reach over 4 would steal a neighbour's taps.
      if (!props.iconOnly) assert.ok(hitSlop.left <= 4 && hitSlop.right <= 4);
    }
    const small = icon({ size: 32 });
    assert.equal(small.height + 2 * small.hitSlop, target);
  });
}

test('browser card link actions keep a real anchor with the 36 px icon button target', async () => {
  const { outputFiles } = await build({
    stdin: { contents: `import { createElement } from 'react';
      import { renderToStaticMarkup } from 'react-dom/server.edge';
      import { MediaCard } from './frontend/ui/MediaCard.web.jsx';
      export default model => renderToStaticMarkup(createElement(MediaCard, { model }));`, resolveDir: root, loader: 'jsx' },
    bundle: true, write: false, format: 'esm', jsx: 'automatic', platform: 'browser', logLevel: 'error',
    alias: { 'react-native': 'react-native-web' },
    resolveExtensions: ['.web.jsx', '.web.js', '.jsx', '.js', '.mjs'],
    define: { 'process.env.NODE_ENV': '"production"', global: 'globalThis' },
  });
  // The card measures title text on a canvas when its module loads.
  globalThis.document = { createElement: () => ({ getContext: () => null }) };
  const { default: render } = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].contents).toString('base64')}`);
  delete globalThis.document;
  const link = { kind: 'link', tone: 'amber', title: 'View your activity history', href: '/history?x=1' };
  // The grid card draws these in its overlay; the list view draws them at the end of its row.
  for (const layout of ['grid', 'row']) {
    const html = render({ layout, title: 'Title', href: '/t', image: {}, shape: 'poster',
      actions: { items: [link], external: layout === 'grid' } });
    const anchor = html.match(/<a [^>]*href="\/history\?x=1"[^>]*>/)?.[0];
    assert.ok(anchor, `${layout}: the action is an anchor`);
    assert.match(anchor, /aria-label="View your activity history"/, layout);
    assert.match(anchor, /style="[^"]*width:36px;[^"]*height:36px/, layout);
    assert.equal(/target="_blank"/.test(anchor), layout === 'grid', layout);
  }
});

test('browser card draws an upcoming-date chip when it has no live status slot', async () => {
  const { outputFiles } = await build({
    stdin: { contents: `import { createElement } from 'react';
      import { renderToStaticMarkup } from 'react-dom/server.edge';
      import { MediaCard } from './frontend/ui/MediaCard.web.jsx';
      export default model => renderToStaticMarkup(createElement(MediaCard, { model }));`, resolveDir: root, loader: 'jsx' },
    bundle: true, write: false, format: 'esm', jsx: 'automatic', platform: 'browser', logLevel: 'error',
    alias: { 'react-native': 'react-native-web' },
    resolveExtensions: ['.web.jsx', '.web.js', '.jsx', '.js', '.mjs'],
    define: { 'process.env.NODE_ENV': '"production"', global: 'globalThis' },
  });
  globalThis.document = { createElement: () => ({ getContext: () => null }) };
  const { default: render } = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].contents).toString('base64')}`);
  delete globalThis.document;
  // Collection mode sends no statusId, but keeps the upcoming date.
  const html = render({ title: 'Title', href: '/t', image: {}, shape: 'poster', statusId: null,
    statusChip: { kind: 'event', label: 'In 5 days' } });
  assert.match(html, /In 5 days/);
});

test('browser buttons draw the sizes in buttonSize.js, and nothing else sets a height', async () => {
  const { buttonSize, TOUCH_TARGET } = await load(`import * as size from './frontend/ui/buttonSize'; export default size;`, 'web');
  assert.deepEqual([undefined, 'sm', 'md', 'lg'].map(size => buttonSize(size).height), [36, 32, 36, 44]);
  const css = (await readFile(join(root, 'frontend/ui/controls.css'), 'utf8')).replace(/\/\*[\s\S]*?\*\//g, '');
  const px = value => Number.parseFloat(value) * 16;
  const rule = selector => css.split(`\n${selector} {`)[1].split('}')[0];
  const read = (selector, name) => rule(selector).match(new RegExp(`(?:^|[\\s;])${name}: ([\\d.]+)rem`))?.[1];
  for (const [selector, size] of [['.ui-button', 'md'], ['.ui-button-sm', 'sm'], ['.ui-button-lg', 'lg']]) {
    const { height, label, lineHeight } = buttonSize(size);
    assert.equal(px(read(selector, '--button-height')), height, selector);
    assert.equal(px(read(selector, 'font-size')), label, selector);
    assert.equal(px(read(selector, '--button-line') ?? read('.ui-button', '--button-line')), lineHeight, selector);
  }
  assert.match(css, new RegExp(`pointer: coarse[\\s\\S]*?\\.ui-button::after \\{[^}]*100% - ${TOUCH_TARGET / 16}rem`));
  // Only square icon buttons have a size of their own.
  const resized = [...css.matchAll(/([^{}]*\.ui-button(?![\w-]*::)[^{}]*)\{([^{}]*)\}/g)]
    .map(([, selector, body]) => [selector.trim(), body])
    .filter(([selector, body]) => !/^\.ui-button(-sm|-lg)?$/.test(selector) && !/svg$|::after$/.test(selector)
      && !/ui-button-icon-only|ui-menu-has-icon|ui-bulk-buttons/.test(selector)
      && /(?:^|[\s;])(?:padding|padding-block|padding-top|padding-bottom|height|min-height|--button-height)\s*:/.test(body))
    .map(([selector]) => selector);
  assert.deepEqual(resized, [], 'Button owns its height (C-ACTION); pass `size` instead');
});

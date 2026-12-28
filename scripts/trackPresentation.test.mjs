import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { installFakeDom } from './test-support/fakeDom.mjs';

test('Android tracking uses the full detent while other platforms retain both detents', async () => {
  const root = resolve(import.meta.dirname, '..');
  const result = await build({
    stdin: { contents: `export { TrackPresentation } from './expo/app/surfaces/TrackPresentation';
      export { Platform } from 'react-native';`, resolveDir: root, loader: 'jsx' },
    bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic',
    external: ['react', 'react/jsx-runtime'],
    plugins: [{ name: 'sheet-test', setup(build) {
      build.onResolve({ filter: /^(react-native|.*AdaptivePresentationSheet|.*TrackFormTabs)$/ }, args =>
        ({ path: args.path, namespace: 'sheet-test' }));
      build.onLoad({ filter: /.*/, namespace: 'sheet-test' }, args => ({ loader: 'js', contents:
        args.path === 'react-native' ? `export const Platform = { OS: 'ios' }; export const View = 'div';` :
        args.path.endsWith('TrackFormTabs') ? `export const trackTabItems = () => [];` :
        `import React from 'react'; export const AdaptivePresentationSheet = ({snapPoints}) => React.createElement('output', null, JSON.stringify(snapPoints));`,
      }));
    } }],
  });
  const module = { exports: {} };
  new Function('require', 'module', 'exports', result.outputFiles[0].text)(createRequire(import.meta.url), module, module.exports);
  const { TrackPresentation, Platform } = module.exports;
  for (const [platform, expected] of [['android', ['full']], ['ios', ['half', 'full']], ['web', ['half', 'full']]]) {
    Platform.OS = platform;
    assert.equal(renderToStaticMarkup(React.createElement(TrackPresentation)), `<output>${JSON.stringify(expected).replaceAll('"', '&quot;')}</output>`);
  }
});

// The media card and Music open the Tracking form in their own sheets, not through TrackPresentation.
test('media card and music tracking sheets follow the same height rule', async t => {
  const root = resolve(import.meta.dirname, '..');
  const dir = await mkdtemp(join(tmpdir(), 'track-sheets-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const outfile = join(dir, 'sheets.cjs');
  const stubs = {
    AdaptivePresentationSheet: `export const AdaptivePresentationSheet = props => { globalThis.trackSheet = props; return null; };
      export const renderBrowseSheet = () => null;`,
    MediaCard: `export const MediaCard = props => { globalThis.trackCard = props; return null; };`,
  };
  await build({
    stdin: { resolveDir: root, loader: 'jsx', contents: `
      export { default as React, act } from 'react';
      export { createRoot } from 'react-dom/client';
      export { Platform } from 'react-native';
      export { default as MediaCardSlot } from './expo/app/surfaces/MediaCardSlot';
      export { TrackingModal } from './expo/app/components/MusicParts';` },
    outfile, bundle: true, platform: 'node', format: 'cjs', logLevel: 'error', jsx: 'automatic',
    resolveExtensions: ['.jsx', '.web.js', '.js', '.mjs', '.web.jsx', '.ts', '.tsx'],
    alias: {
      react: join(root, 'node_modules/react'),
      'react-native': join(root, 'node_modules/react-native-web'),
      'expo-image': join(root, 'scripts/test-support/expoImageStub.mjs'),
      'react-native-svg': join(root, 'scripts/test-support/reactNativeSvgStub.mjs'),
    },
    define: { 'process.env.NODE_ENV': '"development"', __DEV__: 'false' },
    plugins: [{ name: 'sheet-stubs', setup(build) {
      build.onResolve({ filter: /\/(AdaptivePresentationSheet|MediaCard)$/ }, args =>
        ({ path: args.path.split('/').at(-1), namespace: 'sheet-stubs' }));
      build.onLoad({ filter: /.*/, namespace: 'sheet-stubs' }, args =>
        ({ loader: 'js', contents: stubs[args.path], resolveDir: root }));
    } }],
  });
  // Import before installing the DOM so react-native-web skips real stylesheets.
  const { React: Lib, act, createRoot, Platform, MediaCardSlot, TrackingModal } =
    (await import(pathToFileURL(outfile))).default;
  const doc = installFakeDom();
  const original = Platform.OS;
  const view = createRoot(doc.createElement('div'));
  t.after(async () => {
    await act(() => view.unmount());
    Platform.OS = original;
  });
  const items = [{ key: 'a', model: { title: 'A', identity: { mediaType: 'movie', source: 'tmdb', mediaId: '1' }, actions: {} } }];

  for (const [platform, expected] of [['android', ['full']], ['ios', undefined], ['web', undefined]]) {
    Platform.OS = platform;
    const tracking = expected || ['half', 'full'];
    await act(() => view.render(Lib.createElement(MediaCardSlot, { key: platform, items })));
    await act(() => globalThis.trackCard.onAction({ kind: 'modal', modal: 'track' }));
    assert.equal(globalThis.trackSheet.title, 'Tracking');
    assert.deepEqual(globalThis.trackSheet.snapPoints, tracking, platform);
    await act(() => globalThis.trackSheet.onClose());
    assert.deepEqual(globalThis.trackSheet.snapPoints, tracking, `${platform} while closing`);
    // Lists shares the sheet and keeps the default heights.
    await act(() => globalThis.trackCard.onAction({ kind: 'modal', modal: 'lists' }));
    assert.equal(globalThis.trackSheet.snapPoints, undefined, `${platform} lists`);

    await act(() => view.render(Lib.createElement(TrackingModal, { key: platform, open: true, title: 'Album' })));
    assert.deepEqual(globalThis.trackSheet.snapPoints, tracking, `${platform} music`);
  }
});

// iOS ignores the whole modifier when it is given an object, so a swipe closed sheets mid-save.
test('the iOS sheet turns off swipe to close with a plain boolean', async () => {
  const root = resolve(import.meta.dirname, '..');
  const names = ['Button', 'Host', 'NavigationStack', 'RNHostView', 'ScrollView', 'Toggle', 'Toolbar', 'ToolbarItem'];
  const stubs = {
    'react-native': `export const View = 'div';`,
    '@expo/ui': `export const BottomSheet = ({ modifiers }) => JSON.stringify(modifiers.filter(item => 'guard' in item));`,
    '@expo/ui/swift-ui': names.map(name => `export const ${name} = 'div';`).join(''),
    '@expo/ui/swift-ui/modifiers': `export const interactiveDismissDisabled = guard => ({ guard });
      export const ignoreSafeArea = () => ({}), disabled = ignoreSafeArea, toggleStyle = ignoreSafeArea;`,
    'expo-status-bar': `export const useVerticalBarEdgeIOS = () => null;`,
    '../data/useDevicePose': `export const useDevicePose = () => ({});`,
    '../../../frontend/ui/SheetCard': `export const NavigableSheetScrollView = 'div';`,
  };
  const result = await build({
    stdin: { contents: `export { SheetContainer } from './expo/app/components/SheetHost.ios.jsx';`, resolveDir: root, loader: 'jsx' },
    bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic',
    external: ['react', 'react/jsx-runtime'],
    plugins: [{ name: 'ios-host', setup(build) {
      build.onResolve({ filter: /.*/ }, args => (stubs[args.path] ? { path: args.path, namespace: 'ios-host' } : undefined));
      build.onLoad({ filter: /.*/, namespace: 'ios-host' }, args => ({ loader: 'js', contents: stubs[args.path] }));
    } }],
  });
  const module = { exports: {} };
  new Function('require', 'module', 'exports', result.outputFiles[0].text)(createRequire(import.meta.url), module, module.exports);
  const guard = props => renderToStaticMarkup(React.createElement(module.exports.SheetContainer, props)).replaceAll('&quot;', '"');
  assert.equal(guard({ stableDismissGuard: true, dismissGuarded: true }), '[{"guard":true}]');
  assert.equal(guard({ stableDismissGuard: true, dismissGuarded: false }), '[{"guard":false}]');
  assert.equal(guard({ dismissGuarded: true }), '[{"guard":true}]');
  assert.equal(guard({}), '[]');
});

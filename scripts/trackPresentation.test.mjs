import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import test from 'node:test';
import { build } from 'esbuild';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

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

import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');

test('Search saves the position before navigation and restores after rows fit', async () => {
  const doc = installFakeDom();
  const dir = await mkdtemp(join(tmpdir(), 'search-scroll-'));
  try {
    const outfile = join(dir, 'test.mjs');
    await build({ stdin: { contents: `export { default as React, act } from 'react';
      export { createRoot } from 'react-dom/client';
      export { default as SearchScreen } from '${root}/expo/app/screens/SearchScreen.jsx';`, resolveDir: root },
      outfile, bundle: true, format: 'esm', platform: 'node', jsx: 'automatic',
      nodePaths: [join(root, 'node_modules')],
      alias: { react: join(root, 'node_modules/react'), 'react-dom': join(root, 'node_modules/react-dom') },
      define: { 'process.env.NODE_ENV': '"development"' },
      plugins: [{ name: 'search-screen-test-owners', setup(builder) {
        builder.onResolve({ filter: /.*/ }, args => {
          if (args.importer.endsWith('/SearchScreen.jsx') && args.path !== 'react' && !args.path.startsWith('react/'))
            return { path: args.path, namespace: 'owners' };
        });
        builder.onLoad({ filter: /.*/, namespace: 'owners' }, args => ({ resolveDir: root, loader: 'js', contents: `
          import React from 'react';
          export const Text = () => null, Button = () => null, ManualEntryView = () => null;
          export const createSearchTransport = () => ({}), useManualEntryForm = () => ({}), renderSelectRowPicker = () => null, palette = {};
          export const SearchPageView = ({results}) => results;
          export const Screen = props => {
            globalThis.testScreen = props;
            React.useLayoutEffect(() => { props.scrollRef.current = { scrollTo: value => globalThis.testScroll.push(value.y) }; }, []);
            return props.children;
          };
          const Results = props => { globalThis.testResults = props; return null; };
          export default Results;
        ` }));
      }}] });
    const { React, act, createRoot, SearchScreen } = await import(pathToFileURL(outfile).href);
    globalThis.testScroll = [];
    const rootNode = createRoot(doc.createElement('div'));
    const calls = [];
    const props = { params: { query: 'film', mediaType: 'movie', scrollOffset: 500 },
      replaceParams: value => calls.push(['replace', value]), navigate: (...args) => calls.push(['navigate', ...args]) };
    await act(async () => rootNode.render(React.createElement(SearchScreen, props)));
    testScreen.onScrollLayout({ nativeEvent: { layout: { height: 400 } } });
    testScreen.onContentSizeChange(300, 600);
    assert.deepEqual(testScroll, [200]);
    testScreen.onContentSizeChange(300, 1000);
    assert.deepEqual(testScroll, [200, 500]);
    testScreen.onScroll({ nativeEvent: { contentOffset: { y: 500 } } });
    testResults.onOpenDetail({ id: 1 });
    assert.deepEqual(calls, [['replace', { scrollOffset: 500 }], ['navigate', 'Detail', { item: { id: 1 } }]]);
    testResults.onChangeFilters({ status: 'Completed' });
    assert.deepEqual(calls.at(-1), ['replace', { filters: { status: 'Completed' }, scrollOffset: 0 }]);
    await act(async () => rootNode.render(React.createElement(SearchScreen, { ...props, params: { query: 'other' } })));
    assert.equal(testScroll.at(-1), 0);
    await act(async () => rootNode.unmount());
  } finally { await rm(dir, { recursive: true, force: true }); }
});

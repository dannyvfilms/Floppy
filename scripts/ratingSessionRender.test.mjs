// Rapid Rating draws in every mode: a plain scale, a custom scale, comparing,
// and the end of the queue. Renders the real shared RatingSession to markup.
import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');
const support = join(root, 'scripts', 'test-support');

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'rating-session-'));
  const entry = join(dir, 'entry.jsx');
  const from = path => JSON.stringify(join(root, path));
  await writeFile(entry, `
    export { createElement } from 'react';
    export { createRoot } from 'react-dom/client';
    export { useRatingSession } from ${from('frontend/pages/useRatingSession.js')};
    export { renderToStaticMarkup } from 'react-dom/server';
    export { RatingSession } from ${from('frontend/ui/RatingSession.jsx')};
    export { ShellBackContext } from ${from('frontend/ui/PageBack.jsx')};
    export { claimBack, runClaimedBack } from ${from('expo/app/surfaces/shellContext.js')};
    export { RatingSpread } from ${from('frontend/ui/RatingSpread.jsx')};
    export { RatingStarIcon } from ${from('frontend/ui/RatingStarIcon.native.jsx')};
  `);
  const outfile = join(dir, 'out.mjs');
  await build({
    entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')],
    resolveExtensions: ['.native.jsx', '.native.js', '.jsx', '.js', '.mjs'],
    alias: {
      'react-native': join(support, 'reactNativeStub.mjs'),
      'react-native-svg': join(support, 'reactNativeSvgStub.mjs'),
      'expo-image': join(support, 'expoImageStub.mjs'),
      '@react-native-masked-view/masked-view': join(support, 'maskedViewStub.mjs'),
    },
    banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
    define: { 'process.env.NODE_ENV': '"test"' }, logLevel: 'silent',
  });
  const module = await import(pathToFileURL(outfile));
  await rm(dir, { recursive: true, force: true });
  return module;
}

installFakeDom();
const ui = await load();
const palette = { text: '#111', textMuted: '#555', textSecondary: '#444', surface: '#fff', surfaceMuted: '#ddd', surfaceStrong: '#ccc', border: '#bbb', danger: '#c00', accent: '#44f', accentText: '#fff' };
const row = { id: 'movie:1', title: 'Arrival', subtitle: '', year: 2016, genres: ['Drama'], score: null, criteria: null };
const base = {
  row, scale: { max: 10, custom: null }, index: 0, total: 3, status: 'rating', draft: { score: '' }, score: null,
  mode: 'direct', failures: [], similar: { rows: [], status: 'idle' }, compare: { status: 'idle', seen: [], anchor: null },
  canUndo: false, rated: 0, kept: 0, skipped: 0,
};
const render = state => ui.renderToStaticMarkup(ui.createElement(ui.RatingSession, {
  state: { ...base, ...state }, palette, renderStar: ui.RatingStarIcon,
}));

test('a plain scale draws a star for every point', () => {
  const html = render({});
  assert.match(html, /Arrival/);
  assert.match(html, /1 of 3/);
  assert.equal(html.split('★').length > 10, true);
});

test('a custom scale draws every criterion', () => {
  const criteria = ['Story', 'Craft'].map((name, index) => ({ id: index + 1, name, min: 1, max: 10, weight: 1 }));
  const html = render({ scale: { max: 10, custom: { id: 1, name: 'My Scale', criteria } }, draft: { criterion_1: 8, criterion_2: '', score: '' }, score: 8 });
  assert.match(html, /Story/);
  assert.match(html, /Craft/);
});

const dune = { ...row, id: 'movie:2', item_id: 2, title: 'Dune', score: 7 };
const heat = { ...row, id: 'movie:3', item_id: 3, title: 'Heat', score: 8 };

const compared = (...answers) => ({ seen: [], asked: answers.length, middle: 7, answers: answers.map(([value, title]) => ({ value, title })) });

test('comparing shows both titles, an answer for each, and the rating to correct', () => {
  const html = render({ mode: 'compare', compare: { ...compared(), status: 'asking', anchor: dune } });
  assert.match(html, /Which did you like more\?/);
  assert.match(html, /This one: Arrival/);
  assert.match(html, /That one: Dune/);
  // Each poster is one button, with none inside it. The stars are on the same screen.
  assert.doesNotMatch(html, /<button aria-label="Arrival"/);
  assert.match(html, /Not rated/);
  assert.match(html, /Confirm/);
  assert.doesNotMatch(html, /Low confidence/);
});

test('one tie keeps asking, says how sure it is, and shows the rating so far', () => {
  const html = render({ mode: 'compare', score: 7, draft: { score: 7 }, similar: { status: 'ready', rows: [dune], score: 7 },
    compare: { ...compared(['same', dune]), status: 'asking', anchor: heat } });
  assert.match(html, /Which did you like more\?/);
  assert.match(html, /Low confidence/);
  assert.match(html, /7 \/ 10/);
  assert.match(html, /You also rated around 7/);
  assert.match(html, /Confirm/);
});

test('the selected poster is marked only while its pair is still loading', () => {
  const compare = { ...compared(['more', dune]), anchor: dune };
  assert.match(render({ mode: 'compare', compare: { ...compare, status: 'loading' } }), /Selected: Arrival/);
  assert.doesNotMatch(render({ mode: 'compare', compare: { ...compare, status: 'asking', anchor: heat } }), /Selected: Arrival/);
});

test('a finished comparison places the title between its neighbours and waits for Confirm', () => {
  const html = render({ mode: 'compare', score: 7.5, draft: { score: 7.5 },
    compare: { ...compared(['more', dune], ['less', heat]), status: 'done', anchor: null } });
  assert.match(html, /That puts Arrival at 7\.5/);
  assert.match(html, /more than Dune and less than Heat/);
  assert.match(html, /confidence after 2 answers/);
  assert.match(html, /Confirm/);
  assert.doesNotMatch(html, /Adjust/);
});

test('with nothing to compare against it offers to rate directly', () => {
  assert.match(render({ mode: 'compare', compare: { status: 'none', seen: [], anchor: null } }), /Rate it directly/);
});

test('the end of the queue says what was done, and an unsaved rating is named', () => {
  const html = render({ row: null, status: 'done', rated: 2, skipped: 1, failures: [{ row }] });
  assert.match(html, /You rated 2 titles, skipped 1\./);
  assert.match(html, /Your rating for Arrival was not saved\./);
});

test('an agreement chart names both sides at your most common rating', () => {
  const spread = (...entries) => Array.from({ length: 11 }, (_, index) => entries.find(([at]) => at === index)?.[1] || 0);
  const html = ui.renderToStaticMarkup(ui.createElement(ui.RatingSpread, {
    title: 'Movies', palette, scale: { max: 5 },
    bright: { label: 'You', counts: spread([8, 5], [6, 1]) }, faded: { label: 'Audiences', counts: spread([8, 2], [7, 4]) },
  }));
  assert.match(html, /4 \/ 5</);
  assert.match(html, /Your most common rating\./);
  assert.match(html, />You</);
  assert.match(html, />Audiences</);
  assert.match(html, /6 titles/);
});

test('a chart of everything finished counts each side and draws shares of them', () => {
  const spread = (...entries) => Array.from({ length: 11 }, (_, index) => entries.find(([at]) => at === index)?.[1] || 0);
  const html = ui.renderToStaticMarkup(ui.createElement(ui.RatingSpread, {
    title: 'Against audiences', palette, scale: { max: 10 }, shares: true, headline: '3% higher', sentence: 'x',
    bright: { label: 'You', counts: spread([8, 1], [6, 1]) }, faded: { label: 'Audiences', counts: spread([8, 30], [7, 10]) },
  }));
  assert.match(html, /You \(2\)/);
  assert.match(html, /Audiences \(40\)/);
  assert.doesNotMatch(html, /2 titles/);
});

test('Back is drawn once: hidden where the device rail shows it', () => {
  const inShell = shown => ui.renderToStaticMarkup(ui.createElement(ui.ShellBackContext.Provider, { value: { shown, claim: () => () => {} } },
    ui.createElement(ui.RatingSession, { state: base, palette, renderStar: ui.RatingStarIcon })));
  assert.match(render({}), /"Back"/);
  assert.match(inShell(false), /"Back"/);
  assert.doesNotMatch(inShell(true), /"Back"/);
  assert.match(inShell(true), /1 of 3/);
});

test('the shell Back leaves the step before the page', () => {
  const left = [];
  assert.equal(ui.runClaimedBack(), false);
  const release = ui.claimBack(() => left.push('step'));
  assert.equal(ui.runClaimedBack(), true);
  release();
  assert.equal(ui.runClaimedBack(), false);
  assert.deepEqual(left, ['step']);
});

test('a rating picked while the next title loads is not overwritten by later answers', async () => {
  const waiting = [];
  const request = (path, options) => (options?.query?.compare
    ? new Promise(resolve => waiting.push(resolve)) : Promise.resolve({ results: [] }));
  const session = { scale: { max: 10, enabled: true }, query: {}, mode: 'compare', index: 0, total: 1, hasMore: false,
    rows: [{ ...row, kind: 'movie', media_type: 'movie', item_id: 1 }] };
  let state;
  function Probe() { state = ui.useRatingSession({ request, session, onEnd: () => {} }); return null; }
  const rootNode = ui.createRoot(document.createElement('div'));
  // Not React's `act`: in a bundle it leaves message ports open, and the test never exits.
  const step = async run => { run(); await new Promise(resolve => setTimeout(resolve, 50)); };
  const offer = title => step(() => waiting.shift()({ results: [title], middle: 7 }));

  await step(() => rootNode.render(ui.createElement(Probe)));
  await offer(dune);
  await step(() => state.answer('more'));
  await step(() => state.change({ score: 9 }));
  await offer(heat);
  assert.equal(state.score, 9);
  await step(() => state.answer('less'));
  assert.equal(state.score, 9);
  await step(() => rootNode.unmount());
});

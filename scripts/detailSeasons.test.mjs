import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test, { after } from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';
import { detailEndpoint, identityFromDetailItem } from '../expo/app/surfaces/detailIdentity.mjs';

const root = resolve(import.meta.dirname, '..');

async function loadRenderer() {
  const dir = await mkdtemp(join(tmpdir(), 'detail-seasons-'));
  after(() => rm(dir, { recursive: true, force: true }));
  const outfile = join(dir, 'detail.cjs');
  await build({
    stdin: { resolveDir: root, contents: `
      export { default as React, act } from 'react';
      export { createRoot } from 'react-dom/client';
      export { renderToStaticMarkup } from 'react-dom/server';
      export { ListsAction } from './expo/app/surfaces/MediaCardSlot';
      export { ListForm } from './frontend/ui/ListFormView';
      export { ListInformationModal } from './frontend/ui/ListInformation';
      export { CollectionCopyDialog } from './frontend/ui/CollectionCopies';
      export { ProgressDialog } from './frontend/ui/ProgressDialog';
      export { ListDestinationRows } from './frontend/ui/ListsFormView';
      export { useDiscoverSurface } from './expo/app/surfaces/DiscoverSlot';
      export { ExpandableRow } from './frontend/ui/GroupedRows';
      export { DetailView } from './frontend/pages/DetailView';
      export { setActiveAuthSession } from './expo/app/data/authSession';
      export { loadCollectionEntries } from './expo/app/data/detailTransport';
      export { loadDetailModel } from './expo/app/surfaces/DetailSlot';
      export { featureIdentity, useDetailFeatures } from './expo/app/surfaces/DetailFeatures';
    ` },
    outfile, bundle: true, platform: 'node', format: 'cjs', logLevel: 'error',
    resolveExtensions: ['.jsx', '.web.js', '.js', '.mjs', '.web.jsx', '.ts', '.tsx'],
    alias: {
      react: join(root, 'node_modules/react'),
      'react-native': join(root, 'node_modules/react-native-web'),
      'expo-image': join(root, 'scripts/test-support/expoImageStub.mjs'),
      'react-native-svg': join(root, 'scripts/test-support/reactNativeSvgStub.mjs'),
    },
    define: { 'process.env.NODE_ENV': '"development"', __DEV__: 'false' },
  });
  return (await import(pathToFileURL(outfile))).default;
}

const {
  React, act, createRoot, renderToStaticMarkup, DetailView, ExpandableRow, setActiveAuthSession,
  ListsAction, ListDestinationRows, useDiscoverSurface, ListForm, ListInformationModal, CollectionCopyDialog, ProgressDialog,
  loadDetailModel, featureIdentity, useDetailFeatures, loadCollectionEntries,
} = await loadRenderer();

test('a grouped anime permanent address renders its season card in Expo', async () => {
  const seasons = [{ key: 'season-1', number: 1 }];
  function SeasonRail({ model }) {
    return useDetailFeatures({ model, dataReady: true, ready: true, shelfWidth: 120 }).childSlots.seasons;
  }
  for (const [mediaType, children, expected] of [
    ['anime', { grouped_anime: true, seasons }, true],
    ['anime', { grouped_anime: true, seasons: [] }, true],
    ['anime', { grouped_anime: false, seasons }, false],
    ['anime', { seasons }, true],
    ['anime', { seasons: [] }, false],
    ['tv', { seasons }, true],
    ['season', { seasons }, false],
  ]) {
    const kind = mediaType === 'season' ? 'season' : 'show';
    const href = `/floppy/${kind}/629e2006-1980-4c16-a750-d775a3fdb398/`;
    const detail = { identity: { media_type: mediaType, source: 'tmdb', media_id: '42' }, children };
    const model = await loadDetailModel({ href }, { request: async path => path === `/api/v1${href}` ? detail : {} });
    assert.equal(model.usesSeasons, expected);
    const markup = renderToStaticMarkup(React.createElement(SeasonRail, { model }));
    assert.equal(markup.includes('>Season 1<'), expected && children.seasons.length > 0);
  }
});

test('a failed season episode request keeps the saved episode and retry visible', async t => {
  const doc = installFakeDom();
  const root = createRoot(doc.createElement('div'));
  t.after(async () => { await act(() => root.unmount()); setActiveAuthSession(null); });
  const seasonId = '629e2006-1980-4c16-a750-d775a3fdb398';
  const episodeId = '1afbe973-e208-4b2b-8eac-eaacedc42514';
  const href = `/floppy/season/${seasonId}/`;
  const tvHref = '/floppy/season/23e5dd76-33e1-4a92-9800-4cfa6fef39d0/';
  const entry = { key: 'episode-1', number: 1, title: 'Stored transmission',
    identity: { floppy_kind: 'episode', floppy_id: episodeId } };
  let episodeRequests = 0;
  setActiveAuthSession({ request: async path => {
    if (path === `/api/v1${href}` || path === `/api/v1${tvHref}`) return {
      identity: { media_type: 'season', parent_media_type: path.endsWith(href) ? 'anime' : 'tv', source: 'tmdb', media_id: '42', season_number: 1 },
      children: { kind: 'episode', episodes: [entry], next_page: 2, next_label: 'More saved episodes' },
    };
    if (path.includes('/episodes/?')) {
      episodeRequests++;
      if (path.includes('library_media_type=anime')) throw new Error('Episode provider unavailable');
      return { results: [{ item: { title: 'TV provider episode', season_number: 1, episode_number: 1 } }], pagination: { total: 2 } };
    }
    return {};
  } });
  const model = await loadDetailModel({ href });
  let features;
  function Season({ model }) {
    features = useDetailFeatures({ model, dataReady: true, ready: true, shelfWidth: 120 });
    return null;
  }
  await act(async () => root.render(React.createElement(Season, { model })));
  assert.equal(episodeRequests, 1);
  const markup = renderToStaticMarkup(React.createElement(DetailView, {
    model: { ...model, children: features.replacesChildren ? null : model.children }, part: 'sections',
    childSlots: features.childSlots, noticeSlot: features.noticeSlot, onLoadMore() {},
  }));
  assert.match(markup, /Episode provider unavailable/);
  assert.match(markup, /Try again/);
  assert.ok(markup.includes('Stored transmission'), 'the saved episode stays visible');
  assert.match(markup, /More saved episodes/);
  assert.equal(detailEndpoint(identityFromDetailItem(model.children.episodes[0])), `/api/v1/floppy/episode/${episodeId}/`);
  const tvModel = await loadDetailModel({ href: tvHref });
  await act(async () => root.render(React.createElement(Season, { model: tvModel })));
  const tvEpisodes = renderToStaticMarkup(features.childSlots.episodes);
  assert.equal(episodeRequests, 2);
  assert.match(tvEpisodes, /TV provider episode/);
  assert.match(tvEpisodes, /1 more episodes/);
  await act(async () => root.render(React.createElement(Season, { model })));
  assert.equal(features.replacesChildren, false);
});

test('season and episode collection requests retain the library from the detail response', async t => {
  const paths = [];
  setActiveAuthSession({ request: async path => { paths.push(path); return {}; } });
  t.after(() => setActiveAuthSession(null));
  for (const parent of ['anime', 'tv']) {
    for (const child of ['season', 'episode']) {
      const identity = featureIdentity({ identity: { media_type: child, parent_media_type: parent, source: 'tmdb',
        media_id: '42', season_number: 1, episode_number: child === 'episode' ? 2 : null } });
      await loadCollectionEntries(identity);
    }
  }
  await loadCollectionEntries({ mediaType: 'anime', libraryMediaType: 'anime', source: 'tmdb', mediaId: '42' });
  assert.deepEqual(paths, [
    '/api/v1/media/tv/tmdb/42/1/collection/entries/?library_media_type=anime',
    '/api/v1/media/tv/tmdb/42/1/2/collection/entries/?library_media_type=anime',
    '/api/v1/media/tv/tmdb/42/1/collection/entries/',
    '/api/v1/media/tv/tmdb/42/1/2/collection/entries/',
    '/api/v1/media/anime/tmdb/42/collection/entries/',
  ]);
});

test('detail breakdown exposes one collapsed toggle with or without a separate action', () => {
  for (const action of [null, React.createElement('button', null, 'Save')]) {
    const markup = renderToStaticMarkup(React.createElement(ExpandableRow, {
      label: 'Genres', items: [{ key: 'drama', label: 'Drama' }], action,
    }));
    assert.equal(markup.match(/aria-expanded="false"/g)?.length, 1);
    assert.match(markup, /aria-label="Genres, expand"/);
    assert.doesNotMatch(markup, />Drama</);
  }
});

test('list destinations keep failed saves retryable and lock all rows during a save', () => {
  const lists = [{ id: 1, name: 'A', itemsCount: 1 }, { id: 2, name: 'B', itemsCount: 2 }];
  const render = props => renderToStaticMarkup(React.createElement(ListDestinationRows, {
    lists, onChoose() {}, onRetry() {}, ...props,
  }));
  assert.match(render({ loading: true }), /Loading lists/);
  assert.match(render({ lists: [] }), /no lists/);
  assert.match(render({ lists: [], error: 'Offline' }), /Retry/);
  const failed = render({ error: 'Save failed' });
  assert.match(failed, /Save failed/);
  assert.match(failed, /Add to A/);
  assert.match(failed, />1 item</);
  const saving = render({ savingId: 1 });
  assert.match(saving, /Adding to A/);
  assert.equal(saving.match(/aria-disabled="true"/g)?.length, 2);
});

test('a late Discover load or save cannot replace a reopened list picker', async t => {
  const doc = installFakeDom();
  const root = createRoot(doc.createElement('div'));
  const requests = [];
  setActiveAuthSession({ user: { username: 'viewer' }, request: (path, options) =>
    path.includes('/lists/') ? new Promise(resolve => requests.push({ path, options, resolve })) : Promise.resolve({}) });
  t.after(async () => { await act(async () => root.unmount()); setActiveAuthSession(null); });
  const transport = { mode: 'server', loadRows: async () => ({}), loadHidden: async () => [] };
  let surface;
  function Probe() {
    surface = useDiscoverSurface({ transport });
    return null;
  }
  await act(async () => root.render(React.createElement(Probe)));
  const open = title => act(async () => surface.onAction({
    title, identity: { media_type: 'movie', source: 'tmdb', media_id: '42' },
  }, { action: 'lists' }));
  const picker = () => surface.children.props;
  await open('First');
  await act(async () => picker().onClose());
  await open('Second');
  await act(async () => requests[0].resolve([]));
  assert.equal(picker().picker.loading, true);
  await act(async () => requests[1].resolve([{ id: 1, name: 'Films', owner: { username: 'viewer' } }]));
  assert.equal(picker().picker.lists.length, 1);
  await act(async () => picker().onChoose(picker().picker.lists[0]));
  assert.equal(requests[2].options.method, 'PUT');
  await act(async () => picker().onClose());
  await open('Third');
  await act(async () => requests[2].resolve({}));
  assert.equal(picker().picker.title, 'Third');
});

test('browse sheets keep their content and dismissal with exactly one host', () => {
  const onClose = () => {};
  for (const [component, props, title, editor, content] of [
    [ListForm, { mode: 'edit', list: { name: 'Films' } }, 'Edit List', true, 'Films'],
    [ListForm, {}, 'Create New List', true, 'Visibility'],
    [ListInformationModal, { open: true, itemsCount: 7 }, 'List Information', false, 'Total items'],
    [CollectionCopyDialog, { visible: true, item: { title: 'Pilot' } }, 'Collection Entry', true, 'Pilot'],
    [ProgressDialog, { title: 'Pilot', model: { runKey: 'a' }, onCancelRewatch() {} }, 'Pilot', false, 'Cancel rewatch'],
  ]) {
    let calls = 0;
    const renderSheet = sheet => {
      calls += 1;
      assert.equal(sheet.open, true);
      assert.equal(sheet.title, title);
      assert.equal(sheet.onClose, onClose);
      assert.equal(Boolean(sheet.editor), editor);
      return sheet.children;
    };
    const markup = renderToStaticMarkup(React.createElement(component, { palette: {}, onClose, renderSheet, ...props }));
    assert.equal(calls, 1);
    assert.ok(markup.includes(content), title);
    assert.doesNotMatch(markup, /role="dialog"/);
  }
});

test('list membership filters a person and ignores a previous title response', async t => {
  const doc = installFakeDom();
  const root = createRoot(doc.createElement('div'));
  const deferred = [];
  const calls = [];
  const lists = [
    { id: 1, name: 'Weekend', owner: { username: 'me' }, tags: ['Family'] },
    { id: 2, name: 'Classics', owner: { username: 'me' }, tags: ['Cinema'] },
  ];
  setActiveAuthSession({ user: { username: 'me' }, request: async (path, options) => {
    calls.push([path, options.method]);
    if (path === '/api/v1/lists/') return { results: lists };
    if (options.method === 'GET') return new Promise(resolve => deferred.push(resolve));
    return null;
  } });
  t.after(async () => { await act(async () => root.unmount()); setActiveAuthSession(null); });
  let form;
  function Probe({ media }) {
    form = ListsAction({ action: { media }, onClose() {} });
    return null;
  }
  const show = media => act(async () => root.render(React.createElement(Probe, { key: media.kind, media })));
  await show({ kind: 'media', mediaType: 'movie', source: 'tmdb', mediaId: '5' });
  await show({ kind: 'person', source: 'tmdb', personId: '7' });
  await act(async () => deferred[1]({ results: [{ list_id: 1 }] }));
  await act(async () => deferred[0]({ results: [] }));
  assert.equal(form.props.membership['1'], true);
  await act(async () => form.props.onTagChange('Cinema'));
  const html = renderToStaticMarkup(React.cloneElement(form, { renderSelectPicker: () => null }));
  assert.match(html, /Classics/);
  assert.doesNotMatch(html, /Weekend/);
  assert.match(html, /Add person to Classics/);
  await act(async () => form.props.onToggle(form.props.model.lists[1]));
  assert.deepEqual(calls.at(-1), ['/api/v1/people/tmdb/7/lists/2/', 'PUT']);
  assert.equal(form.props.membership['2'], true);
});

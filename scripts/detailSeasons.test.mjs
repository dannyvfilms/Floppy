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
      export { DropdownItem } from './frontend/ui/DropdownMenu';
      export { EditorActions } from './frontend/ui/MediaCardFormControls';
      export { PodcastEpisodeManager } from './frontend/ui/PodcastEpisodeManager';
      export { TrackTimeSteppers } from './frontend/ui/trackDatePanels';
      export { TrackingModal } from './expo/app/components/MusicParts';
      export * as musicAdapters from './expo/app/components/MusicParts';
      export * as musicPages from './frontend/ui/MusicParts';
      export { TrackForm } from './frontend/ui/TrackForm';
      export { RatingCriteriaSheet } from './frontend/ui/RatingCriteriaSheet';
      export { RatingScaleEditor } from './frontend/ui/RatingScaleEditor';
      export { default as MusicScreen } from './expo/app/screens/MusicScreen';
      export { ListForm } from './frontend/ui/ListFormView';
      export { ListInformationModal } from './frontend/ui/ListInformation';
      export { CollectionCopyDialog } from './frontend/ui/CollectionCopies';
      export { ProgressDialog } from './frontend/ui/ProgressDialog';
      export { Dialog } from './frontend/ui/controls/Dialog';
      export { ListDestinationRows } from './frontend/ui/ListsFormView';
      export { useDiscoverSurface } from './expo/app/surfaces/DiscoverSlot';
      export { Button as NativeButton } from './frontend/ui/Button.native.jsx';
      export { Button as WebButton } from './frontend/ui/Button.web.jsx';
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
  React, act, createRoot, renderToStaticMarkup, NativeButton, WebButton, DetailView, ExpandableRow, setActiveAuthSession,
  DropdownItem, EditorActions, PodcastEpisodeManager, TrackTimeSteppers, TrackingModal, TrackForm, musicAdapters, musicPages,
  MusicScreen, RatingCriteriaSheet, RatingScaleEditor, ListDestinationRows, useDiscoverSurface, ListForm, ListInformationModal, CollectionCopyDialog, ProgressDialog, Dialog,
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

test('pending commands suppress activation and preserve their name across both Button adapters', () => {
  const onPress = () => {};
  const props = { label: 'Save preferences', busy: true, disabled: false, onPress };
  const native = NativeButton(props);
  const target = native.type(native.props).props;
  assert.equal(target.disabled, true);
  assert.equal(target.onPress, undefined);
  assert.equal(target.accessibilityLabel, props.label);
  assert.deepEqual(target.accessibilityState, { disabled: true, busy: true });
  assert.equal(native.type({ ...native.props, busy: false }).props.onPress, onPress);
  assert.equal(native.type({ ...native.props, busy: false, disabled: true }).props.onPress, undefined);

  const web = WebButton({ ...props, type: 'submit', attrs: {disabled:false, onClick:onPress} });
  assert.equal(web.props.disabled, true);
  assert.equal(web.props.onClick, undefined);
  assert.equal(web.props['aria-label'], props.label);
  assert.equal(web.props['aria-busy'], true);
  const link = WebButton({ ...props, href:'/next', accessibilityLabel:'Next step' });
  assert.equal(link.props.href, undefined);
  assert.equal(link.props['aria-label'], 'Next step');
  assert.equal(link.props['aria-disabled'], 'true');
  assert.equal(link.props.onClick, undefined);
  const enabled = WebButton({ ...props, busy:false, type:'submit' });
  assert.equal(enabled.props.type, 'submit');
  assert.equal(enabled.props.onClick, onPress);
  assert.equal(WebButton({ ...props, href:'/next', busy:false }).props.href, '/next');
});

test('browse sheets keep their content and dismissal with exactly one host', () => {
  const onClose = () => {};
  for (const [component, props, title, editor, content] of [
    [ListForm, { mode: 'edit', list: { name: 'Films' } }, 'Edit List', true, 'Films'],
    [ListForm, {}, 'Create New List', true, 'Visibility'],
    [ListInformationModal, { open: true, itemsCount: 7 }, 'List Information', false, 'Total items'],
    [CollectionCopyDialog, { visible: true, item: { title: 'Pilot' } }, 'Pilot', true, 'No owned copies recorded.'],
    [ProgressDialog, { title: 'Pilot', model: { runKey: 'a' }, onCancelRewatch() {} }, 'Pilot', false, 'Cancel rewatch'],
  ]) {
    let calls = 0;
    const renderSheet = sheet => {
      calls += 1;
      assert.equal(sheet.open, true);
      assert.equal(sheet.title, title);
      // Editors route host dismissal through their guarded request handler;
      // read-only sheets pass the consumer close straight through.
      assert.equal(typeof sheet.onClose, 'function');
      if (editor) assert.equal(typeof sheet.onRequestClose, 'function');
      assert.equal(Boolean(sheet.editor), editor);
      return sheet.children;
    };
    const markup = renderToStaticMarkup(React.createElement(component, { palette: {}, onClose, renderSheet, ...props }));
    assert.equal(calls, 1);
    assert.ok(markup.includes(content), title);
    assert.doesNotMatch(markup, /role="dialog"/);
  }
});

test('list editor groups the public URL, tags and members behind one primary action', () => {
  const onClose = () => {};
  let captured;
  const renderSheet = sheet => { captured = sheet; return sheet.children; };
  const edit = renderToStaticMarkup(React.createElement(ListForm, {
    mode: 'edit', renderSheet, onClose, canDelete: true, onSubmit() {}, onDelete() {},
    tagSuggestions: ['rainy day'],
    collaboratorSuggestions: [{ id: 'priya', name: 'Priya' }],
    list: {
      name: 'Weekend picks', visibility: 'public', publicSlug: 'weekend-picks',
      urlPrefix: '/lists/', tags: ['film'],
      members: [
        { id: 'sam', name: 'Sam', handle: '@sam', role: 'owner' },
        { id: 'mina', name: 'Mina', handle: '@mina', role: 'collaborator' },
        { id: 'joao', name: 'Joao', handle: '@joao', role: 'viewer' },
      ],
    },
  }));
  assert.match(edit, /Custom URL/);
  assert.match(edit, /Current URL: \/lists\/weekend-picks/);
  assert.match(edit, /List Tags/);
  assert.match(edit, /\+ rainy day/);
  assert.match(edit, /Collaborators[\s\S]*Mina[\s\S]*Collaborator/);
  assert.match(edit, /Shared with \(view only\)[\s\S]*Joao[\s\S]*Viewer/);
  assert.match(edit, /\+ Priya/);
  // The sheet toolbar carries the one primary action and the guarded
  // Cancel; the body itself has no competing submit bar.
  assert.equal(captured.primaryAction.label, 'Save');
  assert.equal(captured.primaryAction.pendingLabel, 'Saving…');
  assert.equal(captured.cancelLabel, 'Cancel');
  assert.equal(captured.dismissGuarded, false);
  assert.equal(typeof captured.onRequestClose, 'function');
  assert.doesNotMatch(edit, /<button[^>]*>\s*Save/);
  assert.match(edit, />Delete</);
  // Deletion needs its confirmation step; no inline confirm is armed yet.
  assert.doesNotMatch(edit, /Delete this list\?/);
  assert.doesNotMatch(edit, /Delete list/);

  const create = renderToStaticMarkup(React.createElement(ListForm, {
    renderSheet, onClose, onSubmit() {},
    list: { name: 'New', visibility: 'private' },
  }));
  assert.doesNotMatch(create, /Custom URL/);
  assert.doesNotMatch(create, />Delete</);
  assert.equal(captured.primaryAction.label, 'Create List');
});

test('progress fallback uses the shared Dialog host with the cancel action in its footer', () => {
  const element = ProgressDialog({
    visible: true, title: 'Pilot', model: { runKey: 'a', summary: { total: 1, watched: 0, percent: 0 }, seasons: [] },
    onClose() {}, onCancelRewatch() {},
  });
  assert.equal(element.type, Dialog);
  assert.equal(element.props.title, 'Pilot');
  assert.equal(element.props.actions[0].props.label, 'Cancel rewatch');
  assert.equal(element.props.actions[0].props.tone, 'ghost-danger');
});

test('rating editors use the canonical sheet toolbar contract', () => {
  const scale = { id: 2, name: 'Film score', tiers: 1,
    criteria: [{ id: 1, name: 'Story', min: 0, max: 10, weight: 1 }] };
  const calls = [];
  let sheet;
  const props = { open: true, palette: {}, onClose: () => calls.push('done'), onCancel: () => calls.push('cancel'),
    renderSheet: presentation => { sheet = presentation; return presentation.children; } };
  const body = renderToStaticMarkup(React.createElement(RatingCriteriaSheet, { ...props, scale, values: {} }));
  assert.match(body, /Story/);
  // The #2439 editor toolbar contract, not a local footer presentation: the
  // host carries Cancel + the one primary action and owns dismissal gating.
  assert.equal(sheet.editor, true);
  assert.equal(sheet.title, 'Rating');
  assert.equal(sheet.subtitle, scale.name);
  assert.equal(sheet.cancelLabel, 'Cancel');
  assert.equal(sheet.primaryAction.label, 'Done');
  assert.equal(sheet.dismissGuarded, false);
  assert.equal(typeof sheet.onRequestClose, 'function');
  sheet.onRequestClose();
  assert.deepEqual(calls, ['cancel'], 'a clean dismissal restores through onCancel');
  sheet.primaryAction.onPress();
  assert.deepEqual(calls, ['cancel', 'done']);
  sheet.onRequestClose();
  assert.deepEqual(calls, ['cancel', 'done'], 'a dismissal after Done must not restore again');

  const editor = renderToStaticMarkup(React.createElement(RatingScaleEditor, {
    ...props, draft: scale, onDelete: () => {}, busy: true,
  }));
  assert.match(editor, /Delete Rating Scale/);
  assert.equal(sheet.editor, true);
  assert.equal(sheet.primaryAction.label, 'Save');
  assert.equal(sheet.primaryAction.pendingLabel, 'Saving…');
  assert.equal(sheet.primaryAction.busy, true);
  assert.equal(sheet.dismissGuarded, true, 'a pending save guards dismissal');
});

test('shared music details have no competing Expo page exports', () => {
  for (const name of ['ArtistPage','AlbumPage','TrackPage','ShowPage']) {
    assert.equal(typeof musicPages[name], 'function');
    assert.equal(Object.hasOwn(musicAdapters, name), false);
  }
});

test('a delayed album response cannot reopen or overwrite a release picker', async t => {
  const doc = installFakeDom();
  const root = createRoot(doc.createElement('div'));
  t.after(async () => act(async () => root.unmount()));
  const requests = [];
  const transport = {
    mode: 'server',
    loadAlbum: async () => ({ id: 5, title: 'Orbit', musicbrainz_release_group_id: 'group' }),
    loadAlbumTracks: async () => ({ results: [] }),
    loadReleases: () => new Promise(resolve => requests.push(resolve)),
  };
  let album;
  let picker;
  function Probe() {
    const screen = MusicScreen({ params: { albumId: 5 }, transport });
    function inspect(element) {
      if (!React.isValidElement(element)) return;
      if (element.props.onChooseRelease) {
        assert.equal(element.type, musicPages.AlbumPage);
        album = element.props;
      }
      if (element.props.state?.releases) picker = element.props;
      React.Children.forEach(element.props.children, inspect);
    }
    inspect(screen);
    return null;
  }
  await act(async () => root.render(React.createElement(Probe)));
  const open = () => act(async () => { void album.onChooseRelease(); });
  await open();
  await act(async () => picker.onClose());
  await act(async () => requests[0]({ results: [] }));
  assert.equal(picker.open, false);
  await open();
  await act(async () => picker.onClose());
  await open();
  await act(async () => requests[1]({ results: [] }));
  assert.equal(picker.state.loading, true);
  await act(async () => requests[2]({ results: [{ release_id: 'current', title: 'Deluxe' }] }));
  assert.equal(picker.state.releases[0].id, 'current');
});

test('music contributes a field model to Tracking, including null and decimal scores', () => {
  const doc = installFakeDom();
  const root = createRoot(doc.createElement('div'));
  let form;
  const saves = [];
  function Probe() {
    const sheet = TrackingModal({ open: true, status: 'Planning', score: 8, notes: 'notes', onSave: draft => saves.push(draft) });
    // Framed like the main Tracking sheet: a padded body around the shared form.
    form = React.Children.toArray(sheet.props.children.props.children).find(child => child.type === TrackForm);
    return null;
  }
  try {
    act(() => root.render(React.createElement(Probe)));
    assert.equal(form.type, TrackForm);
    assert.equal(form.props.grouped, true);
    assert.deepEqual(form.props.model.fields.map(field => field.name), ['status', 'score', 'notes']);
    assert.equal(form.props.model.fields[0].options.length, 5);
    for (const score of ['', '7.5', 0]) form.props.onSubmit({ ...form.props.values, score });
    assert.deepEqual(saves.map(v => v.score), [null, 7.5, 0]);
  } finally {
    act(() => root.unmount());
  }
});

test('management keeps primary editing and the visible menu separate from deletion', () => {
  const body = renderToStaticMarkup(React.createElement(PodcastEpisodeManager, {
    open: true, status: 'ready', episodes: [{ id: 1, title: 'First light' }],
    renderSheet: ({ actions, children }) => React.createElement(React.Fragment, null, children, actions),
  }));
  assert.match(body, /Edit First light/);
  assert.match(body, /Manage episodes: First light/);
  assert.doesNotMatch(body, /Delete First light/);
  assert.match(body, /Add episode/);
  const busy = renderToStaticMarkup(React.createElement(EditorActions, {
    label: 'Save', cancelLabel: 'Cancel', busy: true, onCancel() {}, onSubmit() {},
  }));
  assert.match(busy, /aria-busy="true"/);
  assert.equal(busy.match(/aria-disabled="true"/g)?.length, 2);
});

test('the shared time wheel does not repeat the calendar below the date row', () => {
  const body = renderToStaticMarkup(React.createElement(TrackTimeSteppers, {
    date: new Date(2026, 10, 30, 15, 20, 12), trackTime: true, onValue() {},
  }));
  for (const [label, value] of [['Hour', '15'], ['Minute', '20'], ['Second', '12']]) {
    assert.match(body, new RegExp(`<input[^>]*aria-label="${label}"[^>]*value="${value}"`));
  }
  assert.doesNotMatch(body, /November|Previous month/i);
});

test('midnight and noon both select 12 with the correct period and retain two-digit units', () => {
  for (const [hour, period] of [[0, 'AM'], [12, 'PM']]) {
    const body = renderToStaticMarkup(React.createElement(TrackTimeSteppers, {
      date: new Date(2026, 10, 30, hour, 0, 5), trackTime: true, use12Hour: true, onValue() {},
    }));
    assert.match(body, /aria-label="Hour"[^>]*value="12"/);
    assert.match(body, /aria-label="Minute"[^>]*value="00"/);
    assert.match(body, /aria-label="Second"[^>]*value="05"/);
    assert.match(body, new RegExp(`>${period}<`));
  }
});

test('a visible release choice exposes selection, its description and the disabled state', () => {
  const body = renderToStaticMarkup(React.createElement(DropdownItem, {
    label: 'First release', description: '2001 · CD', accessibilityRole: 'radio', selectionGutter: true,
    checked: true, disabled: true, palette: {},
  }));
  assert.match(body, /role="radio"/);
  assert.match(body, /aria-checked="true"/);
  assert.match(body, /aria-disabled="true"/);
  assert.match(body, /2001 · CD/);
});

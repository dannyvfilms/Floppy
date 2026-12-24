import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createLocalProvidersActions,
  createRemoteProvidersActions,
  credentialsBody,
  detailFromPayload,
  directoryFromPayload,
  importBody,
} from './providersTransportCore.js';

function recorder(reply = {}) {
  const calls = [];
  const request = async (path, options) => { calls.push({ path, options }); return reply; };
  return { calls, request };
}

test('field and rating preferences write independent PATCH sections', async () => {
  const { calls, request } = recorder();
  const api = createRemoteProvidersActions(request);
  await api.loadFieldPreferences();
  await api.saveFieldPreferences({ field_orders: { poster: ['tvdb', 'tmdb'] } });
  await api.saveFieldPreferences({ field_orders: { poster: [] } });
  await api.saveFieldPreferences({ rating_visibility: { imdb: false } });
  const path = '/api/v1/user/metadata-preferences/';
  assert.deepEqual(calls.map(call => call.path), [path, path, path, path]);
  assert.deepEqual(calls.map(call => call.options?.method), [undefined, 'PATCH', 'PATCH', 'PATCH']);
  assert.deepEqual(calls[3].options.body, { rating_visibility: { imdb: false } });
});

test('directory mapping keeps the shared model and drops malformed items', () => {
  const model = directoryFromPayload({
    items: [{ slug: 'trakt', title: 'Trakt', status: { label: 'Needs setup', tone: 'warning' } }, null, {}],
    filters: { q: 'tr' },
  });
  assert.equal(model.items.length, 1);
  assert.deepEqual(model.filters, { q: 'tr', capability: '', media: '' });
  assert.equal(model.canPin, true);
  assert.deepEqual(directoryFromPayload(null).items, []);
});

test('detail mapping keeps the page model and preserves browser account status', () => {
  const detail = detailFromPayload({
    slug: 'jellyfin',
    page: { tab: 'connection', labels: { A: 'B' } },
    connection: { mode: 'form', account: { fields: [] } },
    guides: [{ title: 'Guide' }],
    guideCopy: { webhook: 'https://x.test/webhook/jellyfin/tok' },
  });
  assert.deepEqual(detail.page.labels, { A: 'B' });
  assert.deepEqual(detail.settingsModel.account, { fields: [] });
  assert.equal(detail.settingsModel.setupGuides.length, 1);
  const browser = detailFromPayload({ slug: 'trakt', page: { tab: 'connection' }, connection: { mode: 'browser', account: { fields: [] } } });
  assert.deepEqual(browser.settingsModel.account, { fields: [] });
  assert.deepEqual(detailFromPayload(undefined).statusGroups, []);
});

test('import body trims the username and defaults to a one-time import', () => {
  assert.deepEqual(importBody({ username: '  neo ' }), { user: 'neo', frequency: 'once' });
  assert.deepEqual(importBody({ username: 'a', mode: 'new', frequency: 'daily', time: '03:00' }), {
    user: 'a', mode: 'new', frequency: 'daily', time: '03:00',
  });
});

test('credentials body omits blank fields so saved values are kept', () => {
  assert.deepEqual(credentialsBody('personal', { api_key: ' k ', secret: '', other: undefined }), {
    scope: 'personal', values: { api_key: 'k' },
  });
  assert.equal(credentialsBody('instance', {}).scope, 'instance');
});

test('remote actions call the provider endpoints', async () => {
  const { calls, request } = recorder();
  const actions = createRemoteProvidersActions(request);
  await actions.directory({ q: 'x', capability: '', media: 'movie' });
  await actions.detail('mal', 'import');
  await actions.pin('mal', true);
  await actions.connect('jellyfin', { base_url: 'u' });
  await actions.disconnect('radarr', { instance_id: 2 });
  await actions.saveCredentials('tmdb', 'personal', { api_key: 'k' });
  await actions.clearCredentials('tmdb');
  await actions.test('jellyfin');
  await actions.sync('radarr', 3);
  await actions.importNow('mal', { username: 'a' });
  await actions.importUpload('tvtime', [{ field: 'tvtime_shows_csv', name: 's.csv', content: 'a' }], { mode: 'new' });
  await actions.activityAction('/import/schedule/delete', { task_name: 'Import from MAL' });
  await actions.catalogs('stremio');
  assert.deepEqual(calls.map(call => `${call.options?.method || 'GET'} ${call.path}`), [
    'GET /api/v1/providers/',
    'GET /api/v1/providers/mal/',
    'POST /api/v1/providers/pin/',
    'POST /api/v1/providers/jellyfin/connect/',
    'POST /api/v1/providers/radarr/disconnect/',
    'PUT /api/v1/providers/tmdb/credentials/',
    'DELETE /api/v1/providers/tmdb/credentials/',
    'POST /api/v1/providers/jellyfin/test/',
    'POST /api/v1/providers/radarr/sync/',
    'POST /api/v1/providers/mal/import/',
    'POST /api/v1/providers/tvtime/file-import/',
    'POST /api/v1/imports/activity/',
    'GET /api/v1/providers/stremio/catalogs/',
  ]);
  assert.deepEqual(calls[0].options.query, { q: 'x', media: 'movie' });
  assert.deepEqual(calls[8].options.body, { instance_id: 3 });
  assert.deepEqual(calls[10].options.body, { files: [{ field: 'tvtime_shows_csv', name: 's.csv', content: 'a' }], values: { mode: 'new' } });
});

test('local actions resolve with the signed-out reason', async () => {
  const actions = createLocalProvidersActions('Sign in');
  assert.equal(actions.mode, 'local');
  assert.deepEqual(await actions.connect('x'), { local: true, reason: 'Sign in' });
});

test('option forms and file imports post to their own routes and details carry them', async () => {
  const { calls, request } = recorder({});
  const actions = createRemoteProvidersActions(request);
  await actions.saveForm('jellyfin', 'jellyfin_events', { jellyfin_mark_played_enabled: true }, 'tracking');
  await actions.importFile('goodreads', { name: 'g.csv', content: 'a', mode: 'new' });
  assert.equal(calls[0].path, '/api/v1/providers/jellyfin/forms/jellyfin_events/');
  assert.deepEqual(calls[0].options.body, { tab: 'tracking', values: { jellyfin_mark_played_enabled: true } });
  assert.equal(calls[1].path, '/api/v1/providers/goodreads/file-import/');
  assert.deepEqual(calls[1].options.body, { name: 'g.csv', content: 'a', mode: 'new' });
  // A provider with several connections says which one a file belongs to.
  await actions.importFile('jellyfin', { name: 'pr.tsv', content: 'a', mode: 'new', accountId: 7 });
  assert.deepEqual(calls.at(-1).options.body, { name: 'pr.tsv', mode: 'new', accountId: 7, content: 'a' });
  const perConnection = detailFromPayload({
    slug: 'jellyfin',
    forms: { jellyfin_sync_7: { tab: 'sync', hidden: { account_id: 7 } } },
    fileImports: [{ id: 'jellyfin-pr-import-7', hidden: { account_id: 7 } }],
  });
  assert.equal(perConnection.fileImports[0].hidden.account_id, 7);
  assert.equal(perConnection.forms.jellyfin_sync_7.tab, 'sync');
  assert.deepEqual(detailFromPayload({ slug: 'plex' }).fileImports, []);
  const detail = detailFromPayload({ slug: 'plex', forms: { plex_usernames: { id: 'x' } }, fileImport: { fileField: 'f' } });
  assert.deepEqual(Object.keys(detail.forms), ['plex_usernames']);
  assert.equal(detail.fileImport.fileField, 'f');
  assert.deepEqual(detailFromPayload({}).forms, {});
  assert.equal(detailFromPayload({ checkOnOpen: true }).checkOnOpen, true);
  assert.equal(detailFromPayload({}).checkOnOpen, false);
});


test('provider model preserves protected-guide state without removing configuration', () => {
  const detail = detailFromPayload({
    slug: 'jellyfin', guidesSessionRequired: true, guides: [], guideCopy: {},
    connection: { mode: 'form', account: { fields: [] }, canTest: true },
    forms: { jellyfin_events: { fields: [] } },
  });
  assert.equal(detail.settingsModel.guidesSessionRequired, true);
  assert.deepEqual(detail.settingsModel.guideCopy, {});
  assert.equal(detail.connection.canTest, true);
  assert.ok(detail.forms.jellyfin_events);
});

test('provider logos are joined to the server address for native', async () => {
  const { detailFromPayload, directoryFromPayload } = await import('./providersTransportCore.js');
  const detail = detailFromPayload({ page: { provider: { logo: '/static/img/jellyfin.svg' } } }, 'https://floppy.example/');
  assert.equal(detail.page.provider.logo, 'https://floppy.example/static/img/jellyfin.svg');
  const directory = directoryFromPayload({ items: [{ slug: 'a', logo: '/static/a.png' }, { slug: 'b', logo: 'https://cdn.test/b.png' }] }, 'https://floppy.example');
  assert.deepEqual(directory.items.map(item => item.logo), ['https://floppy.example/static/a.png', 'https://cdn.test/b.png']);
});

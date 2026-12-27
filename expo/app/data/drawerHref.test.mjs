import test from 'node:test';
import assert from 'node:assert/strict';
import { openDrawerHref, settingsHref } from './drawerHref.js';

function dispatch(href, serverUrl = 'https://example.test', item) {
  const calls = [];
  openDrawerHref(href, item, {
    serverUrl,
    openTab: (...args) => calls.push(['tab', ...args]),
    navigate: (...args) => calls.push(['stack', ...args]),
  });
  return calls;
}

test('personal copies are distinct from the media library and keep the path filter', () => {
  for (const path of ['/collection', '/collection/']) {
    assert.deepEqual(dispatch(path), [['stack', 'Collection']]);
  }
  const query = '?type=movie&q=Fire+Emblem';
  assert.deepEqual(dispatch('/collection/game/' + query), [
    ['stack', 'Collection', { query, filters: { type: 'game', query: 'Fire Emblem' } }],
  ]);
  assert.deepEqual(dispatch('/collection/' + query), [
    ['stack', 'Collection', { query, filters: { type: 'movie', query: 'Fire Emblem' } }],
  ]);
  assert.deepEqual(dispatch('/medialist/custom/'), [['tab', 'library', 'custom', '']]);
  const saved = 'status=All&tag=1&tag=2&q=A%2BB';
  assert.deepEqual(dispatch('/floppy/medialist/movie?' + saved, 'https://example.test/floppy/'),
    [['tab', 'library', 'movie', saved]]);
});

test('a collection catalogue opens People exactly once at root or behind a server prefix', () => {
  const identity = { kind: 'collection', source: 'igdb', groupId: '42' };
  const path = '/collection/igdb/42/fire-emblem';
  assert.deepEqual(dispatch(path), [['stack', 'People', { identity }]]);
  const query = '?sort=title_desc&library_only=1';
  const server = 'https://example.test/apps/floppy';
  assert.deepEqual(dispatch(server + path + '/' + query + '#items', server + '/'), [
    ['stack', 'People', {
      identity, query,
      gameGroupFilters: { sort: 'title', direction: 'desc', fields: { library: 'collected' } },
    }],
  ]);
  assert.deepEqual(dispatch('/apps/floppy2' + path, server), []);
});

test('copy actions, editor fragments, invalid groups and unknown paths do not navigate', () => {
  for (const path of [
    'add/', '42/update/', '42/remove/', 'season/42/remove/', 'season/42/update/',
    'modal/igdb/game/42/', 'quick-add/igdb/game/42/', 'fields/save/',
    'igdb/42', 'igdb/bad/name', 'tmdb/42/name', 'igdb/42/bad.slug', 'igdb/42/name/extra',
    'unknown/', 'modal/igdb/game/details/42/',
  ]) assert.deepEqual(dispatch('/collection/' + path + '?q=test'), [], path);
  for (const path of ['/collections', '/unknown', '/medialist/movie/columns/']) {
    assert.deepEqual(dispatch(path), [], path);
  }
});

test('existing drawer destinations retain saved history queries and pinned list ids', () => {
  assert.deepEqual(dispatch('/history?year=2026'), [['stack', 'History', { savedQuery: '?year=2026' }]]);
  assert.deepEqual(dispatch('/list/favorites/', undefined, { id: 15 }),
    [['stack', 'ListDetail', { list: { id: 15 } }]]);
});

test('Settings enters the Account tab, explicit destinations keep their own href', () => {
  for (const base of ['', '/floppy']) {
    const server = `https://example.test${base}/`;
    for (const path of ['/settings', '/settings/account/', '/settings/account?next=1']) {
      assert.deepEqual(dispatch(base + path, server), [['tab', 'settings']]);
    }
    for (const [path, page] of [
      ['/settings/appearance', 'settingsAppearance'],
      ['/settings/preferences', 'settingsPreferences'],
      ['/settings/data', 'settingsData'],
      ['/settings/rss', 'settingsRss'],
      ['/settings/integrations/applications', 'settingsApplications'],
      ['/settings/home-screen', 'settingsHome'],
    ]) {
      const calls = dispatch(`${base}${path}/?saved=1`, server);
      assert.deepEqual(calls, [['stack', 'Settings', { page }]]);
      assert.equal(settingsHref(calls[0][1], calls[0][2]), path);
    }
    for (const alias of ['/appearance/', '/settings/ui']) {
      assert.deepEqual(dispatch(base + alias, server), [['stack', 'Settings', { page: 'settingsAppearance' }]]);
    }
    assert.deepEqual(dispatch(base + '/settings/providers/', server), [['stack', 'Providers']]);
    for (const path of ['/settings/users', '/settings/users/create', '/settings/cards/preview', '/settingsx', '/settings/missing']) {
      assert.deepEqual(dispatch(base + path, server), []);
    }
  }
});

test('the active href is derived from the current stack entry, including protected in-app pages', () => {
  assert.equal(settingsHref('Settings'), '/settings/account');
  assert.equal(settingsHref('Settings', { page: 'settingsUsers' }), '/settings/users');
  assert.equal(settingsHref('Providers'), '/settings/providers');
  assert.equal(settingsHref('ProviderDetail', { slug: 'plex' }), '/settings/providers/plex');
  assert.equal(settingsHref('Search'), '');
});

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { compileFunction } from 'node:vm';
import test from 'node:test';
import { transformSync } from 'esbuild';
import * as incomingLinks from '../data/incomingLinks.js';
import * as playbackTransport from '../data/playbackTransport.js';
import { redirectSystemPath } from '../routes/+native-intent.js';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import * as drawerHref from '../data/drawerHref.js';
import { installFakeDom } from '../../../scripts/test-support/fakeDom.mjs';
import * as context from './shellContext.js';
import * as retainedStack from '../navigation/retainedStack.mjs';

// Mount the real App and dispatch its registered Android listener. Substitute the
// native hosts and leaf screens so the test only exercises navigation state.
async function mount(t, playbackSession) {
  const root = createRoot(installFakeDom().body);
  const app = {};
  const childrenOnly = ({ children }) => children;
  // App keeps earlier screens mounted; `app.page` is the one in view.
  const Focus = React.createContext(true);
  const BackHandler = {
    addEventListener(event, handler) {
      assert.equal(event, 'hardwareBackPress');
      app.press = handler;
      return { remove() { delete app.press; } };
    },
  };
  const modules = {
    react: React,
    'react-native': { BackHandler, StyleSheet: { create: styles => styles }, SafeAreaView: childrenOnly, View: childrenOnly, ActivityIndicator: () => null },
    './app/data/drawerHref': drawerHref,
    './app/surfaces/shellContext': context,
    './app/navigation/retainedStack.mjs': retainedStack,
    './app/navigation/ScreenLayer': ({ focused, children }) => React.createElement(Focus.Provider, { value: focused }, children),
    './app/surfaces/ShellSlot': props => { app.shell = props; return props.children; },
    './app/surfaces/NativeRoot': childrenOnly,
    './app/data/authSession': { getActiveAuthSession: () => ({ serverUrl: 'https://example.test/floppy' }), subscribeAuthSession: () => {} },
    './app/data/authTransport': { restoreAuthSession: async () => {} },
    './app/data/incomingLinks': incomingLinks,
    './app/data/playbackTransport': playbackTransport,
    './app/data/useNowPlayingSurface': { useNowPlayingSurface: () => app.surface },
    './app/iconRenderer': { installNativeIconRenderer() {} },
    './app/surfaces/cardMenuInstall': { installNativeCardMenu() {} },
    '../frontend/ui/FilterBar': { SystemMenuContext: React.createContext(null) },
    './app/screens/HistoryScreen': props => {
      const instance = React.useRef({});
      if (React.useContext(Focus)) app.page = { ...props, name: 'HistoryScreen', instance: instance.current };
      return null;
    },
    './app/theme': { palette: {} },
  };
  const source = readFileSync(new URL('../../App.js', import.meta.url), 'utf8');
  const { code } = transformSync(source, { loader: 'jsx', format: 'cjs' });
  const entry = {};
  compileFunction(code, ['module', 'require'])(entry, path => modules[path] ?? (props => {
    if (React.useContext(Focus) && path.includes('/screens/')) app.page = { name: path.split('/').pop(), ...props };
    return null;
  }));
  app.render = id => act(async () => root.render(React.createElement(entry.exports.default, { playbackSession: id })));
  await app.render(playbackSession);
  t.after(() => act(() => root.unmount()));
  return app;
}

test('cold and warm Now Playing taps each push one matching detail over Home', async t => {
  const route = (id, initial) => {
    const path = 'floppy-expo://now-playing?session=' + id;
    return new URLSearchParams(redirectSystemPath({ path, initial }).slice(2)).get('playbackSession');
  };
  const first = 'a'.repeat(64);
  const app = await mount(t, route(first, true));
  assert.equal(app.page.name, 'HomeScreen');
  for (const id of [first, 'b'.repeat(64)]) {
    app.surface = { sessionId: id, title: 'Arrival', mediaType: 'movie', source: 'tmdb', mediaId: '329865' };
    await app.render(route(id, false));
    assert.equal(app.page.name, 'DetailScreen');
    assert.equal(app.page.params.item.identity.mediaId, '329865');
    app.surface = { ...app.surface };
    await app.render(id);
    act(() => { assert.equal(app.press(), true); });
    assert.equal(app.page.name, 'HomeScreen');
  }
});

test('a claimed Home step consumes Back before Android can leave the app', async t => {
  const app = await mount(t);
  assert.equal(app.shell.canGoBack, false);
  assert.equal(app.press(), false);
  // Home has no step today. Register one as PageBack does, after App rendered.
  let calls = 0;
  const release = context.claimBack(() => { calls++; });
  try {
    assert.equal(app.press(), true);
    assert.equal(calls, 1);
  } finally {
    release();
  }
  assert.equal(app.press(), false);
});

test('prefixed History views load their own query and restore the previous drawer selection on Back', async t => {
  const app = await mount(t);
  const open = href => act(() => app.shell.onOpenHref(`/floppy${href}`));
  const back = () => act(() => { assert.equal(app.press(), true); });
  const firstQuery = '?media_types=movie';
  const secondQuery = '?media_types=tv';
  const expectHistory = query => {
    assert.equal(app.page.name, 'HistoryScreen');
    assert.deepEqual(app.page.params, { savedQuery: query });
    assert.equal(app.shell.activeHref, `/history${query}`);
  };

  open('/history');
  expectHistory('');
  open(`/history${firstQuery}`);
  expectHistory(firstQuery);
  const firstInstance = app.page.instance;
  open(`/history${secondQuery}`);
  expectHistory(secondQuery);
  assert.notEqual(app.page.instance, firstInstance);
  back();
  expectHistory(firstQuery);
  // The screen underneath was kept, not rebuilt.
  assert.equal(app.page.instance, firstInstance);
  back();
  expectHistory('');
  back();
  assert.equal(app.page.name, 'HomeScreen');
  assert.equal(app.shell.activeHref, '/');
});

test('Back ends a step, then pops one screen or tab and preserves search filters', async t => {
  const app = await mount(t);
  const back = () => act(() => { assert.equal(app.press(), true); });
  act(() => app.shell.onNavigate('library', 'movie', 'sort=title'));
  const nonce = app.page.params.nonce;
  act(() => app.shell.onNavigate('library', 'movie'));
  assert.deepEqual(app.page.params, { mediaType: 'movie', nonce: nonce + 1 });
  act(() => app.shell.onOpenSearch({ query: 'Arrival' }));
  const filters = { year: '2016' };
  act(() => app.page.replaceParams({ filters }));
  act(() => app.page.navigate('Detail', { item: { title: 'Arrival' } }));
  back();
  assert.equal(app.page.name, 'SearchScreen');
  assert.deepEqual(app.page.params, { query: 'Arrival', filters });
  act(() => app.page.navigate('Ratings'));
  let calls = 0;
  const release = context.claimBack(() => { calls++; });
  try {
    back();
    assert.equal(calls, 1);
    assert.equal(app.page.name, 'RatingsScreen');
  } finally {
    release();
  }
  back();
  assert.equal(app.page.name, 'SearchScreen');
  back();
  assert.equal(app.page.name, 'LibraryScreen');
  back();
  assert.equal(app.page.name, 'HomeScreen');
  assert.equal(app.press(), false);
});

test('Settings opens Account, restores parent href on Back and resets on reselect', async t => {
  const app = await mount(t);
  const open = href => act(() => app.shell.onOpenHref(href));
  const expectPage = (page, href) => {
    assert.equal(app.page.name, 'SettingsScreen');
    assert.deepEqual(app.page.params, { page });
    assert.equal(app.shell.activeHref, href);
  };

  open('/settings/account/');
  expectPage('settingsAccount', '/settings/account');
  open('/settings/appearance');
  expectPage('settingsAppearance', '/settings/appearance');
  act(() => app.page.navigate('Settings', { page: 'settingsData' }));
  act(() => app.page.navigate('Settings', { page: 'settingsRss' }));
  expectPage('settingsRss', '/settings/rss');
  act(() => { assert.equal(app.press(), true); });
  expectPage('settingsData', '/settings/data');
  open('/settings/missing');
  expectPage('settingsData', '/settings/data');
  open('/settings/account');
  expectPage('settingsAccount', '/settings/account');
  act(() => { assert.equal(app.press(), true); });
  assert.equal(app.page.name, 'HomeScreen');
});

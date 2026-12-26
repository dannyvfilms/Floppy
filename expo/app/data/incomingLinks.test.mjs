import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import test from 'node:test';
import { redirectSystemPath } from '../routes/+native-intent.js';
import { consumePlaybackLink, providerReturnUrl, watchProviderReturn } from './incomingLinks.js';

const id = 'a'.repeat(64);
const playing = 'floppy-expo://now-playing?session=' + id;
const surface = { sessionId: id };
const callback = 'floppy-expo://connect/trakt';
const server = { serverUrl: 'https://media.test/prefix' };

test('Expo Router admits only the native surface URL and never dispatches a provider or server URL', () => {
  for (const initial of [true, false]) {
    assert.equal(redirectSystemPath({ path: playing, initial }), '/?playbackSession=' + id);
    for (const path of [callback, 'floppy-expo://unknown', 'floppy-expo://search-preview',
      'floppy-expo://?playbackSession=' + id, 'https://other.test/now-playing?session=' + id,
      server.serverUrl + '/now-playing?session=' + id, playing + '&session=' + id, playing + '#bad',
      playing.slice(0, -1), playing + '&server=https://other.test', null]) {
      assert.equal(redirectSystemPath({ path, initial }), initial ? '/' : '');
    }
  }
});

test('development preview links survive both launch and resume', () => {
  globalThis.__DEV__ = true;
  try {
    const previews = readdirSync(new URL('../routes/', import.meta.url)).filter(name => name.endsWith('-preview.jsx'));
    assert.ok(previews.length);
    for (const name of previews) {
      for (const base of ['exp://127.0.0.1:8081/--/', 'floppy-expo://', '/']) {
        const path = base + name.slice(0, -4) + '?scene=one';
        for (const initial of [true, false]) assert.equal(redirectSystemPath({ path, initial }), path);
      }
    }
    assert.equal(redirectSystemPath({ path: 'https://other.test/search-preview', initial: false }), '');
  } finally {
    delete globalThis.__DEV__;
  }
});

test('restoring launch waits for the first snapshot and opens once on root and prefixed servers', () => {
  for (const session of [server, { serverUrl: 'https://media.test' }]) {
    const pending = {};
    assert.equal(consumePlaybackLink(pending, id, true, null, undefined), false);
    assert.equal(consumePlaybackLink(pending, id, false, session, undefined), false);
    assert.equal(consumePlaybackLink(pending, id, false, session, surface), true);
    assert.equal(consumePlaybackLink(pending, id, false, session, surface), false);
    assert.equal(consumePlaybackLink({}, id, false, session, surface), true);
  }
});

test('a stale, empty or signed-out launch cannot replay after login, polling or session replacement', () => {
  for (const [session, first] of [[null, undefined], [server, null], [server, { sessionId: 'other' }]]) {
    const pending = {};
    assert.equal(consumePlaybackLink(pending, id, false, session, first), false);
    assert.equal(consumePlaybackLink(pending, id, false, server, surface), false);
  }
  for (const next of [{ ...server }, { serverUrl: 'https://other.test' }]) {
    const pending = {};
    assert.equal(consumePlaybackLink(pending, id, false, server, undefined), false);
    assert.equal(consumePlaybackLink(pending, id, false, next, surface), false);
    assert.equal(consumePlaybackLink(pending, id, false, server, surface), false);
  }
});

test('only browser providers send the exact registered return address', () => {
  const linking = { createURL: path => 'floppy-expo://' + path };
  for (const slug of ['trakt', 'simkl', 'mal', 'anilist', 'plex', 'tmdb']) {
    assert.equal(providerReturnUrl(linking, slug), 'floppy-expo://connect/' + slug);
  }
  for (const slug of ['storyteller', 'wetrakr', 'simkl-send', 'unknown', undefined]) {
    assert.equal(providerReturnUrl(linking, slug), undefined);
  }
  assert.equal(providerReturnUrl({ createURL: () => 'exp://localhost/--/connect/trakt' }, 'trakt'), undefined);
});

test('provider and setup returns refresh once in either event order and unsubscribe on exit', () => {
  const handlers = {};
  const events = { addEventListener(name, fn) {
    handlers[name] = fn;
    return { remove() { delete handlers[name]; } };
  } };
  let calls = 0;
  const stop = watchProviderReturn(events, events, callback, () => calls++);
  for (const url of [callback + 'x', callback + '/bad', 'https://other.test/connect/trakt', 'floppy-expo://connect/plex']) {
    handlers.url({ url });
  }
  assert.equal(calls, 0);
  handlers.change('background');
  handlers.url({ url: callback });
  handlers.change('active');
  handlers.url({ url: callback });
  assert.equal(calls, 1);
  handlers.change('inactive');
  handlers.change('active');
  handlers.url({ url: callback });
  assert.equal(calls, 2);
  handlers.change('background');
  handlers.change('active');
  assert.equal(calls, 3);
  stop();
  assert.deepEqual(handlers, {});
});

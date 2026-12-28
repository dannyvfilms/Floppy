import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  markCurrentSavedViews, normalizedSavedViewPairs, sameViewPath, savedViewHrefMatches, sidebarLinkActive,
} from '../frontend/ui/savedViewHref.mjs';

import { activeDrawerHref, openDrawerHref } from '../expo/app/data/drawerHref.js';

function dispatch(href, serverUrl) {
  const calls = [];
  openDrawerHref(href, null, {
    serverUrl,
    openTab: (...args) => calls.push(['tab', ...args]),
    navigate: (...args) => calls.push(['stack', ...args]),
  });
  return calls;
}

test('normalizedSavedViewPairs ignores ordering, paging, marker and defaults', () => {
  const a = normalizedSavedViewPairs('sort=score&page=2&status=Completed&saved_view=7&rating=all');
  const b = normalizedSavedViewPairs('status=Completed&sort=score');
  assert.deepEqual(a, b);
});

test('savedViewHrefMatches compares effective filters on the same page', () => {
  assert.equal(savedViewHrefMatches('/medialist/movie/?status=Completed&sort=score&saved_view=7', '/medialist/movie/?sort=score&status=Completed'), true);
  assert.equal(savedViewHrefMatches('/medialist/movie/?status=Completed', '/medialist/movie/?status=All'), false);
  assert.equal(savedViewHrefMatches('/medialist/movie/?status=Completed', '/medialist/tv/?status=Completed'), false);
  assert.equal(savedViewHrefMatches('/medialist/movie/?status=All&sort=title', '/medialist/movie/?sort=title'), true);
});

test('savedViewHrefMatches treats the native route and the web path as one page', () => {
  assert.equal(savedViewHrefMatches('/medialist/movie/?status=Completed&saved_view=7', '/medialist/movie?status=Completed'), true);
  assert.equal(sameViewPath('/medialist/movie/?status=All', '/medialist/movie'), true);
  assert.equal(sameViewPath('/medialist/movie/', '/medialist/movie/tv'), false);
});

test('markCurrentSavedViews marks only the first identical view', () => {
  const views = [
    { id: 1, href: '/medialist/movie/?status=Completed&saved_view=1' },
    { id: 2, href: '/medialist/movie/?status=Completed&saved_view=2' },
  ];
  const marked = markCurrentSavedViews(views, '/medialist/movie/?status=Completed');
  assert.deepEqual(marked.map(view => view.current), [true, false]);
});

test('a drawer view stays selected after navigating to its saved query with or without a mount path', () => {
  for (const prefix of ['', '/apps/floppy']) {
    const server = `https://example.test${prefix}/`;
    const library = `${prefix}/medialist/movie/`;
    const views = [
      { href: `${library}?status=Completed&tag=2&tag=1&q=A%2BB&saved_view=7` },
      { href: `${library}?status=Completed&tag=2&q=A%2BB` },
      { href: `${prefix}2/medialist/movie/?status=Completed&tag=2&tag=1&q=A%2BB` },
    ];
    const link = `${library}?q=A%2BB&tag=1&tag=2&status=Completed&page=3`;
    const [[, tab, type, query]] = dispatch(link, server);
    assert.equal(tab, 'library');
    const current = activeDrawerHref(`/medialist/${type}?${query}`, server);
    assert.ok(sameViewPath(`${library}?status=All`, current));
    assert.deepEqual(markCurrentSavedViews(views, current).map(view => view.current), [true, false, false]);
    const unfiltered = activeDrawerHref('/medialist/movie?status=All', server);
    assert.deepEqual(markCurrentSavedViews(views, unfiltered).map(view => view.current), [false, false, false]);
    assert.equal(activeDrawerHref('', server), '');
  }
});

test('the prefixed Home link opens and highlights Home with or without the final slash', () => {
  const server = 'https://example.test/floppy/';
  const current = activeDrawerHref('/', server);
  for (const href of ['/floppy', '/floppy/']) {
    assert.deepEqual(dispatch(href, server), [['tab', 'home']]);
    assert.ok(sameViewPath(href, current));
  }
  assert.deepEqual(dispatch('/floppy2/', server), []);
  assert.equal(sameViewPath('/floppy2/', current), false);
});

test('prefixed History links carry the saved filters into the native route', () => {
  const server = 'https://example.test/floppy';
  const href = '/floppy/history?end-date=2026-12-31&start-date=2026-01-01';
  const [[, screen, { savedQuery }]] = dispatch(href, server);
  assert.equal(screen, 'History');
  const current = activeDrawerHref(`/history${savedQuery}`, server);
  assert.ok(sameViewPath('/floppy/history', current));
  assert.equal(savedViewHrefMatches(href, current), true);
  assert.equal(savedViewHrefMatches('/floppy/history', current), false);
});

test('web sidebar links keep the server highlight and follow later path changes', () => {
  for (const prefix of ['', '/floppy']) {
    const settings = { href: `${prefix}/settings/account`, active: true };
    const section = { section: true };
    const preferences = `${prefix}/settings/preferences`;
    assert.equal(sidebarLinkActive(settings, preferences, preferences, section), true);
    // The path changed under a mounted sidebar: the section still matches.
    assert.equal(sidebarLinkActive({ ...settings, active: false }, preferences, `${prefix}/history`, section), true);
    assert.equal(sidebarLinkActive(settings, `${prefix}/history`, preferences, section), false);

    // A detail page is not the library address, but the server marks its type.
    const movies = { href: `${prefix}/medialist/movie/?status=All`, active: true };
    const detail = `${prefix}/details/tmdb/movie/1/a-film`;
    assert.equal(sidebarLinkActive(movies, detail, detail), true);
    assert.equal(sidebarLinkActive(movies, `${prefix}/statistics`, detail), false);

    // A saved view changes only the query, so the parent link stays lit.
    const library = `${prefix}/medialist/movie/`;
    assert.equal(sidebarLinkActive(movies, `${library}?status=Completed&saved_view=7`, `${library}?status=All`), true);
  }
});

import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  markCurrentSavedViews, normalizedSavedViewPairs, sameViewPath, savedViewHrefMatches,
} from '../frontend/ui/savedViewHref.mjs';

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

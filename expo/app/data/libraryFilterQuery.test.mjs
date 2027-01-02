import assert from 'node:assert/strict';
import { test } from 'node:test';
import { filtersFromQuery, isExplicitResetQuery } from './libraryFilterQuery.js';

const base = () => ({
  statuses: ['completed'], sort: 'title', direction: 'asc', view: 'table',
  fields: { genre: 'Drama', tags: ['a'] },
  modes: { tags: 'and', platform: 'or', title: 'contains' },
  ranges: {
    rating: { from: '', to: '' },
    dateAdded: { from: '', to: '', within: '', unit: 'days' },
    releaseDate: { from: '', to: '', within: '', unit: 'days' },
    completedDate: { from: '', to: '', within: '', unit: 'days' },
  },
});

test('filtersFromQuery treats status=All as no status restriction (#2294)', () => {
  const next = filtersFromQuery(new URLSearchParams('status=All&genre=Drama'), base());
  assert.deepEqual(next.statuses, []);
  assert.deepEqual(next.fields.genre, ['Drama']);
});

test('filtersFromQuery maps stored status names to query values', () => {
  const next = filtersFromQuery(new URLSearchParams('status=Completed&status=In%20progress&status=No%20Status'), base());
  assert.deepEqual(next.statuses, ['completed', 'in_progress', 'no_status']);
});

test('isExplicitResetQuery only accepts the unfiltered parent query', () => {
  assert.equal(isExplicitResetQuery(new URLSearchParams('status=All')), true);
  assert.equal(isExplicitResetQuery(new URLSearchParams('status=All&sort=title&layout=table&saved_view=3')), true);
  assert.equal(isExplicitResetQuery(new URLSearchParams('status=All&genre=Drama')), false);
  assert.equal(isExplicitResetQuery(new URLSearchParams('status=Completed')), false);
  assert.equal(isExplicitResetQuery(new URLSearchParams('')), false);
  assert.equal(isExplicitResetQuery(new URLSearchParams('sort=title')), false);
});

test('filtersFromQuery keeps every genre and its mode', () => {
  const next = filtersFromQuery(new URLSearchParams('genre=Drama&genre=Comedy&genre_mode=and'), base());
  assert.deepEqual(next.fields.genre, ['Drama', 'Comedy']);
  assert.equal(next.modes.genre, 'and');
});

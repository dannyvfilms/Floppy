// Anime Seasons: FilterBar intents become the next page query
// the same way on web (a URL) and native (an API call).
import assert from 'node:assert/strict';
import test from 'node:test';
import { animeSeasonsParams, applyAnimeSeasonsIntent } from '../frontend/pages/useAnimeSeasonsPage.js';

const query = { year: 2026, season: 'fall', format: 'all', sort: 'score', direction: 'desc', statuses: [] };

test('release year, season and month set their own parts of the query', () => {
  const year = applyAnimeSeasonsIntent(query, { type: 'field', key: 'releaseYear', value: '2001' });
  assert.deepEqual([year.year, year.season], ['2001', 'fall']);
  const month = applyAnimeSeasonsIntent(query, { type: 'field', key: 'releaseMonth', value: '11' });
  assert.equal(month.month, '11');
  const season = applyAnimeSeasonsIntent(month, { type: 'field', key: 'releaseSeason', value: 'spring' });
  assert.equal(season.season, 'spring');
  assert.equal('month' in season, false);
  assert.equal('month' in applyAnimeSeasonsIntent(month, { type: 'clearField', key: 'releaseMonth' }), false);
  assert.equal(applyAnimeSeasonsIntent(query, { type: 'field', key: 'format', value: 'movie' }).format, 'movie');
});

test('clearing a section or all filters hands the default back to the server', () => {
  assert.equal('format' in applyAnimeSeasonsIntent(query, { type: 'clearField', key: 'format' }), false);
  assert.deepEqual(applyAnimeSeasonsIntent(query, { type: 'clear' }), {});
});

test('a new sort drops the direction so the sort starts in its natural order', () => {
  const next = applyAnimeSeasonsIntent(query, { type: 'set', key: 'sort', value: 'title' });
  assert.equal(next.sort, 'title');
  assert.equal('direction' in next, false);
  assert.equal(applyAnimeSeasonsIntent(query, { type: 'set', key: 'direction', value: 'asc' }).direction, 'asc');
});

test('statuses toggle and clear', () => {
  const one = applyAnimeSeasonsIntent(query, { type: 'toggle', key: 'statuses', value: 'untracked' });
  assert.deepEqual(one.statuses, ['untracked']);
  assert.deepEqual(applyAnimeSeasonsIntent(one, { type: 'toggle', key: 'statuses', value: 'untracked' }).statuses, []);
  assert.deepEqual(applyAnimeSeasonsIntent(one, { type: 'set', key: 'statuses', value: [] }).statuses, []);
});

test('an unknown intent leaves the query untouched', () => {
  assert.equal(applyAnimeSeasonsIntent(query, { type: 'range', key: 'releaseDate', value: {} }), query);
});

test('params leave out empty values and join statuses', () => {
  assert.deepEqual(
    animeSeasonsParams({ ...query, format: '', statuses: ['untracked', 'Planning'] }),
    { season: 'fall', year: '2026', sort: 'score', direction: 'desc', statuses: 'untracked,Planning' },
  );
});

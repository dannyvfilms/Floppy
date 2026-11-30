import assert from 'node:assert/strict';
import test from 'node:test';
import { fill, filterGroups, recordItem, rowState, slices, DEFAULT_LABELS } from '../frontend/ui/netflixTriageModel.js';

const group = { kind: 'show', name: 'The Office', samples: ['The Office: Season 3: The Convict'] };
const show = { id: '2316', title: 'The Office', year: 2005, mediaType: 'tv' };
const row = { id: 7, watchedAt: '2023-04-11', seasonNumber: 3, episodeNumber: null };

test('a row needs a chosen show', () => {
  assert.equal(rowState(row, group, null, null).problem, 'no_show');
});

test('a previewed match is ready and records season and episode', () => {
  const state = rowState(row, group, show, { ok: true, season: 3, episode: 2, problem: '' });
  assert.equal(state.ok, true);
  assert.deepEqual(recordItem(row, state), { row_id: 7, tmdb_id: 2316, media_type: 'tv', season: 3, episode: 2 });
});

test('a failed preview stays failed until the person types an episode', () => {
  const match = { ok: false, season: 3, episode: null, problem: 'episode_not_found' };
  assert.equal(rowState(row, group, show, match).problem, 'episode_not_found');
  assert.equal(rowState(row, group, show, match, { episode: 4 }).ok, true);
});

test('an episode the season lacks is not ready', () => {
  const match = { ok: false, season: 3, episode: 99, problem: 'missing_episode' };
  assert.equal(rowState(row, group, show, match).problem, 'missing_episode');
});

test('an unreadable date blocks until a real date is typed', () => {
  const undated = { ...row, watchedAt: null };
  const match = { ok: false, season: 3, episode: 2, problem: 'date' };
  assert.equal(rowState(undated, group, show, match).problem, 'date');
  assert.equal(rowState(undated, group, show, match, { date: '2023-13-40' }).ok, false);
  const state = rowState(undated, group, show, match, { date: '2023-06-01' });
  assert.equal(recordItem(undated, state).date, '2023-06-01');
});

test('a movie picked for one row needs no season or episode', () => {
  const state = rowState(row, { kind: 'titles' }, null, null, { pick: { id: '9', title: 'Heat', mediaType: 'movie' } });
  assert.deepEqual(recordItem(row, state), { row_id: 7, tmdb_id: 9, media_type: 'movie' });
});

test('large groups are sent in slices', () => {
  assert.deepEqual(slices([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);
});

test('filtering and labels', () => {
  assert.equal(filterGroups([group], 'convict', DEFAULT_LABELS).length, 1);
  assert.equal(filterGroups([group], 'lagoon', DEFAULT_LABELS).length, 0);
  assert.equal(fill('fits %(fits)s of %(count)s', { fits: 2, count: 3 }), 'fits 2 of 3');
});

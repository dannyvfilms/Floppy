import test from 'node:test';
import assert from 'node:assert/strict';
import { applyFilter, chooseSort, newRow, savePayload, toggleStatus } from '../frontend/settings/homeScreenModel.js';

const all = { media_type: 'all', available_media_types: ['movie', 'tv', 'music'], sort_choices: { library_query: [{ value: 'title' }] } };

test('the Last Watched preset shows each watched episode', () => {
  const row = newRow(all, 'last_watched', 'a', { lastWatched: 'Last Watched' });
  assert.equal(row.row_type, 'library_query');
  assert.deepEqual([row.sort_by, row.direction], ['end_date', 'desc']);
  assert.deepEqual(row.filters.media_types, ['movie', 'tv']);
  assert.deepEqual(row.filters.media_subviews, { tv: 'episodes' });
});

test('a display level also selects its media type and keeps the menu open', () => {
  const row = { filters: { media_types: ['movie'] } };
  assert.equal(applyFilter(row, 'media_subview:music', 'albums'), false);
  assert.deepEqual(row.filters.media_types, ['movie', 'music']);
  assert.equal(applyFilter(row, 'rating', 'rated'), true);
});

test('choosing the current sort flips it, and All clears the statuses', () => {
  const row = { sort_by: 'title', direction: 'asc', filters: { status: ['Planning'] } };
  chooseSort(row, 'title');
  assert.equal(row.direction, 'desc');
  chooseSort(row, 'score');
  assert.deepEqual([row.sort_by, row.direction], ['score', 'desc']);
  toggleStatus(row, 'all');
  assert.deepEqual(row.filters.status, []);
});

test('only Up Next rows save the caught-up choice', () => {
  const rows = savePayload([
    { media_type: 'tv', row_type: 'up_next', hide_caught_up: true },
    { media_type: 'movie', row_type: 'library_query', hide_caught_up: true },
  ]);
  assert.deepEqual(rows.map(row => row.hide_caught_up), [true, false]);
});

test('the save payload is the flat row list in order, each row with its media type', () => {
  const rows = savePayload([
    { media_type: 'movie', row_type: 'library_query', sort_by: 'title', direction: 'asc' },
    { media_type: 'tv', row_type: 'up_next', sort_by: 'episode_feed', direction: 'asc' },
    { media_type: 'movie', row_type: 'custom_list', custom_list_id: 7, sort_by: 'title', direction: 'asc' },
  ]);
  assert.deepEqual(rows.map(row => row.media_type), ['movie', 'tv', 'movie']);
  assert.equal(rows[2].custom_list_id, 7);
});

test('a new row carries the media type it was created for', () => {
  const row = newRow(all, 'library_query', 'b', {});
  assert.equal(row.media_type, 'all');
});

import test from 'node:test';
import assert from 'node:assert/strict';
import {
  applyFilter, chooseSort, clearFilters, fieldSelectionLabel, filterMenuFields, isOptionSelected,
  newRow, savePayload, toggleStatus,
} from '../frontend/settings/homeScreenModel.js';

const copy = {
  any: 'Any', all: 'All', none: 'None', statusCount: '%s Statuses', tagCount: '%s Tags',
  typeCount: '%s Types', mediaTypes: 'Media types', noMedia: 'No media', library: 'Library',
  tags: 'Tags', notTagged: 'Not tagged', notTaggedPrefix: 'Not tagged ', or: ' or ',
};

const statusOptions = [
  { value: 'all', label: 'All' },
  { value: 'In progress', label: 'In Progress' },
  { value: 'Completed', label: 'Completed' },
  { value: 'Planning', label: 'Planning' },
];

const all = { media_type: 'all', available_media_types: ['movie', 'tv', 'music'], sort_choices: { library_query: [{ value: 'title' }] } };

test('the Last Watched preset shows each watched episode', () => {
  const row = newRow(all, 'last_watched', 'a', { lastWatched: 'Last Watched' });
  assert.equal(row.row_type, 'library_query');
  assert.deepEqual([row.sort_by, row.direction], ['end_date', 'desc']);
  assert.deepEqual(row.filters.media_types, ['movie', 'tv']);
  assert.deepEqual(row.filters.media_subviews, { tv: 'episodes' });
});

test('the Not Yet Rated preset is a completed, unrated, last-watched library row', () => {
  const row = newRow(all, 'not_yet_rated', 'c', { notYetRated: 'Not Yet Rated' });
  assert.equal(row.row_type, 'library_query');
  assert.equal(row.custom_title, 'Not Yet Rated');
  assert.deepEqual([row.sort_by, row.direction], ['end_date', 'desc']);
  assert.deepEqual(row.filters.media_types, ['movie', 'tv']);
  assert.deepEqual(row.filters.media_subviews, { tv: 'seasons' });
  assert.deepEqual(row.filters.status, ['Completed']);
  assert.equal(row.filters.rating, 'not_rated');
  assert.equal(row.filters.progress, 'all');
  // It saves as the ordinary editable row it is.
  const [saved] = savePayload([row]);
  assert.equal(saved.row_type, 'library_query');
  assert.equal(saved.custom_title, 'Not Yet Rated');
  assert.deepEqual(saved.filters, row.filters);
});

test('the Upcoming preset lists tracked titles with a date ahead, soonest first', () => {
  const row = newRow(all, 'upcoming', 'u', { upcoming: 'Upcoming' });
  assert.equal(row.row_type, 'library_query');
  assert.equal(row.custom_title, 'Upcoming');
  assert.deepEqual([row.sort_by, row.direction], ['upcoming', 'asc']);
  assert.deepEqual(row.filters.media_types, ['movie', 'tv']);
  assert.deepEqual(row.filters.status, ['Planning', 'In progress', 'Completed']);
  assert.equal(row.filters.release, 'upcoming');
});

test('the Not Yet Rated preset respects the enabled media types', () => {
  const section = { ...all, available_media_types: ['movie', 'music'] };
  const row = newRow(section, 'not_yet_rated', 'd', { notYetRated: 'Not Yet Rated' });
  assert.deepEqual(row.filters.media_types, ['movie']);
  assert.equal(row.filters.media_subviews, undefined);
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

test('the unified filter menu lists Status beside the other fields, once each', () => {
  const section = { media_type: 'movie', filter_fields: [
    { key: 'status', label: 'Status', options: statusOptions },
    { key: 'rating', label: 'Rating', options: [{ value: 'all', label: 'All' }, { value: 'rated', label: 'Rated' }] },
  ] };
  assert.deepEqual(filterMenuFields(section).map(field => field.key), ['status', 'rating']);

  const mixed = { media_type: 'all', filter_fields: [
    { key: 'media_types', label: 'Media types', options: [
      { value: 'tv', label: 'TV Shows', subviews: [{ value: 'shows', label: 'Shows' }] },
      { value: 'movie', label: 'Movies', subviews: [] },
    ] },
    { key: 'status', label: 'Status', options: statusOptions },
  ] };
  // Server order is kept, the media display level is appended, and no field repeats.
  assert.deepEqual(
    filterMenuFields(mixed).map(field => field.key),
    ['media_types', 'status', 'media_subview:tv'],
  );
});

test('Status is a multi-value field in the unified editor and never disturbs other filters', () => {
  const section = { media_type: 'movie', filter_fields: [
    { key: 'status', label: 'Status', options: statusOptions },
  ] };
  const row = { filters: { status: ['In progress'], rating: 'rated' } };
  assert.equal(fieldSelectionLabel(section, row, 'status', copy), 'In Progress');
  assert.equal(isOptionSelected(row, 'status', 'all'), false);
  assert.equal(isOptionSelected(row, 'status', 'In progress'), true);

  // Toggling a status stays in the level and leaves Rating alone.
  assert.equal(applyFilter(row, 'status', 'Completed'), false);
  assert.deepEqual(row.filters.status, ['In progress', 'Completed']);
  assert.equal(row.filters.rating, 'rated');
  assert.equal(fieldSelectionLabel(section, row, 'status', copy), '2 Statuses');
  assert.equal(isOptionSelected(row, 'status', 'Completed'), true);

  // Toggling it off keeps the first status; All clears statuses only.
  applyFilter(row, 'status', 'Completed');
  assert.deepEqual(row.filters.status, ['In progress']);
  applyFilter(row, 'status', 'all');
  assert.deepEqual(row.filters.status, []);
  assert.equal(row.filters.rating, 'rated');
  assert.equal(fieldSelectionLabel(section, row, 'status', copy), 'All');
  assert.equal(isOptionSelected(row, 'status', 'all'), true);
});

test('a single-value choice sends the editor back to the field list, statuses kept', () => {
  const row = { filters: { status: ['In progress', 'Completed'], rating: 'all', progress: 'not_caught_up' } };
  assert.equal(applyFilter(row, 'rating', 'rated'), true);
  assert.equal(row.filters.rating, 'rated');
  assert.deepEqual(row.filters.status, ['In progress', 'Completed']);
  assert.equal(row.filters.progress, 'not_caught_up');
});

test('clearing every filter keeps the media selection and display levels', () => {
  const section = { media_type: 'all', filter_fields: [
    { key: 'status', label: 'Status', options: statusOptions },
    { key: 'media_types', label: 'Media types', options: [{ value: 'tv', label: 'TV Shows' }] },
  ] };
  const row = { filters: {
    status: ['In progress'], rating: 'rated', tag: ['favourite'], tag_mode: 'or',
    media_types: ['tv'], media_subviews: { tv: 'episodes' },
  } };
  clearFilters(section, row);
  assert.deepEqual(row.filters.status, []);
  assert.equal(row.filters.rating, 'all');
  assert.deepEqual(row.filters.tag, []);
  assert.deepEqual(row.filters.media_types, ['tv']);
  assert.deepEqual(row.filters.media_subviews, { tv: 'episodes' });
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

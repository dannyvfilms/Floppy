import test from 'node:test';
import assert from 'node:assert/strict';
import {
  applyGameGroupFilterIntent, defaultGameGroupFilters, gameGroupFilterState,
  gameGroupHref, gameGroupQuery, gameGroupServerSort, normalizeGameGroupFilters,
} from '../frontend/ui/gameGroupFilters.js';

test('server sort and library flag map to the controlled toolbar state and back', () => {
  assert.deepEqual(gameGroupFilterState({ sort: 'release_asc' }), defaultGameGroupFilters());
  assert.deepEqual(gameGroupFilterState({ sort: 'release_desc', libraryOnly: true }),
    { sort: 'release', direction: 'desc', fields: { library: 'collected' } });
  assert.deepEqual(gameGroupFilterState({ sort: 'title' }), { sort: 'title', direction: 'asc', fields: { library: 'all' } });
  assert.deepEqual(gameGroupFilterState({ sort: 'title_desc' }), { sort: 'title', direction: 'desc', fields: { library: 'all' } });
  assert.equal(gameGroupServerSort({ sort: 'release', direction: 'asc' }), 'release_asc');
  assert.equal(gameGroupServerSort({ sort: 'release', direction: 'desc' }), 'release_desc');
  assert.equal(gameGroupServerSort({ sort: 'title', direction: 'asc' }), 'title');
  assert.equal(gameGroupServerSort({ sort: 'title', direction: 'desc' }), 'title_desc');
  assert.equal(gameGroupServerSort(gameGroupFilterState({ sort: 'title_desc' })), 'title_desc');
  assert.deepEqual(normalizeGameGroupFilters({ sort: 'bogus', direction: 'sideways', fields: { library: 'nope' } }),
    defaultGameGroupFilters());
});

test('FilterBar intents update one value and clear restores the defaults', () => {
  const start = defaultGameGroupFilters();
  const byTitle = applyGameGroupFilterIntent(start, { type: 'set', key: 'sort', value: 'title' });
  assert.deepEqual(byTitle, { sort: 'title', direction: 'asc', fields: { library: 'all' } });
  const byDirection = applyGameGroupFilterIntent(byTitle, { type: 'set', key: 'direction', value: 'desc' });
  assert.equal(gameGroupServerSort(byDirection), 'title_desc');
  const collected = applyGameGroupFilterIntent(byDirection, { type: 'field', key: 'library', value: 'collected' });
  assert.deepEqual(collected.fields, { library: 'collected' });
  assert.deepEqual(applyGameGroupFilterIntent(collected, { type: 'clear' }), defaultGameGroupFilters());
  assert.deepEqual(applyGameGroupFilterIntent(collected, { type: 'clearField', key: 'library' }).fields, { library: 'all' });
  assert.deepEqual(applyGameGroupFilterIntent(start, { type: 'set', key: 'status', value: 'Completed' }), start);
});

test('defaults stay off the query and URL, non-defaults serialize once', () => {
  assert.deepEqual(gameGroupQuery(defaultGameGroupFilters()), {});
  assert.equal(gameGroupHref('/franchise/igdb/1021/gta', defaultGameGroupFilters()), '/franchise/igdb/1021/gta');
  const filtered = { sort: 'title', direction: 'desc', fields: { library: 'collected' } };
  assert.deepEqual(gameGroupQuery(filtered), { sort: 'title_desc', library_only: 'true' });
  assert.equal(gameGroupHref('/collection/igdb/88/x', filtered),
    '/collection/igdb/88/x?sort=title_desc&library_only=true');
  assert.equal(gameGroupHref('/franchise/igdb/1021/gta', { sort: 'release', direction: 'desc' }, { page: 2 }),
    '/franchise/igdb/1021/gta?sort=release_desc&page=2');
  assert.equal(gameGroupHref('/franchise/igdb/1021/gta', defaultGameGroupFilters(), { page: 1 }),
    '/franchise/igdb/1021/gta');
});

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applySearchFilter, personOptions, searchFilterParams } from '../frontend/ui/searchFilters.js';

const bar = () => ({
  filters: {
    sort: 'popularity', direction: 'desc', modes: { people: 'and' },
    fields: { people: [], genre: '', releaseYear: '', certification: '', adultMode: 'default' },
  },
  options: { sections: [{ key: 'people', type: 'multi', lookup: true, options: [] }] },
});

test('defaults add nothing to the URL', () => {
  assert.deepEqual(searchFilterParams(bar().filters), {});
  assert.deepEqual(searchFilterParams(undefined), {});
});

test('a looked-up person keeps their name and can be removed', () => {
  const keanu = { value: '6384', label: 'Keanu Reeves' };
  const picked = applySearchFilter(bar(), { type: 'toggleField', key: 'people', value: '6384', option: keanu });
  assert.deepEqual(picked.options.sections[0].options, [keanu]);
  assert.deepEqual(searchFilterParams(picked.filters), { people: '6384' });
  const removed = applySearchFilter(picked, { type: 'toggleField', key: 'people', value: '6384', option: keanu });
  assert.deepEqual(searchFilterParams(removed.filters), {});
});

test('any or all only counts with two people', () => {
  const any = applySearchFilter(bar(), { type: 'fieldMode', key: 'people', value: 'or' });
  any.filters.fields = { ...any.filters.fields, people: ['1'] };
  assert.deepEqual(searchFilterParams(any.filters), { people: '1' });
  any.filters.fields = { ...any.filters.fields, people: ['1', '2'] };
  assert.deepEqual(searchFilterParams(any.filters), { people: '1,2', people_mode: 'or' });
});

test('title sorts A to Z first, and clearing keeps the sort', () => {
  const sorted = applySearchFilter(bar(), { type: 'set', key: 'sort', value: 'title' });
  const filtered = applySearchFilter(sorted, { type: 'field', key: 'genre', value: 'Action' });
  assert.deepEqual(searchFilterParams(filtered.filters), { genre: 'Action', sort: 'title', direction: 'asc' });
  assert.deepEqual(searchFilterParams(applySearchFilter(filtered, { type: 'clear' }).filters), { sort: 'title', direction: 'asc' });
});

test('people become options with what they are known for', () => {
  assert.deepEqual(personOptions({ people: [{ person_id: 6384, name: 'Keanu Reeves', known_for: ['The Matrix'] }] }),
    [{ value: '6384', label: 'Keanu Reeves', detail: 'The Matrix' }]);
});

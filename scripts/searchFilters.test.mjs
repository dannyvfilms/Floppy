import assert from 'node:assert/strict';
import { test } from 'node:test';
import { build } from 'esbuild';
import { applySearchFilter, personOptions, searchFilterParams } from '../frontend/ui/searchFilters.js';

const bar = () => ({
  filters: {
    statuses: [], sort: 'popularity', direction: 'desc', modes: { people: 'and' },
    fields: { people: [], genre: '', releaseYear: '', certification: '', adultMode: 'default' },
  },
  options: { sorts: [{ value: 'popularity' }, { value: 'title' }], sections: [{ key: 'people', type: 'multi', lookup: true, options: [] }] },
});

test('defaults add nothing to the URL', () => {
  assert.deepEqual(searchFilterParams(bar()), {});
  assert.deepEqual(searchFilterParams(undefined), {});
});

test('a looked-up person keeps their name and can be removed', () => {
  const keanu = { value: '6384', label: 'Keanu Reeves' };
  const picked = applySearchFilter(bar(), { type: 'toggleField', key: 'people', value: '6384', option: keanu });
  assert.deepEqual(picked.options.sections[0].options, [keanu]);
  assert.deepEqual(searchFilterParams(picked), { people: '6384' });
  const removed = applySearchFilter(picked, { type: 'toggleField', key: 'people', value: '6384', option: keanu });
  assert.deepEqual(searchFilterParams(removed), {});
});

test('any or all only counts with two people', () => {
  const any = applySearchFilter(bar(), { type: 'fieldMode', key: 'people', value: 'or' });
  any.filters.fields = { ...any.filters.fields, people: ['1'] };
  assert.deepEqual(searchFilterParams(any), { people: '1' });
  any.filters.fields = { ...any.filters.fields, people: ['1', '2'] };
  assert.deepEqual(searchFilterParams(any), { people: '1,2', people_mode: 'or' });
});

test('title sorts A to Z first, and clearing keeps the sort', () => {
  const sorted = applySearchFilter(bar(), { type: 'set', key: 'sort', value: 'title' });
  const filtered = applySearchFilter(sorted, { type: 'field', key: 'genre', value: 'Action' });
  assert.deepEqual(searchFilterParams(filtered), { genre: 'Action', sort: 'title', direction: 'asc' });
  assert.deepEqual(searchFilterParams(applySearchFilter(filtered, { type: 'clear' })), { sort: 'title', direction: 'asc' });
});

test('people become options with what they are known for', () => {
  assert.deepEqual(personOptions({ people: [{ person_id: 6384, name: 'Keanu Reeves', known_for: ['The Matrix'] }] }),
    [{ value: '6384', label: 'Keanu Reeves', detail: 'The Matrix' }]);
});

test('statuses combine, and the default sort is whichever the server lists first', () => {
  const typed = { ...bar(), options: { ...bar().options, sorts: [{ value: 'match' }, { value: 'popularity' }] } };
  typed.filters.sort = 'match';
  assert.deepEqual(searchFilterParams(typed), {});
  const popular = applySearchFilter(typed, { type: 'set', key: 'sort', value: 'popularity' });
  const one = applySearchFilter(popular, { type: 'toggle', key: 'statuses', value: 'Completed' });
  const two = applySearchFilter(one, { type: 'toggle', key: 'statuses', value: 'Dropped' });
  assert.deepEqual(searchFilterParams(two), { status: 'Completed,Dropped', sort: 'popularity' });
  assert.deepEqual(searchFilterParams(applySearchFilter(two, { type: 'toggle', key: 'statuses', value: 'Completed' })),
    { status: 'Dropped', sort: 'popularity' });
  assert.deepEqual(searchFilterParams(applySearchFilter(two, { type: 'clear' })), { sort: 'popularity' });
});

test('a person found by name shows what they are known for', async () => {
  const { outputFiles: [{ text }] } = await build({
    stdin: { contents: "export { withPersonCards } from './frontend/ui/searchRows';", resolveDir: process.cwd() },
    bundle: true, write: false, format: 'esm', platform: 'browser', jsx: 'automatic', loader: { '.js': 'jsx' },
    alias: { 'react-native': 'react-native-web' },
  });
  const { withPersonCards } = await import(`data:text/javascript;base64,${Buffer.from(text).toString('base64')}`);
  const { items } = withPersonCards({ items: [{ id: 'person:1', person: {
    name: 'Jane Star', cardLines: [{ parts: [{ text: 'Acting' }], dormant: true }, { parts: [{ text: 'Alpha' }] }],
  } }] });
  assert.equal(items[0].card.title, 'Jane Star');
  assert.deepEqual(items[0].card.lines.map(line => [line.parts[0].text, line.dormant]), [['Acting', true], ['Alpha', false]]);
});

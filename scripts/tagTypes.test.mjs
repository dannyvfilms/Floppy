import assert from 'node:assert/strict';
import { test } from 'node:test';
import { startingType, tagLabel, tagsOfType, typeOptions, typeSummary } from '../frontend/ui/tagTypes.js';

const tags = [
  { id: 1, name: 'ost', displayName: 'Film scores', mediaTypes: ['music', 'movie'] },
  { id: 2, name: 'couch', mediaTypes: ['game'] },
  { id: 3, name: 'new', mediaTypes: [] },
];

test('the display name replaces the raw name only when set', () => {
  assert.deepEqual(tags.map(tagLabel), ['Film scores', 'couch', 'new']);
});

test('a picker starts on the item type when a tag uses it', () => {
  assert.equal(startingType(tags, 'music'), 'music');
  assert.equal(startingType(tags, 'book'), 'all');
  assert.equal(startingType(tags, undefined), 'all');
});

test('filtering keeps tags already on the item', () => {
  assert.deepEqual(tagsOfType(tags, 'music').map(tag => tag.id), [1]);
  assert.deepEqual(tagsOfType(tags, 'music', new Set([2])).map(tag => tag.id), [1, 2]);
  assert.equal(tagsOfType(tags, 'all').length, 3);
});

test('options list only the types in use', () => {
  assert.deepEqual(typeOptions(tags).map(option => option.value), ['all', 'game', 'movie', 'music']);
});

test('the summary stays short', () => {
  assert.equal(typeSummary(['music', 'movie', 'game', 'tv']), 'Music, Movies +2');
});

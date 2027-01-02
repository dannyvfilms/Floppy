import assert from 'node:assert/strict';
import { test } from 'node:test';
import { orderLanguageOptions } from '../frontend/ui/discoverLanguages.mjs';
import { pinDropdownOptions, searchDropdownOptions } from '../frontend/ui/dropdownMetrics.js';

const options = [
  { value: 'fr', label: 'French' }, { value: 'da', label: 'Danish' },
  { value: 'en', label: 'English' }, { value: 'ja', label: 'Japanese' },
];
const values = list => list.map(option => option.value);

test('the device language leads, the rest is alphabetical', () => {
  assert.deepEqual(values(orderLanguageOptions(options, ['en-GB', 'fr'])), ['en', 'da', 'fr', 'ja']);
  assert.deepEqual(values(orderLanguageOptions(options, undefined)), ['da', 'en', 'fr', 'ja']);
  assert.deepEqual(values(orderLanguageOptions(options, ['xx'])), ['da', 'en', 'fr', 'ja']);
});

test('selected languages come before the device language, and search keeps that order', () => {
  const listed = pinDropdownOptions(orderLanguageOptions(options, ['en']), ['ja', 'fr']);
  assert.deepEqual(values(listed), ['fr', 'ja', 'en', 'da']);
  assert.deepEqual(values(searchDropdownOptions(listed, 'an')), ['ja', 'da']);
});

import assert from 'node:assert/strict';
import test from 'node:test';
import {
  normalizeRelatedMode, relatedCategoryForSection, relatedModeOptions,
  selectRelatedSections, selectSteamDlcs,
} from '../frontend/ui/relatedTitleModel.js';

const book = sections => ({ sections, mediaType: 'book', supportedCategories: ['series', 'other_editions'] });
const series = { id: 'The Wheel of Time', label: 'The Wheel of Time', items: [{ key: 'a' }] };
const editions = { id: 'other_editions', label: 'Other Editions', items: [{ key: 'b' }] };

test('provider-named book sections normalize to the series category', () => {
  assert.equal(relatedCategoryForSection(series, 'book'), 'series');
  assert.equal(relatedCategoryForSection({ id: 'Some Collection' }, 'movie'), 'collections');
  assert.equal(relatedCategoryForSection({ id: 'dlcs' }, 'game'), 'dlcs');
  assert.equal(relatedCategoryForSection({ id: 'x', category: 'expansions' }, 'game'), 'expansions');
});

test('options keep a supported-but-absent mode selectable', () => {
  assert.deepEqual(relatedModeOptions(book([editions])), ['all', 'series', 'other_editions']);
  assert.deepEqual(relatedModeOptions({ sections: [], steamDlcs: [{ url: 'u' }] }), ['all', 'dlcs']);
});

test('a valid but unavailable mode suppresses sections instead of falling back to All', () => {
  assert.deepEqual(selectRelatedSections([editions], 'series', 'book'), []);
  assert.deepEqual(selectRelatedSections([series, editions], 'series', 'book'), [series]);
  assert.deepEqual(selectRelatedSections([series, editions], 'all', 'book'), [series, editions]);
  assert.deepEqual(selectSteamDlcs([{ url: 'u' }], 'other_editions'), []);
  assert.deepEqual(selectSteamDlcs([{ url: 'u' }], 'dlcs'), [{ url: 'u' }]);
});

test('unknown stored modes default to All; recommendations stay independent', () => {
  const options = relatedModeOptions(book([series, editions]));
  assert.equal(normalizeRelatedMode('nonsense', options), 'all');
  assert.equal(normalizeRelatedMode('series', options), 'series');
  const recs = { id: 'recommendations', items: [{ key: 'r' }] };
  assert.deepEqual(selectRelatedSections([recs, editions], 'series', 'book'), [recs]);
  assert.equal(relatedModeOptions(book([recs, editions])).includes('recommendations'), false);
});

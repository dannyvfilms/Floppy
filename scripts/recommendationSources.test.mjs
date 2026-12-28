import test from 'node:test';
import assert from 'node:assert/strict';
import { pickRecommendationSource, recommendationSources } from '../frontend/ui/recommendationSources.js';

const section = (id, count = 1) => ({ id, items: Array(count).fill({}) });

test('only sources with titles are offered, TMDB first', () => {
  assert.deepEqual(recommendationSources([section('trakt_recommendations'), section('recommendations')]).map(s => s.value), ['tmdb', 'trakt']);
  assert.deepEqual(recommendationSources([section('recommendations'), section('trakt_recommendations', 0)]).map(s => s.value), ['tmdb']);
});

test('the saved source wins when the title has it, else the first one', () => {
  const both = recommendationSources([section('recommendations'), section('trakt_recommendations')]);
  assert.equal(pickRecommendationSource(both, undefined).value, 'tmdb');
  assert.equal(pickRecommendationSource(both, 'trakt').value, 'trakt');
  assert.equal(pickRecommendationSource(both.slice(0, 1), 'trakt').value, 'tmdb');
  assert.equal(pickRecommendationSource(recommendationSources([section('trakt_recommendations')]), 'tmdb').value, 'trakt');
});

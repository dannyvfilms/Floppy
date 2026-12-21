import assert from 'node:assert/strict';
import test from 'node:test';
import { mergeRankings, mergeStory, mergeStreaks, missingStoryScope } from '../frontend/ui/statisticsDeferred.mjs';

test('a loaded interest mode joins the page rankings once', () => {
  const rankings = { interests: { genres: { tv: [1] } }, contributorRows: { a: 1 } };
  const results = new Map([['interests:top:studios', {
    mode: 'studios', rating: false, groups: { tv: [2] }, contributorRows: { b: 2 },
  }]]);
  const merged = mergeRankings(rankings, results);
  assert.deepEqual(merged.interests, { genres: { tv: [1] }, studios: { tv: [2] } });
  assert.deepEqual(merged.contributorRows, { a: 1, b: 2 });
  assert.equal(mergeRankings(rankings, new Map()), rankings);
});

test('rating modes fill the rating fields', () => {
  const results = new Map([['interests:rating:years', {
    mode: 'years', rating: true, groups: { movie: [3] }, contributorRows: { c: 3 },
  }]]);
  const merged = mergeRankings({ interests: {} }, results);
  assert.deepEqual(merged.ratingInterests, { years: { movie: [3] } });
  assert.deepEqual(merged.ratingContributorRows, { c: 3 });
});

test('a type story is merged and requested only while missing', () => {
  const story = { byScope: { all: [1] }, deferredScopes: ['tv'] };
  assert.equal(missingStoryScope(story, ['tv']), 'tv');
  assert.equal(missingStoryScope(story, ['tv', 'movie']), null);
  assert.equal(missingStoryScope(story, []), null);
  const merged = mergeStory(story, new Map([['story:tv', { scope: 'tv', observations: [2] }]]));
  assert.deepEqual(merged.byScope, { all: [1], tv: [2] });
  assert.equal(missingStoryScope(merged, ['tv']), null);
});

test('streak rows read later replace the marker once', () => {
  const insights = { streaks: { by_type: { video: { rankings_deferred: true, label: 'Videos' }, tv: { rankings: { title: [1] } } } } };
  const results = new Map([['streak:video', { kind: 'video', rankings: { channel: [2] } }]]);
  const merged = mergeStreaks(insights, results);
  assert.deepEqual(merged.streaks.by_type.video, { rankings_deferred: false, label: 'Videos', rankings: { channel: [2] } });
  assert.equal(merged.streaks.by_type.tv, insights.streaks.by_type.tv);
  assert.equal(mergeStreaks(insights, new Map()), insights);
  assert.equal(mergeStreaks(undefined, results), undefined);
});

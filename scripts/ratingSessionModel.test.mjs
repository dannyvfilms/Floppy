import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  COMPARE_START, compareAnswer, compareDone, compareSuggestion, compareTarget, draftBody, draftFor, draftScore,
  fromDisplay, mergeRows, nextOffset, previousBody, sameRating, scoreLabel, setCriterion, setOverall, toDisplay,
  toggleHalf, typeDigit,
} from '../frontend/ui/ratingSessionModel.js';

const ten = { max: 10, custom: null };
const five = { max: 5, custom: null };
const custom = { max: 10, custom: { id: 1, criteria: [
  { id: 'story', min: 1, max: 10, weight: 1 }, { id: 'sound', min: 0, max: 100, weight: 1 },
] } };

test('scores convert to and from the scale the viewer uses', () => {
  assert.equal(toDisplay(7, five), 3.5);
  assert.equal(fromDisplay(3.5, five), 7);
  assert.equal(scoreLabel(8, ten), '8');
  assert.equal(scoreLabel(8, custom), '8.0');
  assert.equal(scoreLabel(null, ten), '');
});

test('a digit scores a star scale, with 0 as ten', () => {
  const range = { min: 1, max: 10 };
  assert.deepEqual(typeDigit(range, '', 8), { value: 8, complete: true });
  assert.deepEqual(typeDigit(range, '', 0), { value: 10, complete: true });
  assert.equal(typeDigit({ min: 1, max: 5 }, '', 7), null);
  assert.equal(typeDigit({ min: 1, max: 5 }, '', 0), null);
});

test('a wide range joins digits and waits while another could follow', () => {
  const range = { min: 0, max: 100 };
  assert.deepEqual(typeDigit(range, '', 8), { value: 8, complete: false });
  assert.deepEqual(typeDigit(range, 8, 5), { value: 85, complete: true });
  assert.deepEqual(typeDigit(range, 10, 0), { value: 100, complete: true });
  assert.deepEqual(typeDigit(range, 85, 3), { value: 3, complete: false });
  assert.deepEqual(typeDigit({ min: 0, max: 10 }, 1, 0), { value: 10, complete: true });
});

test('half points toggle and stay inside the range', () => {
  assert.equal(toggleHalf({ min: 1, max: 10 }, 7), 7.5);
  assert.equal(toggleHalf({ min: 1, max: 10 }, 7.5), 7);
  assert.equal(toggleHalf({ min: 1, max: 10 }, 10), 10);
  assert.equal(toggleHalf({ min: 1, max: 10 }, ''), '');
});

test('criteria work out the score, and a whole score replaces it', () => {
  let draft = setCriterion(draftFor({ score: null }, custom), 'story', 10);
  draft = setCriterion(draft, 'sound', 60);
  assert.equal(draftScore(draft, custom), 8);
  assert.deepEqual(draftBody(draft, custom), { criteria: { story: 10, sound: 60 }, score_is_manual: false, score: 8 });
  draft = setOverall(draft, 6.5, custom);
  assert.equal(draftScore(draft, custom), 6.5);
  assert.deepEqual(draftBody(draft, custom), { criteria: { story: 10, sound: 60 }, score_is_manual: true, score: 6.5 });
  assert.equal(draftScore(setOverall(draft, null, custom), custom), 8);
});

test('undo sends back exactly what the title had', () => {
  assert.deepEqual(previousBody({ score: null }, ten), { score: null });
  assert.deepEqual(previousBody({ score: null }, custom), { criteria: {}, score: null });
  const row = { score: 8, criteria: { values: { story: 10, sound: 60 }, manual: false } };
  assert.deepEqual(previousBody(row, custom), { criteria: { story: 10, sound: 60 }, score_is_manual: false, score: 8 });
  assert.equal(sameRating(draftFor(row, custom), row, custom), true);
  assert.equal(sameRating(setCriterion(draftFor(row, custom), 'story', 9), row, custom), false);
  assert.equal(sameRating(draftFor({ score: 7 }, ten), { score: 7 }, ten), true);
});

test('comparisons narrow to a score that agrees with every answer', () => {
  let state = compareAnswer(COMPARE_START, 'more', { item_id: 1, score: 6 });
  assert.equal(compareTarget(state), 8);
  state = compareAnswer(state, 'less', { item_id: 2, score: 8 });
  assert.equal(compareDone(state), false);
  state = compareAnswer(state, 'less', { item_id: 3, score: 7 });
  assert.equal(compareDone(state), true);
  assert.equal(compareSuggestion(state, ten), 6.5);
  // The result shows the titles it lies between.
  assert.equal(state.lowTitle.item_id, 1);
  assert.equal(state.highTitle.item_id, 3);
  assert.deepEqual(state.seen, [1, 2, 3]);
  const same = compareAnswer(COMPARE_START, 'same', { item_id: 4, score: 7 });
  assert.equal(compareDone(same), true);
  assert.equal(compareSuggestion(same, ten), 7);
});

test('a skipped comparison asks again without counting', () => {
  const state = compareAnswer(COMPARE_START, 'skip', { item_id: 1, score: 6 });
  assert.equal(state.asked, 0);
  assert.equal(compareDone(state, true), false);
  assert.deepEqual(state.seen, [1]);
});

test('the next page starts after the titles the server still lists', () => {
  const rows = [{ id: 'a', score: 7 }, { id: 'b', score: 7 }, { id: 'c', score: 7 }];
  assert.equal(nextOffset(rows, { a: 8 }, { state: 'unrated' }), 2);
  assert.equal(nextOffset(rows, { a: 8 }, { state: 'rated' }), 3);
  assert.equal(nextOffset(rows, { a: 8 }, { state: 'rated', score_min: 7, score_below: 8 }), 2);
  assert.deepEqual(mergeRows(rows, [{ id: 'c' }, { id: 'd' }]).map(row => row.id), ['a', 'b', 'c', 'd']);
});

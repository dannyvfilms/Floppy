import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  comparisonSize, COMPARE_START, compareAnswer, compareConfidence, compareDone, compareNeighbours, compareQuery, compareSuggestion,
  confidenceLabel, draftBody, draftFor, draftScore, fromDisplay, mergeRows, nextOffset, previousBody, sameRating, scoreLabel, setCriterion, setOverall, toDisplay,
  starFill, starPick, toggleHalf, typeDigit,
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

const start = { ...COMPARE_START, middle: 7.5 };
const titled = (score, id = score) => ({ item_id: id, title: `T${id}`, score });
/** Answers given in turn, each as [answer, the other title's score]. */
const after = (...answers) => answers.reduce((state, [value, score], index) => compareAnswer(state, value, titled(score, index + 1)), start);

/** Runs a whole comparison for someone whose real score is `truth`, against a library rated in half points. */
function session(truth, scores = Array.from({ length: 160 }, (_, index) => 2 + (index % 17) / 2)) {
  const titles = scores.map((score, index) => titled(score, index + 1));
  let state = start;
  const confidence = [];
  for (let turn = 0; turn < 40 && !compareDone(state); turn += 1) {
    const query = compareQuery(state);
    const [anchor] = titles.filter(item => !state.seen.includes(item.item_id)
      && (query.low == null || item.score > query.low) && (query.high == null || item.score < query.high))
      .sort((a, b) => Math.abs(a.score - query.score) - Math.abs(b.score - query.score));
    if (!anchor) {
      if (!query.probe) break;
      state = query.probe === 'wide' ? { ...state, wide: state.wide + 1 } : { ...state, [query.probe]: true };
      continue;
    }
    const gap = truth - anchor.score;
    state = compareAnswer({ ...state, probe: query.probe }, gap > 0.5 ? 'more' : gap < -0.5 ? 'less' : 'same', anchor);
    confidence.push(compareConfidence(state));
  }
  return { state, confidence };
}

test('the first question starts from the middle rating, or leaves it to the server', () => {
  assert.deepEqual(compareQuery(COMPARE_START), {});
  assert.deepEqual(compareQuery(start), { score: 7.5 });
});

test('"about the same" on the first question is weak evidence, tested against something better, then worse', () => {
  let state = after(['same', 7]);
  assert.equal(compareDone(state), false);
  assert.equal(confidenceLabel(compareConfidence(state)), 'Low');
  assert.ok(compareConfidence(state) < compareConfidence(after(['more', 7], ['less', 8])) / 2);
  assert.deepEqual(compareQuery(state), { probe: 'noAbove', score: 8, low: 7.4 });
  state = compareAnswer(state, 'less', titled(8));
  assert.equal(compareDone(state), false);
  assert.deepEqual(compareQuery(state), { probe: 'noBelow', score: 6, high: 6.6 });
  state = compareAnswer(state, 'more', titled(6));
  // With the tie settled and three answers in, the next question reaches farther out.
  assert.equal(compareQuery(state).probe, 'wide');
  assert.equal(compareSuggestion(state, ten), 7);
});

test('a tie that does not hold up moves the rating instead of locking it', () => {
  const state = after(['same', 7], ['more', 8]);
  assert.ok(compareSuggestion(state, ten) >= 8);
  // Beating the better title already answers the question below the tie.
  assert.equal(compareQuery(state).probe, undefined);
});

test('ties in a row keep testing upwards and settle between them', () => {
  const state = after(['same', 7], ['same', 8]);
  assert.equal(compareQuery(state).score, 9);
  assert.ok([7, 8].includes(compareSuggestion(state, ten)));
  assert.equal(compareSuggestion(state, { ...ten, decimals: true }), 7.5);
  assert.equal(compareDone(state), false);
});

test('a tie with nothing better or worse to try moves on', () => {
  const state = { ...after(['same', 7]), noAbove: true, noBelow: true };
  assert.equal(compareQuery(state).probe, undefined);
  assert.equal(compareQuery(after(['same', 10])).probe, 'noBelow');
  assert.equal(compareQuery(after(['same', 0])).probe, 'noAbove');
});

test('confidence fills in steps, never in a leap, and the rating ends close to the truth', () => {
  for (const truth of [2.5, 4, 5.5, 6, 7, 7.5, 8, 9, 10]) {
    const { state, confidence } = session(truth);
    assert.ok(confidence.length >= 6 && confidence.length <= 10, `${truth}: ${confidence.length} answers`);
    confidence.forEach((value, index) => {
      const step = value - (confidence[index - 1] || 0);
      assert.ok(step > 0.02 && step < 0.35, `${truth}: answer ${index + 1} moved it by ${step.toFixed(2)}`);
    });
    assert.ok(confidence[0] < 0.2 && confidence[2] < 0.6);
    assert.ok(Math.abs(compareSuggestion(state, ten) - truth) <= 0.5, `${truth} became ${compareSuggestion(state, ten)}`);
  }
});

test('a few answers in, it asks about a title well above or below, then carries on', () => {
  const state = after(['more', 6], ['less', 8], ['less', 7.5]);
  const query = compareQuery(state);
  assert.equal(query.probe, 'wide');
  assert.ok(query.low >= compareSuggestion(state, ten) + 1 || query.high <= compareSuggestion(state, ten) - 1, JSON.stringify(query));
  const answered = compareAnswer({ ...state, probe: 'wide' }, 'less', titled(query.score, 9));
  assert.equal(answered.wide, 1);
  assert.equal(compareQuery(answered).probe, undefined);
});

test('running out of titles ends it honestly, with low confidence', () => {
  const { state, confidence } = session(7, [7]);
  assert.equal(confidence.length, 1);
  assert.equal(compareDone(state, true), true);
  assert.equal(confidenceLabel(compareConfidence(state)), 'Low');
});

test('one answer that contradicts the rest does not break the rating', () => {
  const state = after(['more', 6], ['less', 8], ['more', 9], ['less', 8], ['more', 6.5]);
  const score = compareSuggestion(state, ten);
  assert.ok(score > 6.5 && score < 9);
});

test('the rating agrees with consistent answers and uses the viewer\'s steps', () => {
  const state = after(['more', 6], ['less', 8], ['less', 7]);
  // Whole stars by default, tenths with decimals, halves for a custom scale's result.
  assert.equal(compareSuggestion(state, ten), 6);
  assert.equal(compareSuggestion(state, five) % 2, 0);
  // An answer about a title rated 7.5 never pulls a whole-star suggestion onto a half.
  assert.equal(compareSuggestion(after(['more', 7.5]), ten) % 1, 0);
  assert.equal(compareSuggestion(after(['less', 6.5]), ten) % 1, 0);
  const tenth = compareSuggestion(state, { ...ten, decimals: true });
  assert.ok(tenth > 6 && tenth < 7 && Math.round(tenth * 10) === tenth * 10, `${tenth}`);
  assert.equal(compareSuggestion(state, custom), 6.5);
  const { below, match, above } = compareNeighbours(state, 6.5);
  assert.deepEqual([below.score, match, above.score], [6, null, 7]);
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

test('a comparison fits a small phone screen without scrolling', () => {
  const duo = comparisonSize({ width: 363, height: 685 });
  // The rating sits under the pair, so the closed Duo takes the smallest posters.
  assert.ok(duo.poster >= 130 && duo.poster * 1.5 + 480 <= 685);
  assert.ok(duo.poster * 2 + 12 <= 363);
  // The open Duo has a wider comparison pane but the same short height.
  const open = comparisonSize({ width: 520, height: 669, split: true });
  assert.ok(open.poster * 1.5 + 340 <= 669 && open.poster * 2 + 24 <= 520);
  assert.equal(comparisonSize({ width: 1300, height: 900 }).wide, true);
});

test('a star picks whole, or part of it with decimals, and fills to match', () => {
  assert.equal(starPick(8, 0.1), 8);
  assert.equal(starPick(8, 0.3, 0.1), 7.3);
  assert.equal(starPick(8, 0, 0.1), 7.1);
  assert.equal(starPick(8, 0.2, 0.5), 7.5);
  // A keyboard press has no position on the star.
  assert.equal(starPick(8, -20, 0.1), 8);
  assert.equal(starPick(8, NaN, 0.1), 8);
  assert.deepEqual([7, 8, 9].map(star => starFill(star, 7.3)), [1, 0.3, 0]);
});

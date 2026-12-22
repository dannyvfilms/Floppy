// Rules for rating titles one after another, shared by web and native. Scores
// are the stored 0-10 numbers here; only labels and keys use the viewer's scale.
import {
  CRITERION_PREFIX, clampValue, computeScore, criteriaBody, criteriaValues, formatResult, formatScore, isFilled,
} from './ratingScaleModel.js';

const MAX = 10;
const round1 = value => Math.round((value + Number.EPSILON) * 10) / 10;

export const toDisplay = (score, scale) => (score == null ? null : round1(score * (scale?.max || MAX) / MAX));
export const fromDisplay = (value, scale) => (value == null ? null : round1(value * MAX / (scale?.max || MAX)));

/** A stored score as the viewer reads it; a custom scale's result always shows one decimal. */
export function scoreLabel(score, scale) {
  if (score == null) return '';
  return scale?.custom ? formatResult(score) : formatScore(toDisplay(score, scale));
}

// ----- the draft: the track form's flat values, so the criteria helpers apply unchanged -----

export function draftFor(row, scale) {
  const stored = row?.criteria;
  const draft = {
    score: row?.score ?? '',
    // Without stored criteria a score is one the person gave as a whole.
    score_is_manual: scale?.custom && row?.score != null && (!stored || stored.manual) ? '1' : '',
  };
  for (const criterion of scale?.custom?.criteria || []) {
    draft[CRITERION_PREFIX + criterion.id] = isFilled(stored?.values?.[criterion.id]) ? stored.values[criterion.id] : '';
  }
  return draft;
}

export function draftScore(draft, scale) {
  if (!scale?.custom) return isFilled(draft.score) ? Number(draft.score) : null;
  if (draft.score_is_manual && isFilled(draft.score)) return round1(Number(draft.score));
  return computeScore(scale.custom.criteria, criteriaValues(scale.custom, draft));
}

export function setCriterion(draft, id, value) {
  // Scoring a criterion goes back to the calculated result.
  return { ...draft, [CRITERION_PREFIX + id]: value ?? '', score: '', score_is_manual: '' };
}

export function setOverall(draft, score, scale) {
  if (score == null) return { ...draft, score: '', score_is_manual: '' };
  return { ...draft, score: round1(score), score_is_manual: scale?.custom ? '1' : '' };
}

/** The rating part of the request body. */
export function draftBody(draft, scale) {
  const score = draftScore(draft, scale);
  if (!scale?.custom) return { score };
  return { ...criteriaBody(scale.custom, draft), score };
}

/** The body that puts a title's earlier rating back. */
export function previousBody(row, scale) {
  if (!scale?.custom) return { score: row.score ?? null };
  if (row.score == null) return { criteria: {}, score: null };
  return draftBody(draftFor(row, scale), scale);
}

export function sameRating(draft, row, scale) {
  if (draftScore(draft, scale) !== (row?.score ?? null)) return false;
  return JSON.stringify(draftBody(draft, scale)) === JSON.stringify(previousBody(row, scale));
}

// ----- keyboard -----

/** Stars suit a range that starts at 1 or more; the rest get a number field. */
export const usesStars = criterion => Number(criterion.min) >= 1 && Number(criterion.max) <= MAX;

/**
 * What a digit does to a value: `{ value, complete }`, or null when it means nothing on this range.
 * With stars, 0 stands for 10. Other ranges join digits, and stay put while another one could follow.
 */
export function typeDigit(criterion, current, digit) {
  const max = Number(criterion.max);
  const min = Number(criterion.min);
  if (usesStars(criterion)) {
    const value = digit === 0 && max === MAX ? MAX : digit;
    return value >= min && value <= max ? { value, complete: true } : null;
  }
  const joined = isFilled(current) && Number.isInteger(Number(current)) && Number(current) > 0
    ? Number(current) * 10 + digit : digit;
  const value = joined <= max ? joined : digit;
  if (value > max) return null;
  return { value, complete: value === 0 || value * 10 > max };
}

export const toggleHalf = (criterion, current) => {
  if (!isFilled(current)) return current;
  const value = Number(current);
  return clampValue(criterion, Number.isInteger(value) ? value + 0.5 : Math.floor(value));
};

// ----- comparing: narrow a score down between titles that already have one -----

export const COMPARE_START = { low: null, high: null, seen: [], asked: 0 };

export function compareTarget({ low, high }) {
  return ((low ?? 0) + (high ?? MAX)) / 2;
}

/** `answer` is how the new title did next to `anchor`: more, same, less or skip. */
export function compareAnswer(state, answer, anchor) {
  const next = { ...state, seen: [...state.seen, anchor.item_id] };
  if (answer === 'skip') return next;
  next.asked = state.asked + 1;
  // The titles stay with their scores, so the result can show what it lies between.
  if (answer === 'more') Object.assign(next, { low: anchor.score, lowTitle: anchor });
  if (answer === 'less') Object.assign(next, { high: anchor.score, highTitle: anchor });
  if (answer === 'same') Object.assign(next, { match: anchor.score, matchTitle: anchor });
  return next;
}

/** Whether the answers settle it. `exhausted` means no rated title is left between the bounds. */
export function compareDone(state, exhausted = false) {
  if (state.match != null) return true;
  return state.asked > 0 && (exhausted || (state.high ?? MAX) - (state.low ?? 0) <= 1);
}

/** The score the answers point to, in half steps of the viewer's scale. */
export function compareSuggestion(state, scale) {
  if (state.match != null) return state.match;
  const step = MAX / (scale?.max || MAX) / 2;
  const low = state.low ?? 0;
  const high = state.high ?? MAX;
  const middle = Math.round(compareTarget(state) / step) * step;
  // Rounding must not contradict an answer.
  return round1(Math.min(high, Math.max(low, middle)));
}

// ----- the queue -----

/** Join pages without repeating a title that moved while ratings were being saved. */
export function mergeRows(rows, more) {
  const known = new Set(rows.map(row => row.id));
  return [...rows, ...more.filter(row => !known.has(row.id))];
}

/** How many loaded titles the server still lists, which is where the next page starts. */
export function nextOffset(rows, saved, query) {
  if (query.state !== 'rated') return rows.filter(row => saved[row.id] == null).length;
  const min = isFilled(query.score_min) ? Number(query.score_min) : -Infinity;
  const below = isFilled(query.score_below) ? Number(query.score_below) : Infinity;
  return rows.filter(row => {
    const score = saved[row.id] ?? row.score;
    return score >= min && score < below;
  }).length;
}

// The space between the two posters, and the column of other answers that fits there from BETWEEN up.
export const COMPARE_GAP = 28;
export const COMPARE_MIDDLE = 200;
const BETWEEN = 640;

/** How wide each poster can be so the whole question fits on screen. */
export function comparisonSize({ width, height }) {
  const wide = width >= BETWEEN;
  const across = wide ? (width - COMPARE_MIDDLE - COMPARE_GAP * 2) / 2 : (width - 12) / 2;
  const tall = (height - (wide ? 480 : 510)) * 2 / 3;
  return { width, wide, poster: Math.round(Math.min(across, wide ? 340 : 260, Math.max(tall, wide ? 200 : 130))) };
}

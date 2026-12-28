// Rules for rating titles one after another, shared by web and native. Scores
// are the stored 0-10 numbers here; only labels and keys use the viewer's scale.
import {
  CRITERION_PREFIX, clampValue, computeScore, criteriaBody, criteriaValues, formatResult, formatScore, isFilled,
} from './ratingScaleModel.js';

const MAX = 10;
const round1 = value => Math.round((value + Number.EPSILON) * 10) / 10;

export const toDisplay = (score, scale) => (score == null ? null : round1(score * (scale?.max || MAX) / MAX));
export const fromDisplay = (value, scale) => (value == null ? null : round1(value * MAX / (scale?.max || MAX)));

/** How much of star number `star` a value lights, from 0 to 1. */
export const starFill = (star, value) => Math.min(1, Math.max(0, round1(value - star + 1)));

/** The value a press picks `ratio` of the way across a star; off the star (a keyboard) is the whole star. */
export function starPick(star, ratio, unit = 1) {
  if (unit >= 1 || !(ratio >= 0 && ratio <= 1)) return star;
  return round1(star - 1 + Math.max(1, Math.ceil(ratio / unit)) * unit);
}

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

// ----- comparing: weigh a title against ones that already have a score -----
//
// Every answer is evidence, never proof: it shifts how likely each score is. One
// slip can be outvoted, and "about the same" says little until a better and a
// worse title have been tried too.

export const COMPARE_START = { answers: [], seen: [], asked: 0, middle: null, noAbove: false, noBelow: false, wide: 0 };

const COMPARE_LIMIT = 10;
const GRID = Array.from({ length: 41 }, (_, index) => index / 4);
// How far scores usually stray from the person's middle one, before any answer.
const SPREAD = 2.2;
// Titles within this many points feel about the same, give or take the blur.
const ALIKE = 0.5;
const BLUR = 0.6;
// The uncertainty, in points, at which another question would not change much.
const SURE = 0.6;
// The most one answer can add to the confidence, so it fills step by step.
const STEP = { more: 0.18, less: 0.18, same: 0.13 };
// How far past a tie a title has to be to test it, and how far still counts.
const PROBE = 1;
const PROBE_MIN = 0.4;
const PROBE_MAX = 2;
// After these many answers, ask about a title well away from the likely score,
// so a few close questions cannot box the rating in.
const WIDE_AT = [3, 6];
const WIDE = 2.5;
const WIDE_MIN = 1.5;

const curve = value => 1 / (1 + Math.exp(-value));

/** How likely an answer is when the title is really `gap` points above the other one. */
function likelihood(answer, gap) {
  const more = curve((gap - ALIKE) / BLUR);
  const less = curve((-gap - ALIKE) / BLUR);
  if (answer === 'more') return more;
  return answer === 'less' ? less : 1 - more - less;
}

/** The score the answers point to, and how unsure it is, both in points. */
function compareBelief({ answers, middle }) {
  const start = middle ?? MAX / 2;
  const weights = GRID.map(score => answers.reduce((weight, answer) => weight * likelihood(answer.value, score - answer.title.score),
    Math.exp(-((score - start) ** 2) / (2 * SPREAD ** 2)) + 0.05));
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  const mean = weights.reduce((sum, weight, index) => sum + weight * GRID[index], 0) / total;
  const variance = weights.reduce((sum, weight, index) => sum + weight * (GRID[index] - mean) ** 2, 0) / total;
  return { mean, unsure: Math.sqrt(variance) };
}

/** `answer` is how the new title did next to `anchor`: more, same, less or skip. */
export function compareAnswer(state, answer, anchor) {
  const next = { ...state, seen: [...state.seen, anchor.item_id] };
  if (answer === 'skip') return next;
  // The titles stay with their scores, so the result can show what it lies between.
  return { ...next, asked: state.asked + 1, wide: state.wide + (state.probe === 'wide' ? 1 : 0), answers: [...state.answers, { value: answer, title: anchor }] };
}

/**
 * What to ask next: the score to look around, and bounds it has to clear.
 * A tie is tested against something better, then something worse. `probe` names that test.
 */
export function compareQuery(state) {
  if (!state.answers.length) return state.middle == null ? {} : { score: state.middle };
  const ties = state.answers.filter(answer => answer.value === 'same').map(answer => answer.title.score);
  const tested = (from, to) => state.answers.some(({ title }) => title.score > from && title.score < to);
  if (ties.length) {
    const top = Math.max(...ties);
    const bottom = Math.min(...ties);
    if (!state.noAbove && top + PROBE_MIN < MAX && !tested(top, top + PROBE_MAX + 0.01)) {
      return { probe: 'noAbove', score: Math.min(MAX, top + PROBE), low: round1(top + PROBE_MIN) };
    }
    // Having beaten a title at the tie's level or higher already answers this one.
    const beaten = state.answers.some(({ value, title }) => value === 'more' && title.score >= bottom);
    if (!state.noBelow && !beaten && bottom - PROBE_MIN > 0 && !tested(bottom - PROBE_MAX - 0.01, bottom)) {
      return { probe: 'noBelow', score: Math.max(0, bottom - PROBE), high: round1(bottom - PROBE_MIN) };
    }
  }
  const { mean } = compareBelief(state);
  if (state.asked >= WIDE_AT[state.wide]) return wideQuery(state, mean);
  return { score: round1(mean) };
}

/** A title well above or below the likely score, on the side tried less. */
function wideQuery(state, mean) {
  const above = state.answers.filter(({ title }) => title.score > mean).length;
  let up = above <= state.answers.length - above;
  if (mean + WIDE_MIN >= MAX) up = false;
  else if (mean - WIDE_MIN <= 0) up = true;
  return up
    ? { probe: 'wide', score: round1(Math.min(MAX, mean + WIDE)), low: round1(mean + WIDE_MIN) }
    : { probe: 'wide', score: round1(Math.max(0, mean - WIDE)), high: round1(mean - WIDE_MIN) };
}

/** How settled the rating is, from 0 to 1. Ties add less than clear answers, and no answer adds much. */
export function compareConfidence(state) {
  if (!state.answers.length) return 0;
  const before = compareBelief({ ...state, answers: [] }).unsure;
  const learned = Math.log(before / compareBelief(state).unsure) / Math.log(before / SURE);
  const earned = state.answers.reduce((sum, answer) => sum + STEP[answer.value], 0);
  return Math.max(0, Math.min(1, learned, earned));
}

export function confidenceLabel(confidence) {
  if (confidence < 0.4) return 'Low';
  return confidence < 0.75 ? 'Medium' : 'High';
}

/** Whether to stop asking. `exhausted` means there is no rated title left to compare with. */
export function compareDone(state, exhausted = false) {
  if (!state.asked) return false;
  // Being sure only counts once a wider question has had the chance to upset it.
  return exhausted || state.asked >= COMPARE_LIMIT
    || ((state.wide > 0 || state.asked > WIDE_AT[0]) && compareConfidence(state) >= 0.995);
}

/**
 * The score the answers point to, in the steps compare suggests: whole stars,
 * tenths with decimals, and halves for the 0-10 result of a custom scale.
 * Stars still take halves picked by hand; compare just never proposes one.
 */
export function compareSuggestion(state, scale) {
  const unit = scale?.custom ? 0.5 : scale?.decimals ? 0.1 : 1;
  const step = MAX / (scale?.max || MAX) * unit;
  const scores = value => state.answers.filter(answer => answer.value === value).map(answer => answer.title.score);
  const low = Math.max(0, ...scores('more'));
  const high = Math.min(MAX, ...scores('less'));
  const nearest = Math.round(compareBelief(state).mean / step) * step;
  // Rounding must not contradict answers that agree with each other, but stays on a step.
  const first = Math.ceil(round1(low / step)) * step;
  const last = Math.floor(round1(high / step)) * step;
  return round1(first <= last ? Math.min(last, Math.max(first, nearest)) : Math.min(MAX, Math.max(0, nearest)));
}

/** The titles the rating sits beside: the best one it beat, one it matched, the least one that beat it. */
export function compareNeighbours(state, score) {
  const near = (value, fits) => state.answers.filter(answer => answer.value === value && fits(answer.title.score))
    .map(answer => answer.title).sort((a, b) => Math.abs(a.score - score) - Math.abs(b.score - score))[0] || null;
  return {
    below: near('more', value => value <= score),
    match: near('same', value => Math.abs(value - score) <= PROBE),
    above: near('less', value => value >= score),
  };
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

// The space between the two posters, and the column (other answers, the rating, confidence) that fits there from BETWEEN up.
export const COMPARE_GAP = 28;
export const COMPARE_MIDDLE = 280;
const BETWEEN = 640;

/** How wide each poster can be so the whole question fits on screen, and the poster of the result. */
export function comparisonSize({ width, height }) {
  const wide = width >= BETWEEN;
  const across = wide ? (width - COMPARE_MIDDLE - COMPARE_GAP * 2) / 2 : (width - 12) / 2;
  // `used` is the height of everything else on the screen.
  const fit = (used, most) => Math.round(Math.min(across, most, Math.max((height - used) * 2 / 3, wide ? 200 : 130)));
  return { width, wide, poster: fit(wide ? 420 : 490, wide ? 340 : 260), result: fit(wide ? 480 : 460, wide ? 240 : 200) };
}

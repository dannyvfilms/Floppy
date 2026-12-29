import { uiLabels } from './uiText.js';
import { parseTrackDurationMinutes } from './trackDuration.js';
import { formatDisplayText, parseDateValue, valueFromDate } from './dateTime.js';

// The rules behind the Track form's "When" row. Choosing when something happened sets its
// status and dates together, and nothing is filled in that the form does not show.
// Pure: every function takes the form's values and returns the changed ones.

// Finished in one go, so starting one is as good as finishing it.
const SITTING_TYPES = new Set(['movie', 'episode', 'podcast', 'video', 'comicissue', 'music', 'boardgame']);
const FINISHING = new Set(['done', 'played']);

export const WHEN_LABELS = uiLabels({
  when: 'When',
  done: 'Just finished',
  finishedGame: 'Finished the game',
  played: 'Just played',
  stopped: 'Just stopped',
  now: 'Starting now',
  release: 'Release date',
  forgot: "Don't remember",
  dates: 'Chosen dates',
  planned: 'Not yet',
  none: 'Not set',
  // One line each on a phone (C-ROW.9): 44 characters at most, date included.
  notes: {
    planned: 'Saved to your plans, with no dates.',
    completed: 'Appears in History on %s.',
    completedNoDate: 'Completed, but not shown in History.',
    droppedNoDate: 'Dropped, but not shown in History.',
    dropped: 'Dropped on %s.',
    paused: 'Paused. Dates stay as they are.',
    session: 'Adds a session. The game stays in progress.',
    progress: 'End is filled in when you finish.',
  },
});

// Two drafts with the same key hold the same answers: a cleared field equals one never filled in.
export function draftKey(values) {
  return JSON.stringify(Object.keys(values || {}).sort()
    .map(name => [name, Array.isArray(values[name]) ? values[name].map(entry => entry?.id ?? entry) : String(values[name] ?? '')])
    .filter(([, value]) => value.length));
}

const field = (model, name) => (model?.fields || []).find(entry => entry.name === name);

/** 'sitting', 'game' or 'long'; null when the form has no dates to set. */
export function whenKind(model) {
  if (!field(model, 'end_date')) return null;
  if (model.mediaType === 'game') return 'game';
  return SITTING_TYPES.has(model.mediaType) || model.variant ? 'sitting' : 'long';
}

function minutesOf(model, values) {
  const progress = field(model, 'progress');
  if (!progress || progress.options?.length) return 0;
  if (progress.unit === 'minutes') return Math.trunc(Number(values.progress)) || 0;
  if (progress.type === 'number' || progress.type === 'rating') return 0;
  return parseTrackDurationMinutes(values.progress) || 0;
}

function runtimeOf(model) {
  const minutes = Number((field(model, 'start_date') || field(model, 'end_date'))?.runtimeMinutes);
  return Number.isFinite(minutes) && minutes > 0 ? minutes : 0;
}

function toDate(value) {
  const parts = parseDateValue(value);
  return parts ? new Date(parts.year, parts.month, parts.day, parts.hour || 0, parts.minute || 0, parts.second || 0) : null;
}

const before = (moment, minutes) => new Date(moment.getTime() - minutes * 60000);

// What the dates already say when nobody has picked a preset.
function describe(values) {
  if (values.start_date || values.end_date) return 'dates';
  if (values.status === 'Planning') return 'planned';
  return !values.status || ['Completed', 'Dropped'].includes(values.status) ? 'forgot' : 'none';
}

/** The state a form opens with, and the values to change (a new finished entry shows its dates at once). */
export function openWhen(model, values, now) {
  const isNew = model?.isNew === undefined ? !model?.instanceId : Boolean(model.isNew);
  const state = {
    choice: describe(values), at: null, isNew, status: values.status ?? null,
    saved: { start_date: values.start_date || '', end_date: values.end_date || '' },
    auto: { start_date: false, end_date: false },
    // A start without an end belongs to the person: finishing later keeps it.
    ownStart: Boolean(values.start_date && !values.end_date),
  };
  const finished = !values.status || values.status === 'Completed';
  if (whenKind(model) && isNew && finished && !values.start_date && !values.end_date) {
    return chooseWhen('done', state, model, values, now);
  }
  return { state, patch: {} };
}

/** Apply one choice from the When row. `at` repeats an earlier choice at its original moment. */
export function chooseWhen(choice, state, model, values, now) {
  const kind = whenKind(model);
  const at = value => valueFromDate(value, Boolean(model?.trackTime));
  const runtime = runtimeOf(model);
  const minutes = minutesOf(model, values);
  const patch = {};
  let start = '';
  let end = '';
  if (FINISHING.has(choice)) {
    end = at(now);
    const kept = state.ownStart && !state.auto.start_date && values.start_date;
    const span = minutes || (kind === 'sitting' ? runtime : 0);
    start = kept && toDate(kept) <= now ? kept : span ? at(before(now, span)) : '';
  } else if (choice === 'now') {
    start = at(now);
    if (kind === 'sitting') end = at(before(now, -runtime));
  } else if (choice === 'release') {
    const released = toDate(field(model, 'end_date')?.suggestionDate);
    if (!released) return { state, patch };
    start = at(released);
    end = at(before(released, -runtime));
  }
  if (field(model, 'start_date')) patch.start_date = start;
  patch.end_date = end;
  if (field(model, 'status')) {
    const ongoing = choice === 'played' || (choice === 'now' && kind !== 'sitting');
    if (ongoing) patch.status = values.status === 'Dropped' && choice === 'played' ? 'Dropped' : 'In progress';
    else if (values.status !== 'Dropped') patch.status = 'Completed';
  }
  return {
    state: { ...state, choice, at: now,
      auto: { start_date: Boolean(start) && start !== values.start_date ? true : state.auto.start_date, end_date: Boolean(end) } },
    patch,
  };
}

function changeStatus(status, state, model, values, now) {
  const kind = whenKind(model);
  const next = { ...values, status };
  const patch = { status };
  if (status === 'Completed') {
    if (state.choice === 'forgot' || (values.end_date && state.choice !== 'played')) return { state, patch };
    const result = chooseWhen('done', state, model, next, now);
    return { state: result.state, patch: { ...patch, ...result.patch } };
  }
  if (status === 'In progress') {
    if (state.choice === 'played') return { state, patch };
    const hadAuto = state.auto.start_date || state.auto.end_date;
    if (kind === 'game' && minutesOf(model, next) && (hadAuto || (!values.start_date && !values.end_date))) {
      const result = chooseWhen('played', state, model, next, now);
      return { state: result.state, patch: { ...patch, ...result.patch } };
    }
    const end = state.auto.end_date ? '' : values.end_date || '';
    // Taking back "Just finished" also takes back the start it worked out.
    const start = state.auto.start_date || !values.start_date
      ? (end ? '' : valueFromDate(now, Boolean(model?.trackTime))) : values.start_date;
    if (field(model, 'start_date')) patch.start_date = start;
    patch.end_date = end;
    const started = start && start !== values.start_date;
    return { patch, state: { ...state, at: now,
      choice: started && !end && kind !== 'sitting' ? 'now' : describe({ status, start_date: start, end_date: end }),
      auto: { start_date: Boolean(started), end_date: false } } };
  }
  if (status === 'Planning') {
    for (const name of ['start_date', 'end_date']) {
      if (state.auto[name]) patch[name] = state.isNew ? '' : state.saved[name];
    }
    return { patch, state: { ...state, choice: describe({ ...next, ...patch }), auto: { start_date: false, end_date: false } } };
  }
  const settled = ['planned', 'none', 'forgot'].includes(state.choice);
  return { state: settled ? { ...state, choice: describe(next) } : state, patch };
}

function changeDate(name, value, state, model, values) {
  const kind = whenKind(model);
  const patch = { [name]: value };
  const auto = { ...state.auto, [name]: false };
  const picked = toDate(value);
  const [from, to] = [toDate(values.start_date), toDate(values.end_date)];
  if (name === 'end_date' && picked && field(model, 'start_date') && (!from || state.auto.start_date)) {
    // A start the form worked out moves with the end, so it can never land after it.
    const minutes = minutesOf(model, values) || (from && to ? (to - from) / 60000 : 0);
    if (minutes) {
      patch.start_date = valueFromDate(before(picked, minutes), Boolean(model?.trackTime));
      auto.start_date = true;
    } else if (from) patch.start_date = '';
  }
  if (name === 'start_date' && picked && kind === 'sitting' && state.auto.end_date && from && to) {
    patch.end_date = valueFromDate(before(picked, (from - to) / 60000), Boolean(model?.trackTime));
    auto.end_date = true;
  }
  const next = { ...values, ...patch };
  if (field(model, 'status') && value) {
    if (name === 'end_date' && kind === 'sitting' && values.status !== 'Dropped') patch.status = 'Completed';
    else if (values.status === 'Planning') {
      patch.status = next.end_date && kind !== 'game' ? 'Completed' : 'In progress';
    }
  }
  return { patch, state: { ...state, auto, choice: describe({ ...next, ...patch }),
    ownStart: name === 'start_date' ? Boolean(value) : state.ownStart } };
}

function changeProgress(value, state, model, values, now) {
  const next = { ...values, progress: value };
  const patch = { progress: value };
  if (!whenKind(model) || (values.status === 'Planning' && !values.end_date)) return { state, patch };
  const minutes = minutesOf(model, next);
  const hadMinutes = minutesOf(model, values);
  if (!minutes && !hadMinutes) return { state, patch };
  const session = state.auto.start_date || state.auto.end_date;
  const fresh = !values.start_date && !values.end_date && values.status === 'In progress'
    && (state.isNew || values.status !== state.status);
  if (session && ['now', ...FINISHING].includes(state.choice) || (fresh && minutes)) {
    const choice = state.choice === 'done' ? 'done' : minutes ? 'played' : 'now';
    const result = chooseWhen(choice, state, model, next, state.choice === choice && state.at ? state.at : now);
    return { state: result.state, patch: { ...patch, ...result.patch } };
  }
  if (values.end_date && field(model, 'start_date') && (state.auto.start_date || !values.start_date)) {
    patch.start_date = minutes ? valueFromDate(before(toDate(values.end_date), minutes), Boolean(model?.trackTime)) : '';
    return { patch, state: { ...state, auto: { ...state.auto, start_date: Boolean(minutes) } } };
  }
  return { state, patch };
}

/** One edit to the form: the new state and every value it changes. */
export function changeValue(name, value, state, model, values, now) {
  if (whenKind(model)) {
    if (name === 'status') return changeStatus(value, state, model, values, now);
    if (name === 'start_date' || name === 'end_date') return changeDate(name, value, state, model, values);
    if (name === 'progress') return changeProgress(value, state, model, values, now);
  }
  return { state, patch: { [name]: value } };
}

/** The runtime arrived after the choice was made: work the same choice out again. */
export function lateRuntime(state, model, values) {
  if (!state.at || !['done', 'now'].includes(state.choice) || !state.auto.end_date) return { state, patch: {} };
  return chooseWhen(state.choice, state, model, values, state.at);
}

/** The row's options. The current state is always one of them, so the row never reads as empty. */
export function whenOptions(state, model, values, labels = {}) {
  const text = { ...WHEN_LABELS, ...labels };
  const kind = whenKind(model);
  const option = (value, label) => ({ value, label });
  const options = kind === 'game' ? [option('played', text.played), option('done', text.finishedGame)]
    : [option('done', text.done)];
  if (values.status === 'Dropped') options[0] = option(options[0].value, text.stopped);
  options.push(option('now', text.now));
  if (kind === 'sitting' && field(model, 'end_date')?.suggestionDate) options.push(option('release', text.release));
  if (!field(model, 'end_date')?.required) options.push(option('forgot', text.forgot));
  if (!options.some(entry => entry.value === state.choice)) options.unshift(option(state.choice, text[state.choice]));
  return options;
}

/** One line that says what saving will do. */
export function whenNote(state, model, values, labels = {}) {
  const notes = { ...WHEN_LABELS.notes, ...(labels.notes || {}) };
  const status = values.status || 'Completed';
  const parts = parseDateValue(values.end_date);
  const dated = text => text.replace('%s', () => formatDisplayText(parts, false, false));
  if (status === 'Planning') return values.start_date || values.end_date ? '' : notes.planned;
  if (status === 'Completed') return parts ? dated(notes.completed) : notes.completedNoDate;
  if (status === 'Dropped') return parts ? dated(notes.dropped) : values.start_date ? '' : notes.droppedNoDate;
  if (status === 'Paused') return notes.paused;
  if (!parts) return notes.progress;
  return whenKind(model) === 'game' ? dated(notes.session) : '';
}

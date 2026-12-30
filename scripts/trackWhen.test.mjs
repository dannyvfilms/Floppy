import assert from 'node:assert/strict';
import { test } from 'node:test';
import { changeValue, chooseWhen, lateRuntime, openWhen, WHEN_LABELS, whenNote, whenOptions, draftKey } from '../frontend/ui/trackWhen.js';
import { SHARED_NOTES, sharedNote } from '../frontend/ui/watchTogetherApi.js';
import { durationToMinutes } from '../frontend/ui/trackDuration.js';

const NOW = new Date(2026, 11, 22, 11, 1);
const date = extra => ['start_date', 'end_date'].map(name => ({ name, type: 'date', ...extra }));
const form = (mediaType, extra = {}, dates = {}) => ({ mediaType, trackTime: true, isNew: true,
  fields: [{ name: 'status', type: 'select' }, { name: 'progress', type: mediaType === 'game' ? 'text' : 'number' }, ...date(dates)], ...extra });
const MOVIE = form('movie', {}, { runtimeMinutes: 82, suggestionDate: '1998-02-28' });
const BOOK = form('book');
const GAME = form('game');

// Drive the form the way a person does: each step is a When choice or [field, value].
function run(model, values, ...steps) {
  let { state, patch } = openWhen(model, values, NOW);
  let current = { ...values, ...patch };
  for (const step of steps) {
    const result = Array.isArray(step) ? changeValue(...step, state, model, current, NOW)
      : chooseWhen(step, state, model, current, NOW);
    state = result.state;
    current = { ...current, ...result.patch };
  }
  return { ...current, choice: state.choice, state };
}
const planning = { status: 'Planning', start_date: '', end_date: '', progress: '' };
const pick = ({ status, start_date: start, end_date: end, choice }) => [status, start.slice(0, 16), end.slice(0, 16), choice];

test('a movie is completed by every choice that gives it an end', () => {
  assert.deepEqual(pick(run(MOVIE, planning, 'done')), ['Completed', '2026-12-22T09:39', '2026-12-22T11:01', 'done']);
  assert.deepEqual(pick(run(MOVIE, planning, 'now')), ['Completed', '2026-12-22T11:01', '2026-12-22T12:23', 'now']);
  assert.deepEqual(pick(run(MOVIE, planning, 'release')), ['Completed', '1998-02-28T00:00', '1998-02-28T01:22', 'release']);
  assert.equal(run(MOVIE, planning, ['end_date', '2020-01-02T10:00']).status, 'Completed');
});

test("don't remember completes with no dates, and choosing Completed afterwards adds none", () => {
  assert.deepEqual(pick(run(MOVIE, planning, 'forgot')), ['Completed', '', '', 'forgot']);
  assert.deepEqual(pick(run(MOVIE, planning, 'forgot', ['status', 'Completed'])), ['Completed', '', '', 'forgot']);
});

test('choosing Completed shows Just finished and its dates', () => {
  assert.deepEqual(pick(run(MOVIE, planning, ['status', 'Completed'])), ['Completed', '2026-12-22T09:39', '2026-12-22T11:01', 'done']);
});

test('changing your mind takes back only what the form filled in', () => {
  assert.deepEqual(pick(run(MOVIE, planning, 'done', ['status', 'Planning'])), ['Planning', '', '', 'planned']);
  const saved = { status: 'Completed', start_date: '2026-01-01T10:00', end_date: '2026-01-01T12:00' };
  const tracked = { ...MOVIE, isNew: false };
  assert.deepEqual(pick(run(tracked, saved, ['status', 'Planning'])), ['Planning', '2026-01-01T10:00', '2026-01-01T12:00', 'dates']);
  assert.deepEqual(pick(run(tracked, saved, 'done', ['status', 'Planning'])), ['Planning', '2026-01-01T10:00', '2026-01-01T12:00', 'dates']);
});

test('finishing keeps the start a person already has (#1243)', () => {
  const reading = { status: 'In progress', start_date: '2026-12-03T00:00', end_date: '' };
  assert.deepEqual(pick(run({ ...BOOK, isNew: false }, reading, 'done')), ['Completed', '2026-12-03T00:00', '2026-12-22T11:01', 'done']);
  assert.deepEqual(pick(run({ ...BOOK, isNew: false }, reading, ['status', 'Completed'])), ['Completed', '2026-12-03T00:00', '2026-12-22T11:01', 'done']);
  assert.equal(run(MOVIE, planning, ['start_date', '2026-12-22T09:00'], 'done').start_date, '2026-12-22T09:00');
  assert.equal(run(MOVIE, planning, 'now', 'done').start_date.slice(0, 16), '2026-12-22T09:39');
});

test('a book is started without an end', () => {
  assert.deepEqual(pick(run(BOOK, planning, 'now')), ['In progress', '2026-12-22T11:01', '', 'now']);
  assert.deepEqual(pick(run(BOOK, planning, ['status', 'In progress'])), ['In progress', '2026-12-22T11:01', '', 'now']);
});

test('a game set to In Progress fills both dates from the time played, in either order', () => {
  const expected = ['In progress', '2026-12-22T09:31', '2026-12-22T11:01', 'played'];
  assert.deepEqual(pick(run(GAME, planning, ['status', 'In progress'], ['progress', '1h 30min'])), expected);
  assert.deepEqual(pick(run(GAME, planning, ['status', 'In progress'], ['progress', '1h 30m'])), expected);
  assert.deepEqual(pick(run(GAME, planning, ['progress', '1h 30min'], ['status', 'In progress'])), expected);
  assert.deepEqual(pick(run(GAME, { ...planning, status: 'In progress' }, ['progress', '1h 30min'])), expected);
  // Typed one character at a time: a half-typed "1" or "1h 3" must not stick.
  const typed = [...'1h 30m'].map((_, index) => ['progress', '1h 30m'.slice(0, index + 1)]);
  assert.deepEqual(pick(run(GAME, planning, ['status', 'In progress'], ...typed)), expected);
  assert.equal(run(GAME, planning, ['progress', '2h'], 'done').start_date.slice(0, 16), '2026-12-22T09:01');
  assert.equal(run(GAME, planning, ['progress', '2h'], 'done').status, 'Completed');
});

test('the phone form counts a game in whole minutes', () => {
  const phone = form('game', { fields: [{ name: 'status' }, { name: 'progress', type: 'number', unit: 'minutes' }, ...date()] });
  assert.equal(run(phone, planning, ['status', 'In progress'], ['progress', '90']).start_date.slice(0, 16), '2026-12-22T09:31');
});

test('editing a tracked game does not invent dates', () => {
  const tracked = { ...GAME, isNew: false };
  assert.deepEqual(pick(run(tracked, { ...planning, status: 'In progress', progress: '10h' }, ['progress', '12h'])), ['In progress', '', '', 'none']);
  const dated = { status: 'In progress', start_date: '2026-12-01T10:00', end_date: '2026-12-01T12:00', progress: '2h' };
  assert.deepEqual(pick(run(tracked, dated, ['progress', '3h'])), ['In progress', '2026-12-01T10:00', '2026-12-01T12:00', 'dates']);
});

test('dropped stays dropped and reads Just stopped', () => {
  const dropped = { ...planning, status: 'Dropped', start_date: '2026-12-20T20:00' };
  const result = run({ ...MOVIE, isNew: false }, dropped, 'done');
  assert.deepEqual(pick(result), ['Dropped', '2026-12-20T20:00', '2026-12-22T11:01', 'done']);
  assert.equal(whenOptions(result.state, MOVIE, result)[0].label, 'Just stopped');
});

test('a new watch opens on Just finished, and a late runtime corrects it', () => {
  const episode = form('episode', { variant: 'episode', fields: date() });
  const opened = openWhen(episode, { start_date: '', end_date: '' }, NOW);
  assert.equal(opened.state.choice, 'done');
  assert.equal(opened.patch.start_date, '');
  const later = form('episode', { variant: 'episode', fields: date({ runtimeMinutes: 42 }) });
  assert.equal(lateRuntime(opened.state, later, opened.patch).patch.start_date.slice(0, 16), '2026-12-22T10:19');
  const cleared = changeValue('end_date', '', opened.state, episode, opened.patch, NOW);
  assert.deepEqual(lateRuntime(cleared.state, later, cleared.patch).patch, {});
});

test('the current choice is always listed, and the note says what is saved', () => {
  const opened = run(MOVIE, planning);
  assert.deepEqual(whenOptions(opened.state, MOVIE, opened).map(option => option.value), ['planned', 'done', 'now', 'release', 'forgot']);
  assert.match(whenNote(opened.state, MOVIE, opened), /plans/);
  const forgot = run(MOVIE, planning, 'forgot');
  assert.match(whenNote(forgot.state, MOVIE, forgot), /not shown in History/);
  const played = run(GAME, planning, ['progress', '1h'], 'played');
  assert.match(whenNote(played.state, GAME, played), /stays in progress/);
});

test('every note fits one line on a phone', () => {
  const notes = [...Object.values(WHEN_LABELS.notes), ...Object.values(SHARED_NOTES)];
  for (const note of notes) assert.ok(note.replace('%s', 'Dec 22, 2026').length <= 44, note);
  const person = always => ({ id: 1, name: 'Sam', always });
  assert.equal(sharedNote([]), '');
  assert.equal(sharedNote([person(false), person(false)]), SHARED_NOTES.asked);
  assert.equal(sharedNote([person(true)]), SHARED_NOTES.added);
  assert.equal(sharedNote([person(true), person(false)]), SHARED_NOTES.mixed);
});

test('a date the form worked out moves with the one a person picks', () => {
  // Logging an old watch: today's start would land after the end and the save would be refused.
  assert.deepEqual(pick(run(MOVIE, planning, 'done', ['end_date', '2008-01-20T20:00'])),
    ['Completed', '2008-01-20T18:38', '2008-01-20T20:00', 'dates']);
  assert.deepEqual(pick(run(MOVIE, planning, 'done', ['start_date', '2008-01-20T20:00'])),
    ['Completed', '2008-01-20T20:00', '2008-01-20T21:22', 'dates']);
  assert.equal(run(BOOK, planning, 'now', ['end_date', '2008-01-20T20:00']).start_date, '');
  const own = { status: 'In progress', start_date: '2026-12-03T00:00', end_date: '' };
  assert.equal(run(BOOK, own, ['end_date', '2026-12-10T20:00']).start_date, '2026-12-03T00:00');
});

test('time played places a missing start before an end that is already there', () => {
  const planned = { ...planning, end_date: '2026-05-12T19:47' };
  assert.deepEqual(pick(run({ ...GAME, isNew: false }, planned, ['progress', '5min'])),
    ['Planning', '2026-05-12T19:42', '2026-05-12T19:47', 'dates']);
});

test('a minutes field takes a plain number as minutes and works out a typed duration', () => {
  assert.deepEqual(['90', '1h 30m', '2:05', '', '1h 3'].map(durationToMinutes), ['90', '90', '125', '', '']);
});

test('a draft counts as changed only while its answers differ', () => {
  const opened = draftKey({ status: 'Planning', score: '', notes: null, watched_with: [] });
  assert.equal(draftKey({ notes: '', status: 'Planning' }), opened);
  assert.equal(draftKey({ status: 'Planning', score: null, watched_with: [], notes: 'x'.slice(1) }), opened);
  assert.notEqual(draftKey({ status: 'Planning', notes: 'Great' }), opened);
  assert.notEqual(draftKey({ status: 'Planning', watched_with: [{ id: 3, name: 'Ana' }] }), opened);
  assert.equal(draftKey({ score: 8 }), draftKey({ score: '8' }));
});

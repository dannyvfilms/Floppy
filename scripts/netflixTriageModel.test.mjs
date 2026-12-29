// The Netflix review's rules: which plays are ready and what each would add.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
  DEFAULT_LABELS, SKIP, countable, dateSpan, episodeChoices, fill, formatDay, openQuestion, playName, playState, recordItem, slices, splitGroups,
} from '../frontend/ui/netflixTriageModel.js';

const show = { id: '2316', title: 'The Office', year: 2005, mediaType: 'tv' };
const film = { id: '9', title: 'Heat', year: 1995, mediaType: 'movie' };
const row = { id: 7, title: 'The Office: Season 3: The Convict', watchedAt: '2023-04-11' };
const found = { id: 7, ok: true, season: 3, episode: 9, problem: '' };

test('Netflix viewing dates follow the chosen interface language', () => {
  const previous = globalThis.gettext;
  try {
    globalThis.gettext = message => message === 'en-US' ? 'ru-RU' : message;
    const russian = new Intl.DateTimeFormat('ru-RU', { year: 'numeric', month: 'short', day: 'numeric' });
    assert.equal(formatDay('2025-01-12'), russian.format(new Date(2025, 0, 12)));
  } finally {
    if (previous === undefined) delete globalThis.gettext;
    else globalThis.gettext = previous;
  }
});

test('a found episode is ready and records its season and episode', () => {
  const state = playState(row, show, found);
  assert.equal(state.ok, true);
  assert.deepEqual(recordItem(row, show, state), { row_id: 7, tmdb_id: 2316, media_type: 'tv', season: 3, episode: 9 });
});

test('a group with a title asks for its episode, not its title', () => {
  assert.equal(openQuestion({ match: show, reason: 'no_match' }), 'no_episode');
  assert.equal(openQuestion({ match: null, reason: 'no_match' }), 'no_match');
  assert.equal(openQuestion({ match: film, reason: 'date' }), 'date');
});

test('a play is never ready without a title or a preview', () => {
  assert.equal(playState(row, null, found).ok, false);
  assert.equal(playState(row, show, undefined).ok, false);
});

test('an unknown episode waits until one is chosen, and a close name is chosen for the person', () => {
  const missing = { id: 7, ok: false, season: 3, episode: null, problem: 'episode_not_found' };
  assert.equal(playState(row, show, missing).ok, false);
  assert.equal(playState(row, show, missing, { episode: '3:4' }).episode, 4);
  assert.equal(playState(row, show, { ...missing, guess: { season: 3, episode: 5 } }).value, '3:5');
});

test('an episode the season lacks is not offered as the answer', () => {
  assert.equal(playState(row, show, { id: 7, ok: false, season: 3, episode: 99, problem: 'missing_episode' }).ok, false);
});

test('a date Netflix wrote unreadably is asked for and sent along', () => {
  const undated = { ...row, watchedAt: null };
  const result = { ...found, ok: false, problem: 'date' };
  assert.equal(playState(undated, show, result).ok, false);
  const state = playState(undated, show, result, { date: '2023-06-01' });
  assert.equal(recordItem(undated, show, state).date, '2023-06-01');
});

test('a movie needs only its date', () => {
  const state = playState(row, film, { id: 7, ok: true, problem: '' });
  assert.deepEqual(recordItem(row, film, state), { row_id: 7, tmdb_id: 9, media_type: 'movie' });
});

test('a skipped play is not added', () => {
  assert.deepEqual(playState(row, show, found, { episode: SKIP }), { ok: false, skip: true, value: SKIP });
});

test('the picker leads with the play own season and searches the others', () => {
  const episodes = [{ season: 1, episode: 1, name: 'Pilot' }, { season: 3, episode: 9, name: 'The Convict' }];
  const { options, customOptions } = episodeChoices(episodes, 3, DEFAULT_LABELS);
  assert.deepEqual(options.map(option => option.label), ['S3 E9 · The Convict', 'Skip this play']);
  assert.deepEqual(customOptions.map(option => option.value), ['1:1']);
});

test('counting is offered only when Netflix named no episode at all', () => {
  const bare = { problem: 'no_episode' };
  assert.equal(countable([bare, bare]), true);
  assert.equal(countable([bare, found]), false);
  assert.equal(countable([bare]), false);
});

test('entries with something ready come first', () => {
  const { likely, needs } = splitGroups([{ id: 'a', ready: [] }, { id: 'b', ready: [{}] }]);
  assert.deepEqual([likely.map(group => group.id), needs.map(group => group.id)], [['b'], ['a']]);
});

test('names, dates and slices', () => {
  assert.equal(playName(row.title, 'The Office'), 'Season 3: The Convict');
  assert.equal(playName('Heat', 'Heat'), 'Heat');
  assert.equal(dateSpan({ firstWatched: null }), '');
  assert.ok(!dateSpan({ firstWatched: '2023-04-11', lastWatched: '2023-04-11' }).includes('–'));
  const span = (firstWatched, lastWatched) => dateSpan({ firstWatched, lastWatched });
  assert.equal(span('2023-04-03', '2023-05-02').match(/2023/g).length, 1);
  assert.equal(span('2022-12-30', '2023-01-02').match(/202[23]/g).length, 2);
  assert.deepEqual(slices([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);
  assert.equal(fill('%(fits)s of %(count)s', { fits: 2, count: 3 }), '2 of 3');
});

test('the server translates the same words the apps carry', () => {
  const source = readFileSync(new URL('../src/integrations/netflix_labels.py', import.meta.url), 'utf8');
  const served = Object.fromEntries([...source.matchAll(/"(\w+)": gettext\("(.*)"\)/g)].map(match => [match[1], match[2]]));
  assert.deepEqual(served, DEFAULT_LABELS);
});

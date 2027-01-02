import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createRemoteHistoryActions,
  historyDaysFromPayload,
  historySavedViewQuery,
  sessionQuery,
} from './historyTransportCore.js';
import { assertFields, recorded } from './recordedAnswers.mjs';

const movie = {
  entry_key: '7',
  instance_id: 7,
  media_type: 'movie',
  display_title: 'A very long movie title that keeps going and going and going',
  played_at_local: '2026-11-09T20:15:00-06:00',
  runtime_display: '2h 1min',
  runtime_minutes: 121,
  score: 8,
  status: 'Completed',
  item: { media_id: '603', source: 'tmdb', media_type: 'movie', title: 'Dune' },
};
const episode = {
  entry_key: '9',
  instance_id: 9,
  media_type: 'episode',
  title: 'Pilot',
  episode_code: 'S01E01',
  played_at_local: '2026-11-09T19:00:00-06:00',
  item: { media_id: '1', source: 'tmdb', media_type: 'episode', season_number: 1, episode_number: 1 },
};
const book = { entry_key: 'book-3', instance_id: 3, media_type: 'book', title: 'Dune', played_at_local: '2026-11-09T10:00:00-06:00' };

test('music history keeps the daily play count and time range', () => {
  const [day] = historyDaysFromPayload({ results: [{ date: '2026-11-09', entries: [{
    entry_key: 'album-1', media_type: 'music', title: 'Album', music_grouped: true, play_count: 3,
    time_range_display: '10:00 AM - 11:00 AM', played_at_local: '2026-11-09T11:00:00-06:00',
  }] }] });
  assert.equal(day.entries[0].musicGrouped, true);
  assert.equal(day.entries[0].playCount, 3);
  assert.equal(day.entries[0].subtitle, '10:00 AM - 11:00 AM');
});

test('individual music plays retain their separate timestamps and track identity', () => {
  const track = { media_id: 'track-1', source: 'musicbrainz', title: 'Track' };
  const [day] = historyDaysFromPayload({ results: [{ date: '2026-11-09', entries: [
    { entry_key: 'play-2', media_type: 'music', item: track, played_at_local: '2026-11-09T11:00:00Z' },
    { entry_key: 'play-1', media_type: 'music', item: track, played_at_local: '2026-11-09T10:00:00Z' },
  ] }] });
  assert.deepEqual(day.entries.map(entry => [entry.key, entry.whenValue, entry.musicGrouped, entry.item.media_id]), [
    ['play-2', '2026-11-09T11:00:00Z', false, 'track-1'],
    ['play-1', '2026-11-09T10:00:00Z', false, 'track-1'],
  ]);
});

test('days keep the server labels, runtime and overflow counts', () => {
  const [day] = historyDaysFromPayload({
    results: [{
      date: '2026-11-09',
      weekday: 'Monday',
      date_display: 'November 9, 2026',
      total_runtime_display: '2h 1min',
      entry_count: 45,
      entries: [movie],
    }],
  });
  assert.equal(day.key, '2026-11-09');
  assert.equal(day.weekday, 'Monday');
  assert.equal(day.dateLabel, 'November 9, 2026');
  assert.equal(day.runtimeLabel, '2h 1min');
  assert.equal(day.hasMore, true);
  assert.equal(day.remaining, 44);
  assert.equal(day.entries[0].date, '2026-11-09');
});

test('a zero runtime and missing counts read as empty and complete', () => {
  const [day] = historyDaysFromPayload({ results: [{ date: '2026-11-09', total_runtime_display: '0min', entries: [book] }] });
  assert.equal(day.runtimeLabel, '');
  assert.equal(day.hasMore, false);
  assert.equal(day.entryCount, 1);
  assert.deepEqual(historyDaysFromPayload({}), []);
});

test('entries expose delete and edit rights per media type', () => {
  const [day] = historyDaysFromPayload({ results: [{ date: '2026-11-09', entries: [movie, episode, book] }] });
  const [m, e, b] = day.entries;
  assert.equal(m.canDelete, true);
  assert.deepEqual(m.editFields, ['date', 'score', 'status']);
  assert.equal(e.canDelete, true);
  assert.deepEqual(e.editFields, ['date']);
  assert.equal(b.canDelete, false);
  assert.equal(b.canEdit, true);
  assert.equal(m.instanceId, 7);
});

test('movie watches and legacy tracking rows keep distinct signed edit addresses', async () => {
  const [day] = historyDaysFromPayload({ results: [{ entries: [
    { ...movie, record_type: 'movie_tracker' },
    { ...movie, instance_id: -movie.instance_id, record_type: 'movie_play', tracking_item: movie.item, item: null },
  ] }] });
  const calls = [];
  const actions = createRemoteHistoryActions(async (path, options) => { calls.push([path, options]); });
  await actions.updateEntry({ ...day.entries[0], score: 6 });
  await actions.deleteEntry(day.entries[1]);
  assert.equal(calls[0][0], '/api/v1/history/entries/movie/7/?record_type=movie_tracker');
  assert.equal(calls[1][0], '/api/v1/history/entries/movie/-7/?record_type=movie_play');
  assert.equal(day.entries[1].unlinked, true);
  assert.equal(day.entries[1].canViewActivity, false);
  assert.equal(day.entries[1].canDelete, true);
});

test('entry notes lose their tags, nested ones included', () => {
  const notes = ['<p>Great <b>film</b></p>', '<scr<script>ipt>alert(1)</scr</script>ipt>', 'a <<b>i>b</<b>i> c', 'plain note'];
  const [day] = historyDaysFromPayload({ results: [{ date: '2026-11-09', entries: notes.map(note => ({ ...movie, notes: note })) }] });
  assert.deepEqual(day.entries.map(entry => entry.sessions[0].note), ['Great film', 'ipt>alert(1)ipt>', 'a i>bi> c', 'plain note']);
  day.entries.forEach(entry => assert.doesNotMatch(entry.sessions[0].note, /<[^>]*>/));
});

test('an entry without an instance id cannot be edited or deleted', () => {
  const [day] = historyDaysFromPayload({ results: [{ date: '2026-11-09', entries: [{ ...movie, instance_id: null }] }] });
  assert.equal(day.entries[0].canEdit, false);
  assert.equal(day.entries[0].canDelete, false);
});

test('session filters match the web activity dialog', () => {
  assert.deepEqual(sessionQuery({ mediaType: 'episode', item: { ...episode.item, floppy_kind: 'episode', floppy_id: 'known' } }),
    { floppy_kind: 'episode', floppy_id: 'known' });
  assert.deepEqual(sessionQuery({ mediaType: 'movie', item: movie.item }), { media_type: 'movie', media_id: '603', source: 'tmdb' });
  assert.deepEqual(
    sessionQuery({ mediaType: 'episode', item: episode.item }),
    { media_type: 'tv', media_id: '1', source: 'tmdb', season_number: 1 },
  );
  assert.deepEqual(sessionQuery({ mediaType: 'music', album: { id: 5 }, item: {} }), { album: 5 });
  assert.deepEqual(sessionQuery({ mediaType: 'music', album: { id: 5 }, item: { media_id: 'song', source: 'manual' } }),
    { media_type: 'music', media_id: 'song', source: 'manual' });
  assert.deepEqual(sessionQuery({ mediaType: 'podcast', show: { id: 2 }, item: {} }), { media_type: 'podcast', podcast_show: 2 });
  assert.equal(sessionQuery({ mediaType: 'game', item: { media_id: '1', source: 'igdb' } }).logging_style, 'sessions');
});

test('saved view query uses the web filter names', () => {
  assert.equal(
    historySavedViewQuery({ from: '2026-01-01', mediaTypes: ['movie', 'tv'], mode: 'release', genres: ['Drama'] }),
    'start-date=2026-01-01&media_type=movie%2Ctv&history_mode=release&genre=Drama',
  );
  assert.equal(historySavedViewQuery({ mode: 'activity' }), '');
});

test('remote actions call the /api/v1 history routes', async () => {
  const calls = [];
  const actions = createRemoteHistoryActions(async (path, options) => { calls.push([path, options]); return {}; });
  await actions.loadGenreOptions();
  await actions.loadSessions({ mediaType: 'movie', item: movie.item });
  await actions.loadDay({ dayKey: '2026-11-09', offset: 30, mediaTypes: ['movie'] });
  await actions.loadRelease({ from: '2026-11-01', to: '2026-11-30' });
  await actions.updateEntry({ mediaType: 'movie', instanceId: 7, date: '2026-11-09T20:15', score: 9 });
  await actions.deleteEntry({ mediaType: 'movie', instanceId: 7 });
  await actions.saveView({ name: 'Movies', query: 'media_type=movie' });
  assert.equal(calls[0][0], '/api/v1/history/genres/');
  assert.equal(calls[1][0], '/api/v1/history/sessions/');
  assert.equal(calls[2][0], '/api/v1/history/days/20261109/');
  assert.deepEqual(calls[2][1].query, { media_type: 'movie', entry_offset: 30 });
  assert.equal(calls[3][0], '/api/v1/history/release/');
  assert.deepEqual(calls[3][1].query, { start_date: '2026-11-01', end_date: '2026-11-30' });
  assert.deepEqual(calls[4], ['/api/v1/history/entries/movie/7/', { method: 'PATCH', body: { date: '2026-11-09T20:15', score: 9 } }]);
  assert.deepEqual(calls[5], ['/api/v1/history/entries/movie/7/', { method: 'DELETE' }]);
  assert.deepEqual(calls[6], ['/api/v1/history/saved-views/', { method: 'POST', body: { name: 'Movies', query: 'media_type=movie' } }]);
});

test('release days are requested one page at a time', async () => {
  const calls = [];
  const actions = createRemoteHistoryActions(async (path, options) => { calls.push([path, options]); return {}; });
  await actions.loadRelease({ mediaTypes: ['movie'], limit: 31, offset: 62 });
  assert.equal(calls[0][0], '/api/v1/history/release/');
  assert.deepEqual(calls[0][1].query, { media_type: 'movie', limit: 31, offset: 62 });
});

test('recorded history answers carry every field a history day reads', () => {
  const payload = recorded('history');
  assertFields(payload, { results: 'array', pagination: 'object' }, 'history');
  assert.ok(payload.results.length > 0);
  payload.results.forEach((day, dayIndex) => {
    const where = `history.results[${dayIndex}]`;
    assertFields(day, {
      date: 'string', date_display: 'string', weekday: 'string', entry_count: 'number',
      total_runtime_display: 'string', entries: 'array',
    }, where);
    day.entries.forEach((entry, index) => assertFields(entry, {
      entry_key: 'string', instance_id: ['number', 'null'], media_type: 'string', display_title: 'string',
      played_at_local: 'string', score: ['number', 'null'],
      runtime_minutes: 'number', poster: ['string', 'null'], genres: 'array',
    }, `${where}.entries[${index}]`));
  });

  const days = historyDaysFromPayload(payload);
  assert.equal(days.length, payload.results.length);
  days.forEach((day, index) => {
    assert.ok(day.date && day.dateLabel && day.weekday);
    assert.equal(day.entryCount, payload.results[index].entry_count);
    day.entries.forEach(entry => assert.ok(entry.title && entry.mediaType && entry.when));
  });
  assert.ok(days.flatMap(day => day.entries).some(entry => entry.canEdit), 'tracked plays can be edited');

  assert.deepEqual(historyDaysFromPayload(recorded('history-empty')), []);
});

test('video history edits the tracker and deletes only the addressed play', async () => {
  const play = { instance_id: 102, tracker_id: 2, media_type: 'video', item: { source: 'youtube', media_id: 'abc' },
    play_delete_url: '/api/v1/videos/youtube/abc/plays/youtube:abc:2027-01-01', title: 'Sample' };
  const [day] = historyDaysFromPayload({ results: [{ date: '2027-01-01', entries: [play, { ...play, play_delete_url: null }] }] });
  const [entry, old] = day.entries;
  assert.equal(entry.canEdit, true);
  assert.equal(entry.canDelete, true);
  assert.equal(entry.instanceId, 102);
  assert.equal(entry.trackerId, 2);
  assert.equal(old.canDelete, false);
  const calls = [];
  const actions = createRemoteHistoryActions(async (path, options) => { calls.push([path, options]); });
  await actions.deleteEntry(entry);
  assert.deepEqual(calls, [[play.play_delete_url, { method: 'DELETE' }]]);
  assert.throws(() => actions.deleteEntry(old), /Missing video play/);
});

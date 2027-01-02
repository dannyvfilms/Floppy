import test from 'node:test';
import assert from 'node:assert/strict';

import {
  activitySessionQuery,
  activityLine,
  activityLineWithWatched,
  childSortFromPayload,
  childSortParams,
  detailHeaderText,
  detailModelFromPayloads,
  detailRows,
  episodeActionPath,
  episodesFromPayload,
  hasProgressCard,
  historyFromConsumptions,
  identityFromItem,
  identityKey,
  mediaPath,
  notesFromConsumptions,
  rewatchActionPath,
  statusLabel,
  detailArtworkUri,
  detailSynopsisFromPayload,
  needsDetailGallery,
  selectedDetailField,
  selectedDetailGallery,
  visibleProviderChips,
  trackingFromState,
  trackingEntriesFromPayload,
} from './detailTransportCore.js';
import { scoreChipsFromPayload, trackingFactsFromPayload, viewerRatingFromPayload } from '../surfaces/detailActions.mjs';
import { assertFields, recorded } from './recordedAnswers.mjs';
import { getDatePreferences, setDatePreferences } from './userDate.js';

test('rating visibility alone preserves legacy metadata while suppressing stale provider badges', () => {
  const payload = { rating_visibility: { tmdb: false, imdb: false }, metadata_active_fields: [],
    field_selection: { title: { value: null }, poster: { value: null } } };
  assert.equal(selectedDetailField(payload, 'title', 'Legacy title'), 'Legacy title');
  assert.equal(selectedDetailField(payload, 'poster', '/legacy.jpg'), '/legacy.jpg');
  const chips = [{ key: 'provider', label: 'TMDB' }, { key: 'imdb' }, { key: 'trakt', value: 0 }, { kind: 'viewer', key: 'viewer' }];
  assert.deepEqual(visibleProviderChips(chips, payload.rating_visibility, 'tvdb'), chips.slice(2));
  for (const [provider, label] of Object.entries({ tmdb: 'TMDB', tvdb: 'TheTVDB', imdb: 'IMDb', mal: 'MyAnimeList', trakt: 'Trakt', simkl: 'Simkl' })) {
    const zero = [{ key: 'provider', label, value: 0, count: null }];
    assert.deepEqual(visibleProviderChips(zero, { [provider]: false }, 'tmdb'), []);
    assert.deepEqual(visibleProviderChips(zero, { [provider]: true }, 'tmdb'), zero);
  }
});

test('an empty chosen field cannot fall back to card artwork or supplemental gallery art', () => {
  const payload = { metadata_active_fields: ['title', 'poster', 'backdrop'], field_selection: {
    title: { value: '' }, poster: { value: null }, backdrop: { value: '' },
  } };
  assert.equal(selectedDetailField(payload, 'title', 'Tapped card'), '');
  assert.equal(selectedDetailField(payload, 'poster', '/card.jpg'), '');
  const gallery = { hero: { url: '/old.jpg', logo_url: '/logo.png' }, photos: ['still'] };
  assert.deepEqual(selectedDetailGallery(payload, gallery), { hero: { url: '', logo_url: '/logo.png' }, photos: ['still'] });
  assert.equal(selectedDetailGallery({}, gallery), gallery);
});

test('chosen artwork uses the configured Floppy image cache and preserves an empty override', () => {
  const poster = 'https://artworks.thetvdb.com/series/poster.jpg';
  const model = { metadata_active_fields: ['poster'], field_selection: { poster: { value: poster, image_url: '/prefix/cache/p.jpg' } } };
  const base = 'https://my-floppy.example/prefix/';
  assert.equal(detailArtworkUri(model, 'poster', '/old.jpg', base), 'https://my-floppy.example/prefix/cache/p.jpg');
  assert.equal(detailArtworkUri({ ...model, metadata_active_fields: [] }, 'poster', '/local/cover.jpg', base), 'https://my-floppy.example/local/cover.jpg');
  assert.equal(detailArtworkUri({ ...model, field_selection: { poster: { value: '' } } }, 'poster', '/old.jpg', base), '');
});

test('deferred galleries can load for live titles while archived or selected artwork stays stored', () => {
  const payload = { artwork: { gallery_supported: true, backdrop: '', gallery: {} } };
  assert.equal(needsDetailGallery({ ...payload, source_available: true }), true);
  assert.equal(needsDetailGallery({ ...payload, source_available: false }), false);
  assert.equal(needsDetailGallery({ ...payload, metadata_active_fields: ['backdrop'] }), false);
  assert.equal(needsDetailGallery({ artwork: { ...payload.artwork, gallery: { hero: { url: '/cache/backdrop' } } } }), false);
  assert.equal(needsDetailGallery(payload), true);
});

test('an intentional blank description suppresses the missing-synopsis message only for its owner', () => {
  const payload = { synopsis: 'Former synopsis', metadata_active_fields: ['description'],
    field_selection: { description: { origin: 'manual', value: '' } } };
  assert.deepEqual(detailSynopsisFromPayload(payload), { text: '', previewLines: 3, intentionallyBlank: true });
  assert.deepEqual(detailSynopsisFromPayload({ ...payload, field_selection: { description: { origin: 'unavailable', value: null } } }),
    { text: '', previewLines: 3, intentionallyBlank: false });
  assert.equal(detailSynopsisFromPayload({ ...payload, metadata_active_fields: [] }).text, 'Former synopsis');
});

test('activity sessions use the web history filters for detail identities', () => {
  assert.deepEqual(activitySessionQuery({ mediaType: 'episode', source: 'tmdb', mediaId: '42', seasonNumber: 0, episodeNumber: 3 }),
    { media_type: 'tv', source: 'tmdb', media_id: '42', season_number: 0, episode_number: 3 });
  assert.equal(activitySessionQuery({ mediaType: 'anime', detailType: 'season', source: 'mal', mediaId: '1' }).media_type, 'tv');
  assert.equal(activitySessionQuery({ mediaType: 'game', source: 'igdb', mediaId: '1' }).logging_style, 'sessions');
  assert.deepEqual(activitySessionQuery({ musicKind: 'album', musicId: 7 }), { album: 7 });
  assert.deepEqual(activitySessionQuery({ podcastId: 8 }), { media_type: 'podcast', podcast_show: 8 });
  assert.equal(activitySessionQuery({ musicKind: 'artist' }), null);
});

test('a season row opens history at its own published episode address', () => {
  const identity = { floppyKind: 'season', floppyId: 'season-id', source: 'tmdb', mediaId: '42' };
  const rows = episodesFromPayload([
    { item: { episode_number: 8, floppy_kind: 'episode', floppy_id: 'episode-id' } },
    { item: { episode_number: 9 } },
  ], identity, 1);
  assert.deepEqual(activitySessionQuery(rows[0].identity), {
    media_type: 'tv', media_id: '42', source: 'tmdb', season_number: 1, episode_number: 8,
    floppy_kind: 'episode', floppy_id: 'episode-id',
  });
  assert.equal(activitySessionQuery(rows[1].identity).floppy_id, undefined);
});

test('identityFromItem prefers an explicit identity object', () => {
  assert.deepEqual(
    identityFromItem({ identity: { mediaType: 'movie', source: 'tmdb', mediaId: '42', title: 'X' } }),
    { mediaType: 'movie', source: 'tmdb', mediaId: '42' },
  );
});

test('identityFromItem reads a nested library row item', () => {
  assert.deepEqual(
    identityFromItem({ item: { media_type: 'tv', source: 'manual', media_id: 'tv1' } }),
    { mediaType: 'tv', source: 'manual', mediaId: 'tv1' },
  );
});

test('identityFromItem parses a plain web detail href', () => {
  assert.deepEqual(
    identityFromItem({ href: '/details/manual/movie/m2/signal-to-noise' }),
    { source: 'manual', mediaType: 'movie', mediaId: 'm2' },
  );
});

test('identityFromItem parses a href behind a base path', () => {
  assert.deepEqual(
    identityFromItem({ href: '/dw/details/tmdb/tv/1668/some-show' }),
    { source: 'tmdb', mediaType: 'tv', mediaId: '1668' },
  );
});

test('identityFromItem returns null without any identity', () => {
  assert.equal(identityFromItem(null), null);
  assert.equal(identityFromItem({ title: 'No identity' }), null);
});

test('mediaPath encodes each identity segment once', () => {
  assert.equal(
    mediaPath({ mediaType: 'movie', source: 'manual', mediaId: 'm2' }),
    '/api/v1/media/movie/manual/m2',
  );
});

test('statusLabel maps numeric codes and passes labels through', () => {
  assert.equal(statusLabel(1), 'In progress');
  assert.equal(statusLabel(3), 'Completed');
  assert.equal(statusLabel('Paused'), 'Paused');
  assert.equal(statusLabel(null), '');
});

test('trackingFromState returns null when untracked', () => {
  assert.equal(trackingFromState({ tracked: false, consumptions: [] }), null);
  assert.equal(trackingFromState(null), null);
});

test('trackingFromState summarizes the first consumption', () => {
  const tracking = trackingFromState({
    tracked: true,
    consumptions: [{ status: 1, score: 7.0, progress: 12, start_date: '2026-11-01T10:00:00Z', end_date: null, notes: 'revisit' }],
  });
  assert.equal(tracking.status, 'In progress');
  assert.equal(tracking.score, 7);
  assert.equal(tracking.progress, 12);
  assert.equal(tracking.notes, 'revisit');
  assert.equal(tracking.endDate, '');
  assert.ok(tracking.startDate.length > 0);
});

test('detailModelFromPayloads merges metadata, state and card fallback', () => {
  const model = detailModelFromPayloads({
    item: { title: 'Card title' },
    metadata: {
      fields: {
        title: 'Signal to Noise',
        original_title: 'Signal',
        image: 'http://example.com/art.jpg',
        release_datetime: '2024-03-01T00:00:00Z',
        runtime_minutes: 96,
        genres: ['Drama', ''],
        studios: ['Northline'],
        synopsis: 'A radio astronomer...',
      },
      watch_providers: { US: ['Northline'] },
    },
    state: {
      tracked: true,
      consumptions: [{ status: 1, score: 7.0, progress: 0, notes: '' }],
    },
  });
  assert.equal(model.title, 'Signal to Noise');
  assert.equal(model.subtitle, 'Signal');
  assert.equal(model.tracked, true);
  assert.equal(model.genres.length, 1);
  assert.deepEqual(model.studios, []); // not provider-linked: the Details card lists them
  assert.deepEqual(model.watchProviders, [{ market: 'US', names: ['Northline'] }]);
  assert.equal(model.year, '2024');
  assert.equal(model.score, 7);
  assert.equal(model.activityLine, '1h 36min');
  assert.deepEqual(model.details.map(row => row.label), ['Release Date', 'RUNTIME', 'Studios']);
  assert.equal(model.synopsis.text, 'A radio astronomer...');
});

test('detailModelFromPayloads works with no payloads at all', () => {
  const model = detailModelFromPayloads({ item: { title: 'Only a card' } });
  assert.equal(model.title, 'Only a card');
  assert.equal(model.tracked, false);
  assert.equal(model.synopsis, null);
  assert.deepEqual(model.details, []);
  assert.deepEqual(model.providerScores, []);
});

test('identityFromItem keeps season and episode coordinates from an identity', () => {
  assert.deepEqual(
    identityFromItem({ identity: { mediaType: 'season', source: 'tmdb', mediaId: '1', seasonNumber: 2 } }),
    { mediaType: 'season', source: 'tmdb', mediaId: '1', seasonNumber: 2 },
  );
  assert.deepEqual(
    identityFromItem({ identity: { mediaType: 'tv', source: 'tmdb', mediaId: '1', seasonNumber: 2, episodeNumber: 5 } }),
    { mediaType: 'episode', source: 'tmdb', mediaId: '1', seasonNumber: 2, episodeNumber: 5 },
  );
});

test('identityFromItem drops coordinates for types without seasons', () => {
  assert.deepEqual(
    identityFromItem({ identity: { mediaType: 'movie', source: 'tmdb', mediaId: '1', seasonNumber: 2 } }),
    { mediaType: 'movie', source: 'tmdb', mediaId: '1' },
  );
});

test('identityFromItem parses season and episode hrefs', () => {
  assert.deepEqual(
    identityFromItem({ href: '/details/tmdb/tv/1668/friends/season/3' }),
    { source: 'tmdb', mediaType: 'season', mediaId: '1668', seasonNumber: 3 },
  );
  assert.deepEqual(
    identityFromItem({ href: '/dw/details/tmdb/tv/1668/friends/season/3/episode/9?x=1' }),
    { source: 'tmdb', mediaType: 'episode', mediaId: '1668', seasonNumber: 3, episodeNumber: 9 },
  );
});

test('identityFromItem reads a library row season', () => {
  assert.deepEqual(
    identityFromItem({ item: { media_type: 'season', source: 'tmdb', media_id: '7', season_number: 1 } }),
    { mediaType: 'season', source: 'tmdb', mediaId: '7', seasonNumber: 1 },
  );
});

test('mediaPath builds tv routes for seasons and episodes', () => {
  assert.equal(
    mediaPath({ mediaType: 'season', source: 'tmdb', mediaId: '7', seasonNumber: 2 }),
    '/api/v1/media/tv/tmdb/7/2',
  );
  assert.equal(
    mediaPath({ mediaType: 'episode', source: 'tmdb', mediaId: '7', seasonNumber: 2, episodeNumber: 4 }),
    '/api/v1/media/tv/tmdb/7/2/4',
  );
  assert.equal(
    episodeActionPath({ source: 'tmdb', mediaId: '7', seasonNumber: 2, episodeNumber: 4 }, 'watch'),
    '/api/v1/media/tv/tmdb/7/2/episodes/4/watch/',
  );
});

test('rewatchActionPath mirrors the progress-card routes', () => {
  assert.equal(
    rewatchActionPath({ mediaType: 'tv', source: 'tmdb', mediaId: '7' }),
    '/api/v1/media/tv/tmdb/7/rewatch/',
  );
  assert.equal(
    rewatchActionPath({ mediaType: 'season', source: 'tmdb', mediaId: '7', seasonNumber: 2 }),
    '/api/v1/media/tv/tmdb/7/2/rewatch/',
  );
  assert.equal(
    rewatchActionPath({ mediaType: 'season', libraryMediaType: 'anime', source: 'tmdb', mediaId: '7', seasonNumber: 2 }),
    '/api/v1/media/tv/tmdb/7/2/rewatch/?library_media_type=anime',
  );
});

test('a grouped anime show asks for the progress card, MAL anime does not', () => {
  const show = { mediaType: 'anime', source: 'tmdb', mediaId: '46298' };
  assert.equal(hasProgressCard(show), true);
  assert.equal(hasProgressCard({ ...show, source: 'tvdb' }), true);
  assert.equal(hasProgressCard({ ...show, source: 'mal' }), false);
  assert.equal(hasProgressCard({ ...show, mediaType: 'movie' }), false);
  assert.equal(mediaPath(show), '/api/v1/media/anime/tmdb/46298');
  assert.equal(rewatchActionPath(show), '/api/v1/media/anime/tmdb/46298/rewatch/');
});

test('identityKey separates episodes of one show', () => {
  const base = { mediaType: 'episode', source: 'tmdb', mediaId: '7', seasonNumber: 1 };
  assert.notEqual(identityKey({ ...base, episodeNumber: 1 }), identityKey({ ...base, episodeNumber: 2 }));
  assert.equal(identityKey(null), '');
});

test('episodesFromPayload keeps the season and episode on each row identity', () => {
  const rows = episodesFromPayload(
    { results: [{ item: { episode_number: 3, title: 'Three' }, air_date: '2014-03-09', end_date: '2026-01-02T00:00:00Z' }] },
    { source: 'tmdb', mediaId: '7' },
    2,
  );
  assert.deepEqual(rows[0].identity, {
    mediaType: 'episode', source: 'tmdb', mediaId: '7', seasonNumber: 2, episodeNumber: 3,
  });
  assert.equal(rows[0].watched, true);
  assert.match(rows[0].airDate, /2014/);
  assert.match(rows[0].dateLabel, /2026/);
});

test('activityLineWithWatched puts the watched time in front like the web hero', () => {
  assert.equal(activityLineWithWatched('Progress: 4/6', '2h 48min'), '2h 48min (4/6)');
  assert.equal(activityLineWithWatched('Progress: 4/6', ''), 'Progress: 4/6');
  assert.equal(activityLineWithWatched('', '42min'), '42min');
});

test('season episode rows respect a linked or detached watch even with older physical state', () => {
  const row = { item: { episode_number: 1 }, air_date: '2014-03-09', status: 3, end_date: '2024-01-02T20:00:00Z' };
  const [detached, linked, completionOnly] = episodesFromPayload([
    { ...row, watched: false },
    { ...row, watched: true, watch_count: 3, last_watched_at: '2025-04-08T20:00:00Z' },
    { ...row, watched: true },
  ], { source: 'tmdb', mediaId: '7' }, 1);
  assert.equal(detached.watched, false);
  assert.equal(detached.history.summary, '');
  assert.equal(detached.endedLabel, '');
  assert.equal(detached.playsLabel, '');
  assert.equal(detached.dateLabel, detached.airDate);
  assert.equal(linked.playsLabel, '3× watched');
  assert.match(linked.history.summary, /2025/);
  assert.match(linked.endedLabel, /2025/);
  assert.equal(completionOnly.history.summary, 'Watched');
  assert.equal(completionOnly.playsLabel, 'Watched');
  assert.equal(completionOnly.endedLabel, '');
});

test('hero duration, progress, metadata and dates follow the PWA order', () => {
  assert.deepEqual(detailHeaderText({
    duration_text: '2h 48min watched',
    primary_text: 'Progress: 4/6',
    date_start: '2026-01-18',
    date_end: '2026-01-20',
  }, { first_air_date: '2024-06-02', runtime: '42min' }), {
    activityText: 'Jan. 18, 2026 - Jan. 20, 2026 • 2h 48min watched',
    mobileMeta: '',
    headerMeta: '2024 · 42min',
  });
  assert.deepEqual(detailHeaderText({
    primary_text: 'Progress: 4/6',
    date_start: '2026-01-18',
    date_end: '2026-01-20',
  }, { first_air_date: '2024-06-02', runtime: '42min' }), {
    activityText: 'Jan. 18, 2026 - Jan. 20, 2026',
    mobileMeta: '',
    headerMeta: '2024 · 42min',
  });
});

test('hero dates use the server timezone and user format and collapse a local day', () => {
  const previous = getDatePreferences();
  try {
    setDatePreferences({ timeZone: 'America/Chicago', dateFormat: 'd_m_yyyy' });
    assert.deepEqual(detailHeaderText({
      primary_text: 'Played once',
      date_start: '2026-11-11T01:00:00Z',
      date_end: '2026-11-11T04:00:00Z',
    }), { activityText: '10/11/2026', mobileMeta: '', headerMeta: '' });
    assert.equal(detailHeaderText({
      primary_text: 'Played once',
      date_start: '2026-11-11T01:00:00Z',
      date_end: '2026-11-12T04:00:00Z',
      collapse_same_day: true,
    }).activityText, '10/11/2026');
  } finally {
    setDatePreferences(previous);
  }
});

test('hero omits missing or invalid dates without raw timestamps or duplicate metadata', () => {
  assert.deepEqual(detailHeaderText(null, { release_date: '2012-07-28', runtime: '1h 30min' }), {
    activityText: '', mobileMeta: '2012 · 1h 30min', headerMeta: '2012 · 1h 30min',
  });
  assert.deepEqual(detailHeaderText({ primary_text: 'Read once', date_end: 'not-a-date' }, { year: 2021 }), {
    activityText: 'Read once', mobileMeta: '', headerMeta: '2021',
  });
  assert.deepEqual(detailHeaderText({ date_start: '2026-01-18' }), {
    activityText: 'Jan. 18, 2026', mobileMeta: '', headerMeta: '',
  });
  for (const verb of ['watched', 'played', 'listened', 'read']) {
    assert.equal(detailHeaderText({ duration_text: `45min ${verb}` }).activityText, `45min ${verb}`);
  }
  assert.deepEqual(detailHeaderText({}, { start_year: 1997 }), {
    activityText: '', mobileMeta: '1997', headerMeta: '1997',
  });
  assert.deepEqual(detailHeaderText(null, null), { activityText: '', mobileMeta: '', headerMeta: '' });
});

test('activityLine matches the web subtitle', () => {
  assert.equal(activityLine({ mediaType: 'movie', runtime: '1h 58min', plays: 1 }), '1h 58min (Watched once)');
  assert.equal(activityLine({ mediaType: 'movie', runtime: '1h 58min', plays: 3 }), '1h 58min (Watched 3 times)');
  assert.equal(activityLine({ mediaType: 'game', runtime: '', plays: 2 }), 'Played 2 times');
  assert.equal(activityLine({ mediaType: 'movie', runtime: '', plays: 0 }), '');
});

test('notes and history rows come from the consumptions', () => {
  const rows = [
    { consumption_id: 4, status: 3, notes: 'great', end_date: '2026-03-01T00:00:00Z', score: 9, review_visibility: 'public', review_contains_spoilers: true },
    { consumption_id: 3, status: 3, notes: '  ', end_date: '2026-01-01T00:00:00Z' },
  ];
  assert.equal(notesFromConsumptions(rows).length, 1);
  assert.equal(notesFromConsumptions(rows)[0].id, '4');
  assert.equal(notesFromConsumptions(rows)[0].reviewVisibility, 'public');
  assert.equal(notesFromConsumptions(rows)[0].reviewContainsSpoilers, true);
  const history = historyFromConsumptions(rows);
  assert.equal(history.length, 2);
  assert.equal(history[0].title, 'Completed');
  assert.match(history[0].detail, /Score 9/);
});

test('detailRows prefers the provider details and hides empty values', () => {
  const rows = detailRows({
    details: { release_date: '2020-01-02', runtime: '1h 58min', country: ['US', 'GB'], tvdb_id: 5, studios: [] },
  });
  assert.deepEqual(rows, [
    { label: 'Release Date', value: 'Jan. 2, 2020' },
    { label: 'RUNTIME', value: '1h 58min' },
    { label: 'Country', value: 'US, GB' },
  ]);
});

test('detail model reads provider scores, cast and recommendations', () => {
  const model = detailModelFromPayloads({
    item: { title: 'Card' },
    identity: { mediaType: 'movie', source: 'tmdb', mediaId: '1' },
    detail: {
      title: 'Real', source: 'tmdb', score: 7.84, score_count: 10, imdb_rating: 8.2, imdb_rating_count: 1,
      cast: [{ person_id: '9', name: 'Ann', role: 'Lead', image: 'https://img/a.jpg' }, { name: '' }],
      crew: [],
      related: { recommendations: [{ media_id: 5, media_type: 'movie', title: 'Other', image: 'https://img/o.jpg' }] },
      details: { runtime: '2h' },
      consumptions: [],
    },
  });
  assert.equal(model.title, 'Real');
  assert.deepEqual(model.providerScores.map(chip => chip.value), ['7.8', '8.2']);
  assert.equal(model.cast.length, 1);
  assert.equal(model.recommendations[0].identity.mediaId, '5');
  assert.equal(model.canRequest, true);
});

test('watch providers come from the metadata projection', () => {
  const model = detailModelFromPayloads({
    item: { title: 'X' },
    metadata: { fields: { title: 'X' }, watch_providers: { us: ['Netflix'] } },
  });
  assert.deepEqual(model.watchProviders, [{ market: 'US', names: ['Netflix'] }]);
});

test('trackingFromPayloads carries the ids the write controls need', async () => {
  const { trackingFromPayloads } = await import('./detailTransportCore.js');
  const tracked = trackingFromPayloads({
    identity: { mediaType: 'movie', source: 'tmdb', mediaId: '603' },
    metadata: { item_id: 12, attribution: { source_url: 'https://example.test/603', source: 'tmdb' } },
    state: { tracked: true, consumptions: [
      { consumption_id: 4, status: 3, score: 8, end_date: '2026-01-02T00:00:00Z', notes: 'Again' },
      { consumption_id: 3, status: 3, score: null, end_date: null, notes: '' },
    ] },
  });
  assert.equal(tracked.catalogItemId, 12);
  assert.equal(tracked.tracked, true);
  assert.equal(tracked.tracking.id, 4);
  assert.equal(tracked.score, 8);
  assert.equal(tracked.plays, 1);
  assert.deepEqual(tracked.notes.map(note => [note.id, note.text]), [['4', 'Again']]);
  assert.deepEqual(tracked.history.map(entry => entry.id), ['4', '3']);
  assert.equal(tracked.sourceUrl, 'https://example.test/603');
  assert.equal(tracked.sourceName, 'TMDB');
  // Untracked, or both reads failed: every control that needs an id stays off.
  const none = trackingFromPayloads({ identity: { source: 'manual' }, metadata: null, state: null });
  assert.deepEqual([none.tracked, none.tracking, none.catalogItemId, none.notes, none.history, none.sourceUrl],
    [false, null, null, [], [], '']);
});


test('episode scores use display scale and preserve explicit capability denials', () => {
  const identity = { source: 'tmdb', mediaId: '7' };
  const [row, cleared, legacy] = episodesFromPayload({ results: [
    { item: { episode_number: 1 }, score: 8, display_score: 4, scale_max: 5, can_rate: false, can_list: false, can_watch: false, can_collect: false },
    { item: { episode_number: 2 }, score: 8, display_score: null, scale_max: 5 },
    { item: { episode_number: 3 }, score: 8, scale_max: 5, can_collect: true },
  ] }, identity, 2);
  assert.equal(row.score, 4);
  assert.equal(row.scaleMax, 5);
  assert.equal(row.canRate, false);
  assert.equal(row.canList, false);
  assert.equal(row.canWatch, false);
  assert.equal(row.canCollect, false);
  assert.equal(cleared.score, null);
  assert.equal(legacy.score, 4);
  assert.equal(legacy.canCollect, true);
});

test('repeat history preserves instance coordinates, display rating and edit permissions', () => {
  const result = trackingEntriesFromPayload({ tracking_entries_count: 55, tracking_entries_has_more: true,
    tracking_entries: [{ id: 42, media_type: 'season', identity: { mediaType: 'tv', detailType: 'season', source: 'tmdb', mediaId: '7', seasonNumber: 2, instanceId: 42 },
      status: 3, display_score: 4, scale_max: 5, formatted_progress: 6, max_progress: 6,
      start_date: '2026-01-18', end_date: '2026-01-20', notes: 'A repeat', can_edit: false }] });
  assert.equal(result.count, 55);
  assert.equal(result.hasMore, true);
  assert.equal(result.entries[0].identity.instanceId, 42);
  assert.equal(result.entries[0].identity.mediaType, 'season');
  assert.equal(result.entries[0].identity.seasonNumber, 2);
  assert.equal(result.entries[0].scoreLabel, '4/5');
  assert.equal(result.entries[0].statusLabel, 'Completed');
  assert.equal(result.entries[0].progressLabel, '6/6');
  assert.equal(result.entries[0].editable, false);
  assert.equal(result.entries[0].notes, 'A repeat');
  assert.deepEqual(trackingEntriesFromPayload(), { entries: [], count: 0, hasMore: false });
});

test('tracking entries show volume progress without replacing chapters', () => {
  const result = trackingEntriesFromPayload({
    tracking_entries: [{
      id: 7, media_type: 'manga',
      identity: { mediaType: 'manga', source: 'mal', mediaId: '1', instanceId: 7 },
      status: 1, progress: 20, formatted_progress: '20', max_progress: 64,
      progress_volumes: 4, max_progress_volumes: 10, can_edit: true,
    }],
  });

  assert.equal(result.entries[0].progressLabel, '20/64 · Vol. 4/10');
  assert.equal(result.entries[0].progressVolumes, 4);
  assert.equal(result.entries[0].maxProgressVolumes, 10);
});

test('trackingFromState carries a volume count when the server sends one', () => {
  const tracking = trackingFromState({
    tracked: true,
    consumptions: [{ status: 1, progress: 20, progress_volumes: 4 }],
  });

  assert.equal(tracking.progressVolumes, 4);
});

test('recorded detail answers carry every tracking field the detail page reads', () => {
  const tracked = recorded('detail-movie-tracked');
  assertFields(tracked, {
    title: 'string', identity: 'object', artwork: 'object', read_only: 'boolean', public_view: 'boolean',
    capabilities: 'object', viewer_rating: 'object', score_chips: 'array', tag_sections: 'array',
    facts: 'array', tracking: 'object', tracking_entries: 'array',
    tracking_entries_count: 'number', tracking_entries_has_more: 'boolean',
  }, 'detail');
  assertFields(tracked.identity, { media_type: 'string', source: 'string', media_id: 'string' }, 'detail.identity');
  assertFields(tracked.tracking, { status: 'string', score: ['number', 'null'], progress: ['number', 'null'] }, 'detail.tracking');
  assertFields(tracked.viewer_rating, { enabled: 'boolean', scale_max: 'number', value: ['number', 'null'] }, 'detail.viewer_rating');
  assertFields(tracked.capabilities, { can_update: 'boolean', can_track: 'boolean', can_request_seerr: 'boolean' }, 'detail.capabilities');
  tracked.tracking_entries.forEach((entry, index) => assertFields(entry, {
    id: 'number', status: 'string', display_score: ['number', 'null'], scale_max: 'number',
    start_date: ['string', 'null'], end_date: ['string', 'null'], notes: 'string', can_edit: 'boolean',
    media_type: 'string', identity: 'object',
  }, `detail.tracking_entries[${index}]`));

  // The History section: entries, their count and "show more".
  const history = trackingEntriesFromPayload(tracked);
  assert.ok(history.entries.length > 0);
  assert.equal(history.count, tracked.tracking_entries_count);
  assert.equal(history.hasMore, tracked.tracking_entries_has_more);
  history.entries.forEach(entry => {
    assert.ok(entry.id && entry.statusLabel, 'each play shows its status');
    assert.ok(entry.identity.mediaType && entry.identity.source && entry.identity.mediaId);
  });
  assert.ok(trackingFactsFromPayload(tracked).some(fact => fact.label === 'Status'));
  assert.equal(viewerRatingFromPayload(tracked).value, tracked.viewer_rating.value);
  assert.ok(Array.isArray(scoreChipsFromPayload(tracked)));

  const untracked = recorded('detail-movie-untracked');
  assertFields(untracked, { tracking: 'null', tracking_entries: 'array', tracking_entries_count: 'number', capabilities: 'object' }, 'untracked detail');
  assert.deepEqual(trackingEntriesFromPayload(untracked), { entries: [], count: 0, hasMore: false });
  assert.equal(viewerRatingFromPayload(untracked), null);
  assert.equal(untracked.capabilities.can_track, true);
});

test('shared floppyIdentity parsers enforce strict UUIDs and preserve or strip prefixes as requested', async () => {
  const {
    parseFloppyRef,
    parseFloppyPath,
    resolveFloppyActionPath,
    metadataFieldRequest,
    floppyActionKey,
    floppyEditionOptions,
  } = await import('../../../frontend/ui/floppyIdentity.js');
  const uuid = 'a6d29bd9-ac67-40fd-9e6d-f41e31731848';
  assert.equal(parseFloppyRef(`https://example.test/dw/floppy/movie/${uuid}/?x=1`), uuid);
  assert.equal(parseFloppyRef('not-a-uuid'), null);
  assert.deepEqual(parseFloppyPath(`/dw/floppy/season/${uuid}/`), { floppyKind: 'season', floppyId: uuid });
  assert.equal(
    resolveFloppyActionPath(`/dw/api/v1/floppy/movie/${uuid}/watch/`, { kind: 'movie', id: uuid, action: 'watch' }),
    `/api/v1/floppy/movie/${uuid}/watch/`,
  );
  assert.equal(resolveFloppyActionPath(`/api/v1/floppy/movie/${uuid}/watch/`, { kind: 'episode' }), null);
  assert.equal(resolveFloppyActionPath('/api/v1/floppy/movie/000000000000000000000000000000000000/watch/'), null);
  const template = `/dw/api/v1/floppy/movie/${uuid}/fields/{field}/`;
  assert.deepEqual(metadataFieldRequest(template, 'title', 'Custom', { stripPrefix: false }), {
    path: `/dw/api/v1/floppy/movie/${uuid}/fields/title/`, method: 'PUT', body: { value: 'Custom' },
  });
  assert.deepEqual(metadataFieldRequest(template, 'title', null, { stripPrefix: true }), {
    path: `/api/v1/floppy/movie/${uuid}/fields/title/`, method: 'DELETE', body: undefined,
  });
  assert.equal(metadataFieldRequest(template, '../bad', 'x'), null);
  assert.equal(floppyActionKey('link', { scope: 'shared' }), 'shared_link');
  assert.equal(floppyActionKey('link', { scope: 'personal' }), 'personal_link');
  assert.equal(floppyActionKey('unlink', { relationship: 'source' }), 'source_unlink');
  assert.deepEqual(floppyEditionOptions([{ floppy_id: uuid, title: 'Cut', source: 'tmdb' }]), [
    { value: '', label: 'Choose an edition' },
    { value: uuid, label: 'Cut (tmdb)' },
  ]);
});

test('Rotten Tomatoes meters keep distinct visible labels alongside counts', async () => {
  const { mergeScoreChips } = await import('./detailTransportCore.js');
  const chips = mergeScoreChips([], {
    chips: [
      { provider: 'rottentomatoes', key: 'tomatometer', label: 'Tomatometer', value: '94%', count: '120 reviews' },
      { provider: 'rottentomatoes', key: 'popcornmeter', label: 'Popcornmeter', value: '90%', count: '1,000+ ratings' },
    ],
  });
  assert.deepEqual(chips.map(({ visibleLabel, value, count }) => [visibleLabel, value, count]), [
    ['Tomatometer', '94%', '120 reviews'],
    ['Popcornmeter', '90%', '1,000+ ratings'],
  ]);
});

test('mergeScoreChips maps provider chips with fallback logo and preserves zero-vote ratings', async () => {
  const { mergeScoreChips, resolveServerUrl, collectionCopySummary } = await import('./detailTransportCore.js');
  const chips = mergeScoreChips([], {
    chips: [
      { key: 'provider', label: 'tmdb', rating: 7.8, count: 0 },
      { key: 'imdb', label: 'IMDb', rating: 8.4, count: 1200 },
    ],
    logos: { imdb: '/static/imdb.svg' },
  }, '/static/tmdb.svg');
  assert.deepEqual(chips, [
    { key: 'provider', provider: undefined, label: 'TMDB', value: '7.8', count: '0 votes', graph: 'provider', logo: '/static/tmdb.svg' },
    { key: 'imdb', label: 'IMDb', value: '8.4', count: '1,200 ratings', url: '', logo: '/static/imdb.svg', graph: null },
  ]);
  const withServerLogo = mergeScoreChips([], {
    chips: [{ key: 'provider', label: 'tvdb', rating: 0, count: 1 }],
    logos: { provider: '/static/tvdb.svg' },
  }, '/static/fallback.svg');
  assert.equal(withServerLogo[0].value, '0.0');
  assert.equal(withServerLogo[0].count, '1 vote');
  assert.equal(withServerLogo[0].logo, '/static/tvdb.svg');
  assert.equal(resolveServerUrl('/media/a.jpg', 'https://host.test/app/'), 'https://host.test/media/a.jpg');
  assert.equal(resolveServerUrl('https://cdn.test/a.jpg', 'https://host.test'), 'https://cdn.test/a.jpg');
  assert.equal(
    collectionCopySummary({ media_type: '4K UHD', resolution: '2160p', hdr: 'Dolby Vision', is_3d: true }),
    '4K UHD \u00b7 2160p \u00b7 Dolby Vision \u00b7 3D',
  );
  assert.equal(collectionCopySummary({ media_type: 'Blu-ray', is_3d: false }), 'Blu-ray');
  assert.equal(collectionCopySummary({}), '');
});

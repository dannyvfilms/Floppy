import assert from 'node:assert/strict';
import test from 'node:test';
import {
  libraryPath,
  libraryProgressFromRow,
  libraryQuery,
  mediaCardModelFromRow,
  mediaRowsFromPayload,
  createRemoteLibraryActions,
  addableLists,
} from './libraryTransportCore.js';
import { assertFields, recorded } from './recordedAnswers.mjs';

test('library query maps filter-bar state to the shared API filter contract', () => {
  assert.deepEqual(libraryQuery({
    mediaType: 'all', limit: 30, offset: 30, search: 'orbit',
    statuses: ['completed', 'no_status'], sort: 'date_added', direction: 'desc',
    ranges: {
      rating: { from: '6', to: '9' },
      dateAdded: { within: '3', unit: 'weeks' },
    },
    fields: { genre: 'Drama', year: '2024', selectedTags: ['favorite'] },
    modes: { tags: 'and' },
  }), {
    limit: 30, offset: 30, media_type: 'all', search: 'orbit',
    status: ['completed', 'no_status'], sort: 'date_added', direction: 'desc',
    rating_min: '6', rating_max: '9', date_added_within: '3',
    date_added_within_unit: 'weeks', genre: 'Drama', year: '2024',
    tag: ['favorite'], tag_mode: 'and',
  });
});

test('separate entries keep distinct selection keys and write the addressed physical tracker', async () => {
  const item = { media_type: 'movie', library_media_type: 'movie', media_id: '77', source: 'tmdb' };
  const rows = mediaRowsFromPayload([3, 5].map(entry_id => ({ id: 42, item_id: 'tmdb_77', item, entry_id })));
  assert.notEqual(rows[0].id, rows[1].id);
  assert.deepEqual(rows.map(row => row.identity.itemId), [42, 42]);
  const calls = [];
  const actions = createRemoteLibraryActions((path, options) => { calls.push({ path, options }); });
  await actions.load({ mediaType: 'movie', separate_entries: '1' });
  await actions.update({ identity: rows[0].identity, values: { score: 8 } });
  await actions.remove({ identity: rows[1].identity });
  assert.equal(calls[0].options.query.separate_entries, '1');
  assert.equal(calls[1].path, '/api/v1/media/movie/tmdb/77/history/3/?tracker_item_id=42&library_media_type=movie');
  assert.equal(calls[2].path, '/api/v1/media/movie/tmdb/77/history/5/?tracker_item_id=42&library_media_type=movie');
});

test('library path uses the all-media endpoint for the all type', () => {
  assert.equal(libraryPath('all'), '/api/v1/media/');
  assert.equal(libraryPath('movie'), '/api/v1/media/movie/');
  assert.equal(libraryPath('music', 'artists'), '/api/v1/music/artists/');
  assert.equal(libraryPath('comic', 'issues'), '/api/v1/media/comicissue/');
});

test('payload rows retain real tracker identity and map to card shapes', () => {
  const [row] = mediaRowsFromPayload({ results: [{
    id: 42, item_id: 42, tracked: true, status: 1, score: 8,
    progress: 4, episodes_left: 6, progress_unit: 'episodes',
    item: { media_type: 'tv', library_media_type: 'tv', source: 'tmdb', media_id: '99',
      title: 'The Quiet Orbit', image: 'https://example.test/poster.jpg', release_datetime: '2024-01-01' },
  }] });
  const card = mediaCardModelFromRow(row.media);
  assert.equal(row.identity.mediaId, '99');
  assert.equal(card.shape, 'poster');
  assert.equal(card.title, 'The Quiet Orbit');
  assert.equal(card.progressBar.percent, 40);
  assert.equal(card.rating.value, 8);
});

test('a video card shows time, and only episodic rows say episodes', () => {
  const label = (mediaType, row) => {
    const [out] = mediaRowsFromPayload({ results: [{ id: 1, item: { media_type: mediaType, title: 'T' }, ...row }] });
    return out.cells.progress.text + out.cells.progress.maxText;
  };
  assert.equal(label('video', { progress: 4145, progress_unit: 'seconds' }), '1:09:05');
  assert.equal(label('video', { progress: 38, progress_unit: 'seconds' }), '0:38');
  assert.doesNotMatch(label('video', { progress: 0, progress_unit: 'seconds' }), /0|episode/);
  assert.equal(label('book', { progress: 45, progress_unit: 'percentage' }), '45%');
  assert.equal(label('tv', { progress: 3 }), '3 episodes');
  assert.equal(label('video', { progress: 12 }), '12');
});

test('library progress changer reads episode counts from the loaded row', () => {
  const seasonRow = {
    progress: 1, episodes_left: 1, progress_unit: 'episodes',
    item: { media_type: 'season', season_number: 2 },
  };
  assert.deepEqual(libraryProgressFromRow(seasonRow), {
    value: '1', max: '2', unit: 'Episodes', showMax: true,
    canDecrease: true, canIncrease: true,
    decreaseLabel: 'Decrease progress', increaseLabel: 'Increase progress',
  });
  const completeRow = { ...seasonRow, progress: 2, episodes_left: 0 };
  assert.equal(libraryProgressFromRow(completeRow).canIncrease, false);
  assert.equal(libraryProgressFromRow({ ...seasonRow, progress: 0 }).canDecrease, false);
  assert.equal(libraryProgressFromRow({ ...seasonRow, progress: 1 }).unit, 'Episodes');
  assert.equal(libraryProgressFromRow({
    progress: 1, episodes_left: 0, item: { media_type: 'tv' },
  }).unit, 'Episode');
  assert.equal(libraryProgressFromRow({ progress: 1, item: { media_type: 'anime' } }), null);
  assert.equal(libraryProgressFromRow({ progress: null, item: { media_type: 'tv' } }), null);
});

test('season rows carry their season number in the library identity', () => {
  const [row] = mediaRowsFromPayload({ results: [{
    id: 7, status: 'In progress', progress: 1, episodes_left: 2,
    item: { media_type: 'season', library_media_type: 'season', source: 'tmdb',
      media_id: '99', season_number: 3, title: 'Show · Season 3' },
  }] });
  assert.equal(row.identity.seasonNumber, 3);
  assert.equal(row.identity.mediaType, 'season');
});

test('card projection keeps missing artwork, score and progress nullable', () => {
  const card = mediaCardModelFromRow({ item: { media_type: 'music', title: 'Untitled' }, tracked: false });
  assert.equal(card.shape, 'square');
  assert.equal(card.image.src, null);
  assert.equal(card.rating, null);
  assert.equal(card.progressBar, null);
});

test('native library writes use scoped bulk endpoints and preserve item identity', async () => {
  const calls = [];
  const transport = createRemoteLibraryActions(async (path, options) => {
    calls.push({ path, options });
    return { operation_id: 'op-1' };
  });
  const rows = [{ identity: { itemId: 7 } }, { identity: { itemId: 9 } }];
  await transport.bulkCollection({ rows });
  await transport.bulkAddToList({ listId: 12, rows });
  await transport.startBulkPlays({ rows, options: { scope: 'aired' }, dryRun: true });
  await transport.bulkDelete({ rows: [...rows, { identity: {} }] });
  assert.deepEqual(calls.map(call => [call.path, call.options.json]), [
    ['/api/v1/library/bulk/collection/', { item_ids: [7, 9] }],
    ['/api/v1/lists/12/items/bulk/', { item_ids: [7, 9] }],
    ['/api/v1/library/bulk/plays/', { item_ids: [7, 9], options: { scope: 'aired' }, dry_run: true }],
    ['/api/v1/library/bulk/delete/', { item_ids: [7, 9] }],
  ]);
});

test('"Last watched" asks the media API for the same order as the web', async () => {
  // app.tests.test_list_semantics reads the API with last_watched for this
  // reason; end_date there is the literal completion date.
  const calls = [];
  const transport = createRemoteLibraryActions(async (path, options) => {
    calls.push({ path, query: options.query });
    return {};
  });
  await transport.load({ mediaType: 'movie', sort: 'end_date', direction: 'desc' });
  await transport.load({ mediaType: 'all', sort: 'end_date' });
  await transport.load({ mediaType: 'music', subview: 'albums', sort: 'end_date' });
  await transport.load({ mediaType: 'movie', sort: 'start_date' });
  assert.deepEqual(calls.map(call => [call.path, call.query.sort]), [
    ['/api/v1/media/movie/', 'last_watched'],
    ['/api/v1/media/', 'last_watched'],
    ['/api/v1/music/albums/', 'end_date'],
    ['/api/v1/media/movie/', 'start_date'],
  ]);
});

test('filter sections follow the server option lists and leave out empty ones', async () => {
  const { libraryFilterSections } = await import('./libraryTransportCore.js');
  const sections = libraryFilterSections({
    genres: ['Action'], implied_genres: [], years: [{ value: '2024', label: '2024' }],
    sources: [{ value: 'tmdb', label: 'TMDB' }], media_statuses: [],
    languages: [{ value: 'English', label: 'English' }], show_languages: true,
    countries: [{ value: 'US', label: 'US' }], show_countries: false,
    platforms: [{ value: 'pc', label: 'PC' }], show_platforms: true,
    authors: [{ value: 'a', label: 'A' }], show_authors: true, author_is_channel: true,
    show_progress: true,
  });
  assert.deepEqual(sections.map(section => section.key), [
    'rating', 'collection', 'progress', 'genre', 'year', 'release', 'source', 'language', 'platform', 'author',
  ]);
  assert.equal(sections.find(section => section.key === 'author').label, 'Channel');
  assert.equal(sections.find(section => section.key === 'platform').type, 'multi');
  assert.deepEqual(sections.find(section => section.key === 'genre').options, [{ value: 'Action', label: 'Action' }]);
  // No payload: only the sections that need no list.
  assert.deepEqual(libraryFilterSections(null).map(section => section.key), ['rating', 'collection', 'release']);
});

test('filter options, matching ids, preferences and share view call their endpoints', async () => {
  const calls = [];
  const transport = createRemoteLibraryActions(async (path, options) => {
    calls.push({ path, options });
    if (path.endsWith('/item-ids/')) return { item_ids: [3, '4', 'x'] };
    if (path.endsWith('/share-view/')) return { url: '/list/9' };
    return {};
  });
  const state = { mediaType: 'movie', statuses: ['planning'], sort: 'score', direction: 'desc',
    fields: { genre: 'Action', tags: ['favorite'], platform: ['pc'] }, modes: { tags: 'not', platform: 'and' }, subview: 'items' };
  await transport.loadFilterOptions(state);
  assert.deepEqual(await transport.loadItemIds(state), [3, 4]);
  await transport.loadPreferences('movie');
  await transport.savePreferences('movie', { layout: 'table' });
  assert.equal(await transport.shareView(state), '/list/9');
  assert.deepEqual(calls.map(call => call.path), [
    '/api/v1/media/movie/filter-options/', '/api/v1/media/movie/item-ids/',
    '/api/v1/library/preferences/movie/', '/api/v1/library/preferences/movie/', '/api/v1/library/share-view/',
  ]);
  assert.deepEqual(calls[0].options.query, {
    status: ['planning'], genre: 'Action', tag: ['favorite'], platform: ['pc'], tag_mode: 'not', platform_mode: 'and',
  });
  assert.equal(calls[1].options.query.sort, 'score');
  assert.deepEqual(calls[3].options, { method: 'PATCH', body: { layout: 'table' } });
  assert.equal(calls[4].options.body.mediaType, 'movie');
  assert.equal(calls[4].options.body.query.limit, undefined);
});

test('Videos sends Title and its operator together with the Channel filter', async () => {
  const { libraryFilterSections } = await import('./libraryTransportCore.js');
  const modes = [{ value: 'is', label: 'Is' }, { value: 'contains', label: 'Contains' }];
  const title = libraryFilterSections({ title_modes: modes })[0];
  assert.equal(title.type, 'text');
  assert.deepEqual(title.modes, modes);
  const calls = [];
  const transport = createRemoteLibraryActions(async (path, options) => {
    calls.push({ path, options });
    return { item_ids: [] };
  });
  await transport.loadItemIds({ mediaType: 'video',
    fields: { title: 'Redstone', author: 'builder' }, modes: { title: 'is' } });
  assert.deepEqual(calls[0].options.query, { title: 'Redstone', title_mode: 'is', author: 'builder' });
});

test('Videos offers the Format section and sends video_format with the query', async () => {
  const { libraryFilterSections } = await import('./libraryTransportCore.js');
  const sections = libraryFilterSections({
    show_video_formats: true,
    video_formats: [
      { value: 'short', label: 'Short-form' },
      { value: 'unknown', label: 'Unknown' },
    ],
  });
  const format = sections.find(section => section.key === 'video_format');
  assert.equal(format.label, 'Format');
  assert.deepEqual(format.options, [
    { value: 'short', label: 'Short-form' },
    { value: 'unknown', label: 'Unknown' },
  ]);
  // Without the server flag (other media types) there is no such section.
  assert.equal(
    libraryFilterSections({}).some(section => section.key === 'video_format'),
    false,
  );
  const calls = [];
  const transport = createRemoteLibraryActions(async (path, options) => {
    calls.push({ path, options });
    return { item_ids: [] };
  });
  await transport.loadItemIds({ mediaType: 'video', fields: { video_format: 'short' } });
  assert.deepEqual(calls[0].options.query, { video_format: 'short' });
});

test('podcast shows map to show rows and card actions carry the item identity', async () => {
  const { cardActionsFor } = await import('./libraryTransportCore.js');
  assert.equal(libraryPath('podcast', 'shows'), '/api/v1/podcasts/shows/');
  const [row] = mediaRowsFromPayload({ results: [{ id: 5, title: 'Tape', author: 'Seed', source: 'pocketcasts',
    podcast_uuid: 'abc', tracker: { status: 'In progress', score: null } }] }, { subview: 'shows' });
  assert.equal(row.title, 'Tape');
  assert.deepEqual([row.identity.entityType, row.identity.entityId, row.identity.mediaType], ['show', 5, 'podcast']);
  assert.equal(mediaCardModelFromRow(row.media).statusChip.status, 'In progress');
  const identity = { mediaType: 'movie', source: 'tmdb', mediaId: '603' };
  const actions = cardActionsFor('The Matrix', identity);
  assert.deepEqual(actions.items.map(item => item.modal || item.href), ['track', 'lists', '/history']);
  assert.equal(actions.media, identity);
});

test('library cards load the server card size and keep the full image for Detail', () => {
  const row = {
    id: 7,
    status: 'Completed',
    item: {
      media_type: 'game', source: 'igdb', media_id: '1', title: 'Portal 2',
      image: 'https://images.igdb.com/igdb/image/upload/t_original/co1rs4.jpg',
      card_image: 'https://images.igdb.com/igdb/image/upload/t_cover_big_2x/co1rs4.jpg',
    },
  };
  assert.equal(mediaCardModelFromRow(row).image.src, row.item.card_image);
  const [mapped] = mediaRowsFromPayload({ results: [row] });
  assert.equal(mapped.identity.image, row.item.image);
  assert.equal(mapped.cells.image.src, row.item.card_image);
  const older = { ...row, item: { ...row.item, card_image: undefined } };
  assert.equal(mediaCardModelFromRow(older).image.src, row.item.image);
});

test('recorded library answers carry every field a library row reads', () => {
  const payload = recorded('library-movie');
  assertFields(payload, { results: 'array', pagination: 'object' }, 'library');
  assertFields(payload.pagination, { total: 'number', next: ['string', 'null'] }, 'library.pagination');
  assert.ok(payload.results.length > 0);
  payload.results.forEach((row, index) => {
    const where = `library.results[${index}]`;
    assertFields(row, {
      id: 'number', item_id: 'string', status: 'number', score: ['number', 'null'],
      progress: ['number', 'null'], progress_unit: ['string', 'null'], episodes_left: ['number', 'null'],
      start_date: ['string', 'null'], end_date: ['string', 'null'], created_at: 'string', item: 'object',
    }, where);
    assertFields(row.item, {
      title: 'string', media_type: 'string', library_media_type: ['string', 'null'], source: 'string',
      media_id: 'string', image: ['string', 'null'], release_datetime: ['string', 'null'],
      genres: 'array', runtime_minutes: ['number', 'null'],
    }, `${where}.item`);
  });

  const rows = mediaRowsFromPayload(payload);
  assert.equal(rows.length, payload.results.length);
  rows.forEach(row => {
    assert.ok(row.title && row.identity.mediaType && row.identity.source && row.identity.mediaId);
    assert.notEqual(row.cells.status.text, '—', `${row.title} shows its tracking status`);
  });

  const empty = recorded('library-movie-empty');
  assert.deepEqual(mediaRowsFromPayload(empty), []);
  assert.equal(empty.pagination.total, 0);
});

test('library cards use the web card shape: posters for games, landscape only for video', () => {
  const shape = media_type => mediaCardModelFromRow({ item: { media_type, title: 'T' } }).shape;
  assert.deepEqual(['game', 'boardgame', 'movie', 'video', 'music'].map(shape),
    ['poster', 'poster', 'poster', 'landscape', 'square']);
});

test('a game with several plays shows their total and edits its own entry', () => {
  const [row] = mediaRowsFromPayload([{
    item: { media_type: 'game', title: 'Game' }, progress: 42, total_progress: 105, progress_unit: 'minutes',
  }]);
  assert.equal(row.cells.progress.text, '1h 45min');
  assert.match(JSON.stringify(mediaCardModelFromRow(row.media).lines), /1h 45min played/);
  assert.equal(row.sort.progress, 105);
  assert.equal(row.track.progressValue, '42');
});

test('bulk Add to list offers only lists the signed-in person can change', async () => {
  const results = [
    { id: 1, owner: { username: 'alex' } },
    { id: 2, owner: { username: 'kai' }, collaborators: [{ username: 'alex' }] },
    { id: 3, owner: { username: 'kai' }, collaborators: [] },
    { id: 4, owner: { username: 'alex' }, is_smart: true },
  ];
  const actions = createRemoteLibraryActions(async () => ({ results }), () => 'alex');
  assert.deepEqual((await actions.loadLists()).results.map(list => list.id), [1, 2]);
});

test('the server answer on who can edit wins, with or without a known username', async () => {
  const results = [{ id: 1, can_edit: true }, { id: 2, can_edit: false, owner: { username: 'alex' } }];
  assert.deepEqual(addableLists(results, '').map(list => list.id), [1]);
  assert.deepEqual(addableLists(results, 'alex').map(list => list.id), [1]);
  assert.deepEqual(addableLists([{ id: 3, owner: { username: 'kai' } }], '').map(list => list.id), [3]);
});

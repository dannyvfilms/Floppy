import assert from 'node:assert/strict';
import test from 'node:test';
import { detailSecondaryModel, detailSecondaryOrder } from '../frontend/ui/detailSecondaryModel.js';

const dates = value => ({ '2020-01-01': 'Jan. 1, 2020', '2021-03-04': 'March 4, 2021' })[value] || '';

test('Details preserves structured values, air dates and the combined runtime/count row', () => {
  const model = detailSecondaryModel({ secondary: { details: {
    first_air_date: '2020-01-01', last_air_date: '2021-03-04', total_runtime: '12h 30min',
    runtime: '30 min', seasons: 2, episodes: 25, languages: ['English', 'French'], themes: ['Drama'], status: null,
  } } }, { formatDate: dates });
  assert.deepEqual(model.facts.map(row => [row.label, row.values.map(value => value.text).join()]), [
    ['Start', 'Jan. 1, 2020'], ['End', 'March 4, 2021'], ['Runtime', '12h 30min'], ['Episodes', '25'], ['Seasons', '2'],
    ['Languages', 'English,French'], ['Status', 'Unknown'],
  ]);
});

test('linked authors and book formats replace raw duplicated metadata without losing navigation', () => {
  const author = { name: 'An Author', source: 'hardcover', person_id: 7, href: '/person/hardcover/7/an-author' };
  const model = detailSecondaryModel({ book_formats: [{ label: 'Paperback', href: '/details/book/2' }], secondary: {
    details: { author: ['An Author'], format: 'Raw format', pages: 250 },
    authors_linked: [author], author_detail_keys: ['author'], book_formats_replaces: 'format',
  } });
  assert.deepEqual(model.facts.map(row => row.key), ['pages', 'book-formats', 'authors']);
  assert.deepEqual(model.facts[1].values, [{ text: 'Paperback', href: '/details/book/2' }]);
  assert.deepEqual(model.facts[2].values, [{ text: 'An Author', href: author.href, identity: author }]);
});

test('raw metadata is only suppressed when linked replacement values are present', () => {
  const model = detailSecondaryModel({ media_details: { author: 'Raw Author', studio: 'Raw Studio', format: 'Hardcover' },
    secondary: { author_detail_keys: ['author'], studio_detail_keys: ['studio'], book_formats_replaces: 'format' } });
  assert.deepEqual(model.facts.map(row => row.key), ['author', 'studio', 'format']);
});

test('partial publication dates retain their precision and promoted values remain separate', () => {
  const model = detailSecondaryModel({ identity: { media_type: 'tv' }, secondary: {
    details: { release_date: '2020', publish_date: '2020-01', total_runtime: '12h', episodes: 6 },
    promotion: { suppressed_keys: ['release_date', 'total_runtime'], fields: [
      { key: 'air_dates', label: 'Air Dates', value: ['2020-01-01', '2021-03-04'] },
      { key: 'total_runtime', label: 'Runtime', value: '12h' },
      { key: 'locale', label: 'Languages', value: { languages: ['English', 'French'], country: 'US' } },
    ] },
  } }, { formatDate: dates });
  assert.equal(model.facts[0].values[0].text, '2020');
  assert.equal(model.facts[1].values[0].text, '2020-01');
  assert.equal(model.facts[0].promoted, true);
  assert.equal(model.facts[1].promoted, false);
  assert.deepEqual(model.promoted.map(row => row.value), ['Jan. 1, 2020 – March 4, 2021', '12h · 6 episodes', 'English, French (US)']);
});

test('streaming preserves unavailable, unset and configured empty states', () => {
  assert.equal(detailSecondaryModel({}).watchProviders, null);
  assert.equal(detailSecondaryModel({}).watchProviderRegion, 'UNSET');
  const model = detailSecondaryModel({ secondary: { watch_provider_region: 'US', watch_providers: [] } });
  assert.equal(model.watchProviderRegion, 'US');
  assert.deepEqual(model.watchProviders, []);
});

test('game and YouTube data retain the existing shared MediumExtras contract', () => {
  const model = detailSecondaryModel({ game_lengths: { available: true, source_label: 'How Long to Beat',
    source_url: 'https://howlongtobeat.com/game/1', cards: [{ label: 'Main Story', value: '12h', count: 6 }] },
  youtube_watch: { seconds: 3600, hours_label: '1h', videos: 2, videos_without_time: 1,
    channels: [{ name: 'Archive', seconds: 0, percent: 0 }] } });
  assert.deepEqual(model.gameLengths, { available: true, pending: false, sourceLabel: 'How Long to Beat',
    sourceUrl: 'https://howlongtobeat.com/game/1', cards: [{ label: 'Main Story', value: '12h', count: 6, glyph: '◷' }] });
  assert.deepEqual(model.youtubeWatch, { seconds: 3600, hoursLabel: '1h', videos: 2, videosWithoutTime: 1,
    channels: [{ name: 'Archive', seconds: 0, percent: 0 }] });
  const items = [{ source: 'youtube', media_id: 'video-1', title: 'A video' }];
  assert.deepEqual(detailSecondaryModel({ youtube_watch: { items } }).youtubeWatch.items, items);
  assert.deepEqual(detailSecondaryModel({ identity: { media_type: 'game' } }).gameLengths,
    { available: false, pending: false, sourceLabel: '', sourceUrl: '', cards: [] });
  assert.equal(detailSecondaryModel({ identity: { media_type: 'movie' } }).gameLengths, null);
});

test('canonical section order preserves explicit hidden zones and ignores duplicate/unknown entries', () => {
  assert.deepEqual(detailSecondaryOrder({ zones: { sidebar: ['studios', 'details', 'studios', 'unknown'], content: [] } },
    ['details', 'studios', 'notes'], 'sidebar'), ['studios', 'details']);
  assert.deepEqual(detailSecondaryOrder({ zones: { content: [] } }, ['notes', 'related'], 'content'), []);
  assert.deepEqual(detailSecondaryOrder(undefined, ['details', 'history'], 'sidebar'), ['history', 'details']);
});

test('the unconfigured YouTube estimate retains its PWA order-zero placement', () => {
  assert.deepEqual(detailSecondaryOrder({ zones: { content: ['notes', 'game_lengths'] } },
    ['notes', 'game_lengths', 'youtube_watch'], 'content'), ['notes', 'youtube_watch', 'game_lengths']);
  assert.deepEqual(detailSecondaryOrder({ zones: { content: ['notes', 'game_lengths'] } },
    ['game_lengths', 'youtube_watch'], 'content'), ['youtube_watch', 'game_lengths']);
});

test('personal media stays in the sidebar after details on existing layouts', () => {
  const layout = { zones: { sidebar: ['details', 'genres'], content: ['personal_media', 'notes'] } };
  const available = ['details', 'genres', 'personal_media', 'notes'];
  assert.deepEqual(detailSecondaryOrder(layout, available, 'sidebar'), ['details', 'personal_media', 'genres']);
  assert.deepEqual(detailSecondaryOrder(layout, available, 'content'), ['notes']);
  assert.deepEqual(detailSecondaryOrder({ zones: { sidebar: [] } }, available, 'sidebar'), ['personal_media']);
});


test('server-formatted detail values are not formatted a second time', () => {
  const model = detailSecondaryModel({ secondary: {
    details: { release_date: '2020-01-01', languages: ['en'], first_air_date: '2020-01-01' },
    display_details: { release_date: 'Jan 01, 2020', languages: 'English', first_air_date: 'Jan 01, 2020 – Ongoing' },
  } }, { formatDate: () => { throw new Error('already formatted'); } });
  assert.deepEqual(model.facts.map(fact => fact.values[0].text), ['Jan 01, 2020', 'English', 'Jan 01, 2020', 'Ongoing']);
});

test('franchise and collection refs keep kind, id and href for the browse link', () => {
  const model = detailSecondaryModel({ secondary: {
    franchises_linked: [
      { kind: 'franchise', source: 'igdb', id: 1021, name: 'Grand Theft Auto', href: '/franchise/igdb/1021/grand-theft-auto' },
      { kind: 'franchise', source: 'igdb', id: '777', name: '', href: '/franchise/igdb/777/777' },
    ],
    collections_linked: [
      { kind: 'collection', source: 'igdb', id: '888', name: 'Grand Theft Auto Series', href: '/collection/igdb/888/grand-theft-auto-series' },
    ],
  } });
  assert.deepEqual(model.franchises, [
    { kind: 'franchise', source: 'igdb', id: '1021', name: 'Grand Theft Auto', label: 'Grand Theft Auto', href: '/franchise/igdb/1021/grand-theft-auto' },
    { kind: 'franchise', source: 'igdb', id: '777', name: '', label: 'Unknown', href: '/franchise/igdb/777/777' },
  ]);
  assert.deepEqual(model.collections, [
    { kind: 'collection', source: 'igdb', id: '888', name: 'Grand Theft Auto Series', label: 'Grand Theft Auto Series', href: '/collection/igdb/888/grand-theft-auto-series' },
  ]);
  assert.deepEqual(detailSecondaryOrder(undefined, ['game_groups', 'studios', 'collection'], 'sidebar'),
    ['studios', 'game_groups', 'collection']);
  assert.deepEqual(detailSecondaryModel({}).franchises, []);
  assert.deepEqual(detailSecondaryModel({}).collections, []);
});

test('a VNDB game has no Time to Beat row; its one estimate is a Details fact', () => {
  assert.equal(detailSecondaryModel({ identity: { media_type: 'game', source: 'vndb' } }).gameLengths, null);
  assert.ok(detailSecondaryModel({ identity: { media_type: 'game', source: 'igdb' } }).gameLengths);
});

test('related media requests name the season and episode they start from', async () => {
  const { personalMediaRequest } = await import('../frontend/ui/detailSecondaryModel.js');
  const source = { source: 'tmdb', media_id: '9', media_type: 'episode', season_number: 0, episode_number: 3 };
  const data = { id: 4, target_type: 'person', target_person: { source: 'tmdb', source_person_id: '42' } };
  const path = '/api/v1/associations/media/episode/tmdb/9/';
  const query = '?season_number=0&episode_number=3';
  assert.equal(personalMediaRequest('add', source, data).path, `${path}${query}`);
  assert.equal(personalMediaRequest('remove', source, data).path, `${path}4/${query}`);
  assert.equal(personalMediaRequest('add', { source: 'tmdb', media_id: '9', media_type: 'tv' }, data).path,
    '/api/v1/associations/media/tv/tmdb/9/');
});

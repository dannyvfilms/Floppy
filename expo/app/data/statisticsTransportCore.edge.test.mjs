import assert from 'node:assert/strict';
import test from 'node:test';
import {
  featuredFromPerson,
  highlightsFromCards,
  overviewsFromPayload,
  statisticsModelFromPayload,
  talentFromPayload,
  talentFromTopTalent,
  typeColorsFromDistribution,
} from './statisticsTransportCore.js';

test('typeColorsFromDistribution maps labeled datasets only', () => {
  assert.deepEqual(typeColorsFromDistribution(undefined), {});
  assert.deepEqual(
    typeColorsFromDistribution({
      datasets: [
        { label: 'TV Show', background_color: '#111111' },
        { label: 'Movie' },
        { background_color: '#222222' },
      ],
    }),
    { 'TV Show': '#111111' },
  );
});

test('highlightsFromCards drops empty cards and placeholder artwork', () => {
  assert.deepEqual(highlightsFromCards(undefined), []);
  assert.deepEqual(highlightsFromCards({}), []);
  const cards = highlightsFromCards({
    first_play: {
      title: 'A',
      // No timezone designator: shortDate renders local time, so a UTC-midnight
      // stamp would shift a day in timezones behind UTC.
      played_at: '2026-01-02T12:00:00',
      media_type: 'movie',
      image: 'data:image/svg+xml;base64,x',
      item: { source: 'tmdb', media_type: 'movie', media_id: '5' },
    },
    last_play: { title: '' },
    today_card: { entry: { title: 'B' }, label: 'Today', year: '2026', date_prefix: 'Played in' },
  });
  assert.equal(cards.length, 2);
  assert.deepEqual(cards[0], {
    key: 'first',
    label: 'First Play',
    title: 'A',
    meta: 'Movie',
    date: 'Played Jan 2, 2026',
    image: '',
    href: '/details/tmdb/movie/5',
  });
  assert.equal(cards[1].key, 'today');
  assert.equal(cards[1].date, 'Played in 2026');
});

test('talentFromTopTalent falls back to plays and maps role leaders', () => {
  assert.deepEqual(talentFromTopTalent(undefined).roleLeaders.columns, []);
  const model = talentFromTopTalent({
    by_sort: { titles: { top_actors: [{ name: 'A', unique_titles: 3, plays: 9 }] } },
  }, { roleSort: 'titles' });
  assert.equal(model.roleLeaders.selected, 'titles');
  assert.deepEqual(model.roleLeaders.columns, [{
    bucket: 'actors', label: 'Actors', entries: [
      { name: 'A', source: '', personId: '', rank: 1, plays: 9, titles: 3, time: '', displayMetric: '3' },
    ],
  }]);
});

test('only video games keep an activity overview', () => {
  assert.deepEqual(overviewsFromPayload({}), {});
  assert.deepEqual(overviewsFromPayload({ tv_consumption: { has_data: true } }), {});
  const chart = { labels: ['Jan'], datasets: [{ data: [2] }] };
  const payload = { game_consumption: { has_data: true, charts: { by_year: chart, by_month: chart } } };
  assert.deepEqual(overviewsFromPayload(payload).game.charts.map(row => row.key), ['game-month']);
  assert.deepEqual(overviewsFromPayload(payload, { showYearCharts: true }).game.charts.map(row => row.key),
    ['game-year', 'game-month']);
});

test('featuredFromPerson hides the none.svg placeholder', () => {
  assert.equal(featuredFromPerson(null), null);
  assert.equal(featuredFromPerson({ name: 'A', image: 'http://x/none.svg' }).image, '');
  const person = featuredFromPerson({
    name: 'A',
    image: 'http://x/p.jpg',
    unique_titles: '5',
    known_for_pills: [{ label: 'L' }],
  });
  assert.equal(person.image, 'http://x/p.jpg');
  assert.equal(person.uniqueTitles, 5);
  assert.deepEqual(person.knownFor, [{ label: 'L' }]);
  assert.deepEqual(featuredFromPerson({}).knownFor, []);
});

test('statisticsModelFromPayload answers with the empty model', () => {
  const model = statisticsModelFromPayload(undefined);
  assert.equal(model.summary.total, 0);
  assert.equal(model.summary.typeLabel, 'titles');
  assert.deepEqual(model.highlights, []);
  assert.deepEqual(model.highlightGoals, {});
  assert.equal(model.scaleMax, 10);
  assert.equal(model.rangeName, '');
  assert.deepEqual(model.mediaTypeOptions, []);
  assert.equal(model.selectedMediaTypes, null);
  assert.equal(model.building, false);
  assert.deepEqual(model.overviews, []);
  assert.deepEqual(model.comparison, {});
  assert.deepEqual(model.talent.roleLeaders.columns, []);
});

test('statisticsModelFromPayload selects the single type and its colors', () => {
  const model = statisticsModelFromPayload({
    statistics: {
      summary_stats_by_type: { movie: { total: '4' } },
      media_type_distribution: { labels: ['Movie'] },
      score_distribution: { datasets: [{ label: 'Movie', background_color: '#123456' }] },
      history_highlights: { first_play: { title: 'A', media_type: 'movie' } },
    },
    highlightGoals: { all: [], byType: { movie: [{ key: 'rated', title: 'A' }] } },
  }, ['movie']);
  assert.equal(model.summary.total, 4);
  assert.equal(model.summary.typeLabel, 'films');
  assert.equal(model.highlights[0].key, 'first');
  assert.deepEqual(model.highlightGoals.byType.movie, [{ key: 'rated', title: 'A' }]);
  assert.deepEqual(model.mediaTypeOptions, [{ value: 'movie', label: 'Movie' }]);
  assert.deepEqual(model.overviews, []);
});

test('talentFromPayload passes sections through', () => {
  assert.equal(talentFromPayload(undefined), null);
  assert.equal(talentFromPayload({ talent: { extra: 1 } }).extra, 1);
});

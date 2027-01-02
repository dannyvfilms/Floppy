import assert from 'node:assert/strict';
import test from 'node:test';
import {
  bucketDailyHours, expandHeatmap, heatmapColumns, heatmapModel, heatmapMonths, heatmapUnit, selectActivityCharts, spacedCaptions, trendModel, readingCharts,
} from '../frontend/ui/statisticsActivityData.js';

test('each trend names its leading bar and its hours', () => {
  const month = trendModel('month', { labels: ['Jan', 'Feb'], data: [248, 3] });
  assert.equal(month.headline, 'January');
  assert.equal(month.sentence, 'Your most active month with 248 hours.');
  const day = trendModel('weekday', { labels: ['Sun', 'Mon'], data: [1, 395] });
  assert.equal(day.headline, 'Monday');
  const hours = Array.from({ length: 24 }, (_, hour) => (hour === 21 ? 0.5 : 0));
  const time = trendModel('time', { labels: hours.map(String), data: hours });
  assert.equal(time.headline, '9 PM');
  assert.equal(time.sentence, 'Your most active hour of the day with 30 minutes.');
});

test('a period with nothing logged has no headline', () => {
  assert.equal(trendModel('month', { labels: ['Jan'], data: [0] }).leader, -1);
  assert.equal(trendModel('time', undefined).leader, -1);
});

test('the media-type filter picks or adds the types own charts', () => {
  const family = (hours, count) => ({
    rhythm: { matrix: [[count]] },
    hoursByMonth: { labels: ['Jan'], data: [hours] },
    heatmap: { weeks: [{ days: [{ key: '2026-01-01', count, level: 1 }] }] },
  });
  const activity = { all: family(9, 9), types: { tv: family(2, 2), game: family(3, 5) } };
  assert.equal(selectActivityCharts(activity, []), activity.all);
  assert.equal(selectActivityCharts(activity, ['tv']), activity.types.tv);
  const both = selectActivityCharts(activity, ['tv', 'game']);
  assert.deepEqual(both.hoursByMonth.data, [5]);
  assert.equal(both.rhythm.matrix[0][0], 7);
  assert.equal(both.heatmap.weeks[0].days[0].level, 3);
});

test('long ranges group into weeks, months or years', () => {
  const daily = days => {
    const labels = Array.from({ length: days }, (_, index) =>
      new Date(Date.UTC(2020, 0, 1 + index)).toISOString().slice(0, 10));
    return { labels, datasets: [
      { media_type: 'tv', label: 'TV Show', background_color: '#111111', data: labels.map(() => 1) },
      { media_type: 'game', label: 'Game', background_color: '#222222', data: labels.map(() => 2) },
    ] };
  };
  assert.equal(bucketDailyHours(daily(30)).unit, 'day');
  assert.equal(bucketDailyHours(daily(200)).unit, 'week');
  assert.equal(bucketDailyHours(daily(700)).unit, 'month');
  const years = bucketDailyHours(daily(1500), ['game']);
  assert.equal(years.unit, 'year');
  assert.equal(years.total, 3000);
  assert.deepEqual(years.series.map(item => item.key), ['game']);
  assert.equal(bucketDailyHours({ labels: [], datasets: [] }).total, 0);
});

test('the calendar counts past days only', () => {
  const model = heatmapModel({ weeks: [
    { days: [{ key: '2026-01-05', count: 2 }, { key: '2026-01-06', count: 0 }] },
    { days: [{ key: '2026-01-12', count: 9, future: true }] },
  ] });
  assert.equal(model.activeDays, 1);
  assert.equal(model.activities, 2);
  assert.equal(model.lastWeek, 0);
});

test('a square is a day, then a week, then a month as the card narrows', () => {
  assert.equal(heatmapUnit(510, 53, 12), 'day');
  assert.equal(heatmapUnit(320, 53, 12), 'week');
  assert.equal(heatmapUnit(320, 260, 60), 'month');
});

test('weekly squares sit in a column per month', () => {
  const week = (start, counts) => ({ days: counts.map((count, index) => (
    { key: new Date(Date.UTC(2025, 11, start + index)).toISOString().slice(0, 10), count })) });
  const heatmap = { weeks: [week(29, [1, 2, 0, 0, 0, 0, 0]), week(36, [4, 0, 0, 0, 0, 0, 0])] };
  const { columns, captions } = heatmapColumns(heatmap, 'week');
  assert.deepEqual(columns.map(column => column.map(cell => cell.count)), [[3, 4]]);
  assert.equal(columns[0][1].level, 4);
  assert.equal(captions[0].label, 'Jan');
});

test('axis captions never run into each other', () => {
  const captions = [{ index: 0 }, { index: 1 }, { index: 5 }];
  assert.deepEqual(spacedCaptions(captions, 10, 36).map(caption => caption.index), [0, 5]);
});

test('a long history becomes one row per year, starting at the first activity', () => {
  const model = heatmapMonths({ weeks: [
    { days: [{ key: '2023-12-31', count: 0 }] },
    { days: [{ key: '2024-03-02', count: 2 }, { key: '2024-03-03', count: 3 }] },
    { days: [{ key: '2026-05-01', count: 1 }, { key: '2026-12-31', count: 0, future: true }] },
  ] });
  assert.deepEqual(model.years.map(row => row.year), [2024, 2025, 2026]);
  assert.equal(model.years[0].months[2].count, 5);
  assert.equal(model.years[2].months[11].future, true);
  assert.equal(model.peak, 5);
});

test('a compact heat map expands into the weeks the charts draw', () => {
  const compact = {
    firstDay: '2026-02-23', weekCount: 2, lastDay: '2026-03-04',
    counts: [1, 2, 6, 10], monthLabels: [{ label: 'Feb', span: 1 }],
  };
  const expanded = expandHeatmap(compact);
  assert.equal(expanded.weeks.length, 2);
  const days = expanded.weeks.flatMap(week => week.days);
  assert.equal(days.length, 14);
  assert.deepEqual(days[1], { key: '2026-02-24', count: 2, level: 1, future: false });
  assert.equal(days[6].level, 4);
  assert.equal(days[6].key, '2026-03-01');
  assert.equal(days[12].future, true);
  assert.equal(days[9].future, false);
  assert.deepEqual(expanded.monthLabels, [{ label: 'Feb', span: 1 }]);
  assert.equal(expandHeatmap(compact), expanded);
  const dense = { weeks: [] };
  assert.equal(expandHeatmap(dense), dense);
});

test('chart selection expands a compact heat map for one type and for several', () => {
  const heat = { firstDay: '2026-03-02', weekCount: 1, lastDay: '2026-03-08', counts: [1, 2] };
  const other = { ...heat, counts: [1, 5] };
  const activity = { all: { heatmap: heat }, types: { tv: { heatmap: heat }, movie: { heatmap: other } } };
  assert.equal(selectActivityCharts(activity, ['tv']).heatmap.weeks[0].days[1].count, 2);
  assert.equal(selectActivityCharts(activity, ['tv', 'movie']).heatmap.weeks[0].days[1].count, 7);
  assert.equal(selectActivityCharts(activity, []).heatmap.weeks.length, 1);
});

test('reading charts keep pages and issues apart and follow the type filter', () => {
  const daily = { labels: ['2026-01-01', '2026-01-02'], reading: [
    { media_type: 'book', unit: 'page', data: [10, 0] },
    { media_type: 'comic', unit: 'issue', data: [0, 2] },
  ] };
  assert.deepEqual(readingCharts(daily).map(chart => chart.unit), ['page', 'issue']);
  const books = readingCharts(daily, ['book']);
  assert.equal(books.length, 1);
  assert.equal(bucketDailyHours(books[0].daily, ['book']).total, 10);
  assert.deepEqual(readingCharts({ labels: [] }), []);
});

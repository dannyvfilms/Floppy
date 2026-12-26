import test from 'node:test';
import assert from 'node:assert/strict';
import { activeDays, activityInsight, dailyActivityMetric, formatDailyMinutes, formatMinutes, ratingInsight, statusInsight, streakInsight, initialStreakKind, streakDrilldown, timeShare } from '../frontend/ui/statisticsInsights.mjs';
import { mergeSummary, streaksFromRuns } from '../frontend/ui/statisticsSummaryMerge.mjs';

const rate = (unit, total) => ({ unit, total, per_year: total, per_month: total / 12, per_day: total / 365 });
const insights = {
  durationFormat: 'hours_minutes',
  scaleMax: 5,
  ratingLabels: [1, 2, 3, 4, 5],
  statuses: [{ label: 'Completed', color: '#0f0' }, { label: 'Dropped', color: '#f00' }],
  rates: { primary: rate('Hours', 30), secondary: rate('Plays', 12) },
  types: {
    tv: { label: 'TV', color: '#111', minutes: 1200, activeRuns: [[10, 3]], total: 4, completed: 3,
      statuses: { Completed: 3, Dropped: 1 }, distribution: [0, 0, 0, 0, 3], scoreSum: 15, scoreCount: 3,
      rates: { primary: rate('Hours', 20), secondary: rate('Plays', 10) } },
    book: { label: 'Books', color: '#222', minutes: 600, activeRuns: [[12, 3]], total: 2, completed: 0,
      statuses: { Dropped: 2 }, distribution: [1, 0, 0, 0, 0], scoreSum: 1, scoreCount: 1,
      rates: { primary: rate('Pages', 300), secondary: rate('Books', 1) } },
  },
};

test('durations follow the saved format', () => {
  assert.equal(formatMinutes(30030), '500h 30min');
  assert.equal(formatMinutes(30030, 'long_units'), '20d 20h 30min');
  assert.equal(formatMinutes(45), '45min');
});

test('overlapping activity runs count each day once', () => {
  assert.equal(activeDays(['tv', 'book'], insights.types), 5);
});

test('daily composition uses the full calendar range for all and selected types', () => {
  const all = activityInsight(insights, [], { totalMinutes: 1800, rangeDays: 30 });
  assert.equal(all.daily, '1h');
  assert.deepEqual(all.mix.map(row => [row.kind, row.daily, row.share]), [
    ['tv', '40m', '66.7%'], ['book', '20m', '33.3%'],
  ]);
  const selected = activityInsight(insights, ['book'], { totalMinutes: 600, rangeDays: 30 });
  assert.equal(selected.daily, '20m');
  assert.equal(selected.mix[0].share, '100%');
  assert.equal(activityInsight(insights, [], { totalMinutes: 0, rangeDays: 0 }).mix.length, 0);
});

test('fractional daily contributions and small shares remain visible', () => {
  assert.equal(formatDailyMinutes(0.5), '30s');
  assert.equal(formatDailyMinutes(59.999), '1h');
  assert.equal(formatDailyMinutes(0.001), '<1s');
  assert.equal(timeShare(1, 2000), '<0.1%');
  const metric = dailyActivityMetric({ minutes: 15 }, 30, 1800);
  assert.equal(metric.metricLabel, '30s');
  assert.equal(metric.dailyShare, '0.8%');
  assert.equal(metric.barValue, 15 / 1800);
  assert.equal(dailyActivityMetric({ minutes: 15 }, 0, 0).metricLabel, '0m');
});

test('mixed units fall back to hours, and short ranges drop long periods', () => {
  const mixed = activityInsight(insights, ['tv', 'book'], { totalMinutes: 1800, rangeDays: 30 });
  assert.equal(mixed.activeDays, 5);
  assert.deepEqual(mixed.figures.slice(0, 2).map(figure => figure.key), ['active-days', 'active-day']);
  assert.equal(mixed.figures[0].value, '5 of 30');
  // Figures never restate the daily average in hours.
  assert.deepEqual(mixed.figures.filter(figure => figure.key.startsWith('Hours')), []);
  const tv = activityInsight(insights, ['tv'], { totalMinutes: 1200, rangeDays: 30 });
  assert.ok(tv.figures.length > 0);
  assert.deepEqual(tv.figures.filter(figure => figure.key.startsWith('Hours')), []);
});

test('the overall rating counts add up by title, not by type average', () => {
  const model = ratingInsight(insights, []);
  assert.deepEqual(model.distribution, [1, 0, 0, 0, 3]);
  assert.equal(model.scored, 4);
  assert.equal(model.unrated, 2);
  assert.deepEqual(model.types.map(type => [type.kind, type.average]), [['tv', '5.0'], ['book', '1.0']]);
  assert.deepEqual(ratingInsight(insights, ['tv']).types, []);
});

test('rating bars retain exact fractions and distinguish zero from unrated', () => {
  const data = { scaleMax: 5, types: {
    game: { total: 5, scoreCount: 4, exactScores: [[0, 1], [2.5, 2], [4.25, 1]] },
    movie: { total: 1, scoreCount: 1, exactScores: [[2.5, 1]] },
  } };
  const model = ratingInsight(data, []);
  assert.equal(model.scored, 5);
  assert.equal(model.unrated, 1);
  assert.deepEqual(model.bars.filter(bar => bar.count), [
    { value: 0, count: 1 }, { value: 2.5, count: 3 }, { value: 4.25, count: 1 },
  ]);
  assert.deepEqual(ratingInsight(data, ['movie']).bars.filter(bar => bar.count), [{ value: 2.5, count: 1 }]);
  assert.deepEqual(ratingInsight({ scaleMax: 10, types: {} }, []).bars, []);
});

test('status totals add the selected types', () => {
  const model = statusInsight(insights, []);
  assert.deepEqual(model.statuses.map(row => row.count), [3, 3]);
  assert.equal(model.types[0].percent, 75);
});

test('streak insight leads with the summary streak and keeps both metrics', () => {
  const streakPayload = {
    range: { live: true, start: '2026-06-01', end: '2026-06-10' },
    overall: { current_streak: 4, longest_streak: 6 },
    by_type: {
      tv: {
        label: 'TV Shows', singular_label: 'TV Show', color: '#111', grouping: 'show',
        groupings: [{ id: 'show', label: 'TV Show', default: true, count: 1 }],
        streak: { current_streak: 2, current_streak_start: '2026-06-09', current_streak_end: '2026-06-10',
          longest_streak: 3, longest_streak_start: '2026-06-01', longest_streak_end: '2026-06-03',
          latest_activity: '2026-06-10', active_days: 4, live: true },
        rankings: { show: [{ key: 'item:1', kind: 'tv', grouping: 'show', title: 'Show',
          href: '/details/x', current_streak: 2, current_streak_start: '2026-06-09',
          current_streak_end: '2026-06-10', longest_streak: 3, longest_streak_start: '2026-06-01',
          longest_streak_end: '2026-06-03', latest_activity: '2026-06-10', active_days: 4, live: true }] },
        content_count: 1,
      },
      book: {
        label: 'Books', singular_label: 'Book', color: '#222', grouping: 'title',
        groupings: [{ id: 'title', label: 'Book', default: true, count: 2 }],
        streak: { current_streak: 0, current_streak_start: null, current_streak_end: null,
          longest_streak: 4, longest_streak_start: '2026-06-04', longest_streak_end: '2026-06-07',
          latest_activity: '2026-06-07', active_days: 4, live: true },
        rankings: { title: [] }, content_count: 2,
      },
    },
    top_content: [
      { key: 'item:1', kind: 'tv', grouping: 'show', title: 'Show', href: '/details/x',
        current_streak: 2, current_streak_start: '2026-06-09', current_streak_end: '2026-06-10',
        longest_streak: 3, longest_streak_start: '2026-06-01', longest_streak_end: '2026-06-03',
        latest_activity: '2026-06-10', active_days: 4, live: true },
      { key: 'item:2', kind: 'book', grouping: 'title', title: 'Book', href: '/details/y',
        current_streak: 0, current_streak_start: null, current_streak_end: null,
        longest_streak: 4, longest_streak_start: '2026-06-04', longest_streak_end: '2026-06-07',
        latest_activity: '2026-06-07', active_days: 4, live: true },
    ],
  };
  const model = streakInsight({ streaks: streakPayload }, [], {
    currentStreak: 4, currentStreakStart: '2026-06-09', currentStreakEnd: '2026-06-10',
    longestStreak: 6, longestStreakStart: '2026-06-01', longestStreakEnd: '2026-06-06',
    latestActivity: '2026-06-10', activeDayCount: 6, streakLive: true,
  });
  assert.equal(model.available, true);
  assert.equal(model.overall.current, 4);
  assert.equal(model.overall.longest, 6);
  assert.deepEqual(model.types.map(type => type.kind), ['tv', 'book']);
  assert.deepEqual(model.topContent.map(row => row.kind), ['book', 'tv']);
  assert.equal(model.types[0].rankings.show[0].longest, 3);
  assert.equal(streakInsight({ streaks: streakPayload }, ['tv'], { currentStreak: 2 }).types.length, 1);

  // C-SHEET-NAV: the presenter's title and Back come from this state, not from the body.
  const open = selected => ({ insights: { streaks: streakPayload }, mediaTypes: { selected }, summary: {} });
  assert.equal(initialStreakKind(open([])), null, 'all media opens at the root');
  assert.equal(initialStreakKind(open(['tv', 'book'])), null, 'two types open at the root');
  assert.equal(initialStreakKind(open(['tv'])), 'tv', 'one selected type opens drilled in');
  assert.equal(initialStreakKind(open(['movie'])), null, 'a type with no streak data stays at the root');
  assert.equal(streakDrilldown(open([]), null), null);
  assert.equal(streakDrilldown(open([]), 'tv').title, 'TV Show Streaks');
  assert.equal(streakDrilldown(open([]), 'nope'), null);
});

test('merged summary keeps a live streak through yesterday but historical needs its end day', () => {
  const base = 20000;
  const row = (extra = {}) => ({
    completed: 1, total: 2, totalMinutes: 60, scoreSum: 0, scoreCount: 0,
    weekdayMinutes: [], activeRuns: [[base, 2]], streakEndDay: base + 2,
    streakRangeEndDay: base + 2, streakLive: true, ...extra,
  });
  const live = mergeSummary([row()]);
  assert.equal(live.currentStreak, 2);
  assert.equal(live.longestStreak, 2);
  const todayActive = mergeSummary([row({ activeRuns: [[base, 3]] })]);
  assert.equal(todayActive.currentStreak, 3);
  const broken = mergeSummary([row({ activeRuns: [[base, 1]] })]);
  assert.equal(broken.currentStreak, 0);
  const historical = mergeSummary([row({ streakLive: false, activeRuns: [[base, 2]] })]);
  assert.equal(historical.currentStreak, 0);
  const historicalEnd = mergeSummary([row({ streakLive: false, activeRuns: [[base, 2]] })]);
  assert.equal(historicalEnd.longestStreak, 2);
  assert.equal(streaksFromRuns([[base, 2]], base + 2, true).current, 2);
});

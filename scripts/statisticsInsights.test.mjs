import test from 'node:test';
import assert from 'node:assert/strict';
import { activeDays, activityInsight, formatMinutes, ratingInsight, statusInsight } from '../frontend/ui/statisticsInsights.mjs';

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

test('mixed units fall back to hours, and short ranges drop long periods', () => {
  const mixed = activityInsight(insights, ['tv', 'book'], { totalMinutes: 1800, rangeDays: 30 });
  assert.deepEqual(mixed.columns, ['Hours']);
  assert.deepEqual(mixed.rows.map(row => row.key), ['per_day']);
  assert.equal(mixed.habits.find(row => row.key === 'active-share').value, '5 of 30 (17%)');
});

test('the overall rating counts add up by title, not by type average', () => {
  const model = ratingInsight(insights, []);
  assert.deepEqual(model.distribution, [1, 0, 0, 0, 3]);
  assert.equal(model.scored, 4);
  assert.equal(model.unrated, 2);
  assert.deepEqual(model.types.map(type => [type.kind, type.average]), [['tv', '5.0'], ['book', '1.0']]);
  assert.deepEqual(ratingInsight(insights, ['tv']).types, []);
});

test('status totals add the selected types', () => {
  const model = statusInsight(insights, []);
  assert.deepEqual(model.statuses.map(row => row.count), [3, 3]);
  assert.equal(model.types[0].percent, 75);
});

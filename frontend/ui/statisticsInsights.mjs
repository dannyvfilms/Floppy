import { uiMessage, uiText } from './uiText.js';

// What the Statistics insight sheets show, for whichever media types are
// selected. `insights` is app/statistics_insights.py; nothing here recalculates
// history, it only adds up the per-type figures the server already cached.

const READING = ['book', 'comic', 'manga'];
const GAMES = ['game', 'boardgame'];

const number = value => Number(value) || 0;
const sum = values => values.reduce((total, value) => total + number(value), 0);

function selectedKinds(insights, selected = []) {
  const all = Object.keys(insights?.types || {});
  return selected.length ? all.filter(kind => selected.includes(kind)) : all;
}

export function formatMinutes(minutes, format = 'hours_minutes') {
  const total = Math.round(number(minutes));
  const rest = total % 60;
  let hours = Math.floor(total / 60);
  if (!hours) return uiMessage('%(value_1)smin', rest);
  const days = format === 'long_units' ? Math.floor(hours / 24) : 0;
  hours -= days * 24;
  return [days ? uiMessage('%(value_1)sd', days.toLocaleString()) : '',
    uiMessage('%(value_1)sh', hours.toLocaleString()), uiMessage('%(value_1)smin', rest)]
    .filter(Boolean).join(' ');
}

// Daily contributions can be shorter than a minute. Round once, at the
// second, so small shares remain visible and carries are correct.
export function formatDailyMinutes(minutes, format = 'hours_minutes') {
  const seconds = Math.round(Math.max(0, number(minutes)) * 60);
  if (!seconds) return number(minutes) > 0 ? uiText('<1s') : uiText('0m');
  // Seconds only say something when there is less than a minute to show.
  const shown = seconds < 60 ? seconds : Math.round(seconds / 60) * 60;
  const days = format === 'long_units' ? Math.floor(shown / 86400) : 0;
  const hours = Math.floor((shown - days * 86400) / 3600);
  const mins = Math.floor(shown % 3600 / 60);
  const secs = shown % 60;
  return [days && uiMessage('%(value_1)sd', days), hours && uiMessage('%(value_1)sh', hours), mins && uiMessage('%(value_1)sm', mins), secs && uiMessage('%(value_1)ss', secs)]
    .filter(Boolean).join(' ');
}

export function timeShare(minutes, total) {
  if (!(total > 0) || !(minutes > 0)) return '0%';
  const percent = minutes / total * 100;
  return percent < 0.1 ? '<0.1%' : `${Number(percent.toFixed(1))}%`;
}

export function dailyActivityMetric(row, days, total, format) {
  const daily = days > 0 ? row.minutes / days : 0;
  const share = timeShare(row.minutes, total);
  return { ...row, metricLabel: formatDailyMinutes(daily, format), metricWide: true,
    metricAccessibilityLabel: uiMessage('%(value_1)s per day, %(value_2)s of tracked time', formatDailyMinutes(daily, format), share),
    barValue: total > 0 ? row.minutes / total : 0, dailyShare: share };
}

const amount = value => number(value).toLocaleString(undefined, {
  maximumFractionDigits: number(value) < 10 ? 1 : 0,
});

// Distinct days with activity: the union of each type's [firstDay, length] runs.
export function activeDays(kinds, types) {
  const runs = kinds.flatMap(kind => types[kind]?.activeRuns || []).sort((a, b) => a[0] - b[0]);
  let count = 0;
  let end = -Infinity;
  for (const [start, length] of runs) {
    const stop = start + length;
    if (stop > end) count += stop - Math.max(start, end);
    end = Math.max(end, stop);
  }
  return count;
}

function mergedRate(rows) {
  if (rows.some(row => !row) || new Set(rows.map(row => row.unit)).size !== 1) return null;
  const merged = { unit: rows[0].unit };
  for (const key of ['total', 'per_year', 'per_month', 'per_day']) merged[key] = sum(rows.map(row => row[key]));
  return merged;
}

// The same selection rules as the old consumption tiles: one type reads its own
// figures, several add up only when they count the same thing.
function rates(insights, selected, kinds, minutes, rangeDays) {
  const parts = selected.length ? kinds.map(kind => insights.types[kind].rates).filter(Boolean) : [];
  const source = !selected.length ? insights.rates : parts.length === 1 ? parts[0] : parts.length ? {
    primary: mergedRate(parts.map(part => part.primary)),
    secondary: mergedRate(parts.map(part => part.secondary)),
  } : null;
  if (source?.primary) return source;
  // Mixed units (hours with pages) only share time.
  const hours = number(minutes) / 60;
  const days = Math.max(1, number(rangeDays));
  return { primary: {
    unit: 'Hours', total: hours, per_year: hours / Math.max(days / 365.25, 1),
    per_month: hours / Math.max(days / 30.4375, 1), per_day: hours / days,
  }, secondary: null };
}

// Actual totals by calendar year and the reading and podcast figures that have
// no ranking of their own.
function history(kinds, types) {
  const yearly = key => kinds.reduce((years, kind) => {
    for (const [year, count] of Object.entries(types[kind]?.[key] || {})) years[year] = (years[year] || 0) + number(count);
    return years;
  }, {});
  const plays = yearly('playsByYear');
  const finished = yearly('finishedByYear');
  const series = [[uiText('Plays'), plays], [uiText('Finished reads'), finished]].filter(([, years]) => Object.keys(years).length);
  const years = [...new Set(series.flatMap(([, values]) => Object.keys(values)))].sort((a, b) => b - a);
  const reading = [];
  const add = (key, icon, label, figure) => reading.push({ key, icon, label, value: figure });
  for (const kind of kinds.filter(value => READING.includes(value))) {
    const type = types[kind];
    const unit = uiText(type.rates?.primary?.unit || 'Pages').toLowerCase();
    if (number(type.rates?.primary?.total)) add(`${kind}-units`, 'book', uiMessage('%(value_1)s read', uiText(type.rates.primary.unit)), amount(type.rates.primary.total));
    if (number(type.rates?.secondary?.total)) add(`${kind}-finished`, 'circleCheck', uiText('Finished reads'), amount(type.rates.secondary.total));
    if (type.listening) add(`${kind}-listening`, 'audioLines', uiText('Audiobook time'), type.listening);
    for (const [bucket, count] of Object.entries(type.finishedByLength || {})) {
      add(`${kind}-length-${bucket}`, 'book', uiMessage('Reads, %(value_1)s %(value_2)s', bucket, unit), amount(count));
    }
  }
  return {
    years: years.length > 1 ? {
      columns: series.map(([label]) => label),
      rows: years.map(year => ({ key: year, label: year, counts: series.map(([, values]) => number(values[year])),
        values: series.map(([, values]) => amount(values[year] || 0)) })),
    } : null,
    reading,
    longest: kinds.includes('podcast') ? types.podcast?.longest || [] : [],
  };
}

export function activityInsight(insights, selected, { totalMinutes, rangeDays }) {
  const types = insights?.types || {};
  const kinds = selectedKinds(insights, selected);
  const format = insights?.durationFormat;
  const duration = minutes => formatMinutes(minutes, format);
  const source = rates(insights, selected || [], kinds, totalMinutes, rangeDays);
  const columns = [source.primary, source.secondary].filter(Boolean);
  // A range shorter than a period has no honest average for it.
  const periods = [['per_year', uiText('Per year'), 365], ['per_month', uiText('Per month'), 31], ['per_day', uiText('Per day'), 1]]
    .filter(([, , minimum]) => number(rangeDays) >= minimum);
  const days = activeDays(kinds, types);
  const short = minutes => formatDailyMinutes(minutes, format);
  const figures = [];
  const add = (key, icon, label, figure) => figures.push({ key, icon, label, value: figure });
  // Tiles, not lines under the headline, which carries one sentence only.
  if (days && number(rangeDays)) {
    add('active-days', 'calendar', uiText('Active days'), uiMessage('%(value_1)s of %(value_2)s', amount(days), amount(rangeDays)));
    add('active-day', 'clock', uiText('Per active day'), short(number(totalMinutes) / days));
  }
  const playKinds = kinds.filter(kind => !READING.includes(kind));
  const plays = sum(playKinds.map(kind => types[kind].rates?.secondary?.total));
  if (plays) add('plays', 'play', uiText('Total plays'), amount(plays));
  const playedMinutes = sum(playKinds.map(kind => types[kind].minutes));
  if (plays && playedMinutes) add('per-play', 'clock', uiText('Average play'), short(playedMinutes / plays));
  const gameKinds = kinds.filter(kind => GAMES.includes(kind));
  const gameDays = activeDays(gameKinds, types);
  // With only games selected this is the per active day figure.
  if (gameDays && gameKinds.length < kinds.length) {
    add('gaming-day', 'gamepad', uiText('Per gaming day'), short(sum(gameKinds.map(kind => types[kind].minutes)) / gameDays));
  }
  if (insights?.readingLength && kinds.some(kind => READING.includes(kind))) {
    add('reading-length', 'book', uiText('Pages per read'), amount(insights.readingLength));
  }
  const past = history(kinds, types);
  // A single type also gets its pace. Hours are left out: they are the daily average again.
  if (selected?.length === 1) {
    for (const column of columns.filter(item => item.unit !== 'Hours')) {
      for (const [key, label] of periods) {
        if (amount(column[key]) === '0') continue;
        add(`${column.unit}-${key}`, 'calendar', `${uiText(column.unit)} ${label.toLowerCase()}`, amount(column[key]));
      }
    }
    figures.push(...past.reading);
  }
  const mix = (number(totalMinutes) > 0 && number(rangeDays) > 0 ? kinds : []).map(kind => ({
    kind, label: types[kind].label, color: types[kind].color, minutes: number(types[kind].minutes),
  })).filter(type => type.minutes > 0).sort((a, b) => b.minutes - a.minutes)
    .map(type => ({ ...type, time: duration(type.minutes), tracked: formatDailyMinutes(type.minutes, format),
      daily: formatDailyMinutes(number(rangeDays) > 0 ? type.minutes / rangeDays : 0, format),
      share: timeShare(type.minutes, number(totalMinutes)) }));
  return {
    years: past.years,
    longest: past.longest,
    figures,
    mix,
    total: duration(totalMinutes),
    daily: formatDailyMinutes(number(rangeDays) > 0 ? number(totalMinutes) / rangeDays : 0, format),
    rangeDays: number(rangeDays),
    activeDays: days,
  };
}

export function formatRating(value, digits = 1) {
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: digits, useGrouping: false });
}

export function ratingInsight(insights, selected) {
  const types = insights?.types || {};
  const kinds = selectedKinds(insights, selected);
  const labels = insights?.ratingLabels || [];
  const distribution = rows => labels.map((_, index) => sum(rows.map(kind => types[kind].distribution?.[index])));
  const rated = kinds.filter(kind => number(types[kind].scoreCount) > 0);
  const scored = sum(rated.map(kind => types[kind].scoreCount));
  const exact = new Map();
  for (const kind of kinds) {
    for (const [value, count] of types[kind].exactScores || []) exact.set(value, (exact.get(value) || 0) + count);
  }
  const scaleMax = insights?.scaleMax || 10;
  // Old snapshots only have integer buckets; the cache version prevents their
  // use for new distributions. Never label truncated buckets as exact scores.
  const values = new Set([...Array.from({ length: scaleMax + 1 }, (_, index) => index), ...exact.keys()]);
  const bars = exact.size ? [...values].sort((a, b) => a - b).map(value => ({ value, count: exact.get(value) || 0 })) : [];
  return {
    labels,
    scaleMax, bars,
    scored,
    unrated: Math.max(0, sum(kinds.map(kind => types[kind].total)) - scored),
    distribution: distribution(kinds),
    types: kinds.length > 1 ? rated.map(kind => ({
      kind,
      label: types[kind].label,
      color: types[kind].color,
      count: types[kind].scoreCount,
      average: (types[kind].scoreSum / types[kind].scoreCount).toFixed(1),
      distribution: distribution([kind]),
    })).sort((a, b) => b.average - a.average || b.count - a.count) : [],
  };
}

function normalizeStreak(streak = {}, liveFallback = false) {
  const latest = streak.latest_activity || '';
  return {
    current: number(streak.current_streak),
    currentStart: streak.current_streak_start || '',
    currentEnd: streak.current_streak_end || '',
    longest: number(streak.longest_streak),
    longestStart: streak.longest_streak_start || '',
    longestEnd: streak.longest_streak_end || '',
    latest,
    activeDays: number(streak.active_days),
    live: streak.live === undefined ? liveFallback : Boolean(streak.live),
    rangeStart: streak.range_start || '',
    rangeEnd: streak.range_end || '',
  };
}

function normalizeStreakRow(row, live, typeLabel) {
  return {
    key: row.key,
    kind: row.kind,
    grouping: row.grouping || '',
    title: row.title || '',
    image: row.image || '',
    landscape: row.landscape || '',
    href: row.href || '',
    detail: row.detail || '',
    typeLabel: typeLabel || row.type_label || '',
    ...normalizeStreak(row, live),
  };
}

export function streakInsight(insights, selected = [], summary = {}) {
  const streaks = insights?.streaks || {};
  const byType = streaks.by_type || {};
  const kinds = (selected.length ? selected : Object.keys(byType)).filter(kind => byType[kind]);
  const live = Boolean(streaks.range?.live ?? summary?.streakLive);
  const types = kinds.map(kind => {
    const item = byType[kind] || {};
    const streak = normalizeStreak(item.streak, live);
    const rankings = {};
    for (const [grouping, rows] of Object.entries(item.rankings || {})) {
      rankings[grouping] = (rows || []).map(row => normalizeStreakRow(row, live, item.singular_label));
    }
    return {
      kind,
      label: item.label || kind,
      singularLabel: item.singular_label || item.label || kind,
      color: item.color || '',
      grouping: item.grouping || '',
      groupings: (item.groupings || []).map(group => ({ ...group })),
      rankings,
      // The rows are read when the drill-down opens (statistics_deferred.py).
      rankingsDeferred: Boolean(item.rankings_deferred),
      contentCount: number(item.content_count),
      ...streak,
    };
  }).filter(type => type.longest > 0 || type.current > 0 || type.activeDays > 0)
    .sort((a, b) => b.current - a.current || b.longest - a.longest
      || b.longestEnd.localeCompare(a.longestEnd) || a.label.localeCompare(b.label));
  const topContent = (streaks.top_content || [])
    .filter(row => kinds.includes(row.kind))
    .map(row => normalizeStreakRow(row, live, byType[row.kind]?.singular_label))
    .sort((a, b) => b.longest - a.longest
      || b.longestEnd.localeCompare(a.longestEnd) || a.kind.localeCompare(b.kind)
      || a.key.localeCompare(b.key));
  return {
    available: Object.keys(byType).length > 0 || Boolean(streaks.overall),
    live,
    rangeStart: streaks.range?.start || '',
    rangeEnd: streaks.range?.end || '',
    overall: {
      current: number(summary?.currentStreak),
      currentStart: summary?.currentStreakStart || '',
      currentEnd: summary?.currentStreakEnd || '',
      longest: number(summary?.longestStreak),
      longestStart: summary?.longestStreakStart || '',
      longestEnd: summary?.longestStreakEnd || '',
      latest: summary?.latestActivity || '',
      activeDays: number(summary?.activeDayCount),
      live,
      rangeStart: streaks.range?.start || '',
      rangeEnd: streaks.range?.end || '',
    },
    types,
    topContent,
  };
}

export function statusInsight(insights, selected) {
  const types = insights?.types || {};
  const kinds = selectedKinds(insights, selected);
  const statuses = insights?.statuses || [];
  const breakdown = rows => statuses.map(status => ({
    ...status, count: sum(rows.map(kind => types[kind].statuses?.[status.label])),
  })).filter(status => status.count > 0);
  const share = (count, total) => total ? Math.round(count / total * 100) : 0;
  return {
    statuses: breakdown(kinds),
    types: kinds.filter(kind => number(types[kind].total) > 0).map(kind => {
      const rows = breakdown([kind]);
      const counted = sum(rows.map(row => row.count));
      return {
        kind,
        label: types[kind].label,
        color: types[kind].color,
        total: types[kind].total,
        completed: types[kind].completed,
        percent: share(types[kind].completed, types[kind].total),
        statuses: rows.map(row => ({ ...row, percent: share(row.count, counted) })),
      };
    }).sort((a, b) => b.total - a.total),
  };
}

// Navigation state for the streak sheet (C-SHEET-NAV): a single selected media type opens drilled in,
// and the presenter's title follows the drilled-into type.
export function initialStreakKind(model) {
  const selected = model.mediaTypes?.selected || [];
  if (selected.length !== 1) return null;
  const { types } = streakInsight(model.insights, selected, model.summary || {});
  return types.some(type => type.kind === selected[0]) ? selected[0] : null;
}

export function streakDrilldown(model, kind) {
  if (!kind) return null;
  const { types } = streakInsight(model.insights, model.mediaTypes?.selected || [], model.summary || {});
  const type = types.find(item => item.kind === kind);
  return type ? { type, title: uiMessage('%(value_1)s Streaks', type.singularLabel) } : null;
}

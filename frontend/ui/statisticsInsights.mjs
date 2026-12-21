// What the three Statistics insight sheets show, for whichever media types are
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
  if (!hours) return `${rest}min`;
  const days = format === 'long_units' ? Math.floor(hours / 24) : 0;
  hours -= days * 24;
  return [days ? `${days.toLocaleString()}d` : '', `${hours.toLocaleString()}h`, `${rest}min`]
    .filter(Boolean).join(' ');
}

// Daily contributions can be shorter than a minute. Round once, at the
// second, so small shares remain visible and carries are correct.
export function formatDailyMinutes(minutes, format = 'hours_minutes') {
  const seconds = Math.round(Math.max(0, number(minutes)) * 60);
  if (!seconds) return number(minutes) > 0 ? '<1s' : '0m';
  // Seconds only say something when there is less than a minute to show.
  const shown = seconds < 60 ? seconds : Math.round(seconds / 60) * 60;
  const days = format === 'long_units' ? Math.floor(shown / 86400) : 0;
  const hours = Math.floor((shown - days * 86400) / 3600);
  const mins = Math.floor(shown % 3600 / 60);
  const secs = shown % 60;
  return [days && `${days}d`, hours && `${hours}h`, mins && `${mins}m`, secs && `${secs}s`]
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
    metricAccessibilityLabel: `${formatDailyMinutes(daily, format)} per day, ${share} of tracked time`,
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
  const series = [['Plays', plays], ['Finished reads', finished]].filter(([, years]) => Object.keys(years).length);
  const years = [...new Set(series.flatMap(([, values]) => Object.keys(values)))].sort((a, b) => b - a);
  const reading = [];
  for (const kind of kinds.filter(value => READING.includes(value))) {
    const type = types[kind];
    for (const [key, column] of [['units', type.rates?.primary], ['finished', type.rates?.secondary]]) {
      if (!number(column?.total)) continue;
      reading.push({ key: `${kind}-${key}`, label: key === 'units'
        ? `${type.label}: ${column.unit.toLowerCase()} read` : `${type.label} finished`, value: amount(column.total),
      ...(key === 'finished' ? { finished: number(column.total), color: type.color } : {}) });
    }
    if (type.listening) reading.push({ key: `${kind}-listening`, label: `${type.label}: audiobook listening`, value: type.listening });
    for (const [bucket, count] of Object.entries(type.finishedByLength || {})) {
      const unit = type.rates?.primary?.unit?.toLowerCase() || 'pages';
      reading.push({ key: `${kind}-length-${bucket}`, label: `${type.label} finished at ${bucket} ${unit}`, value: amount(count) });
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
  const value = (column, key) => column.unit === 'Hours' ? duration(number(column[key]) * 60) : amount(column[key]);
  // A range shorter than a period has no honest average for it.
  const periods = [['per_year', 'Per year', 365], ['per_month', 'Per month', 31], ['per_day', 'Per day', 1]]
    .filter(([, , minimum]) => number(rangeDays) >= minimum);
  const days = activeDays(kinds, types);
  const habits = [];
  const playKinds = kinds.filter(kind => !READING.includes(kind));
  const plays = sum(playKinds.map(kind => types[kind].rates?.secondary?.total));
  if (plays) habits.push({ key: 'plays', label: 'Total plays', value: amount(plays) });
  const playedMinutes = sum(playKinds.map(kind => types[kind].minutes));
  if (plays && playedMinutes) {
    habits.push({ key: 'per-play', label: 'Average length of a play', value: duration(playedMinutes / plays) });
  }
  if (days) {
    habits.push({ key: 'active-share', label: 'Days with activity', value: number(rangeDays)
      ? `${days.toLocaleString()} of ${number(rangeDays).toLocaleString()} (${Math.round(days / rangeDays * 100)}%)`
      : days.toLocaleString() });
    habits.push({ key: 'active-day', label: 'Average on an active day', value: duration(number(totalMinutes) / days) });
  }
  const gameKinds = kinds.filter(kind => GAMES.includes(kind));
  const gameDays = activeDays(gameKinds, types);
  // With only games selected this is the active day figure above.
  if (gameDays && gameKinds.length < kinds.length) {
    habits.push({ key: 'gaming-day', label: 'Average on a day you played games',
      value: duration(sum(gameKinds.map(kind => types[kind].minutes)) / gameDays) });
  }
  if (insights?.readingLength && kinds.some(kind => READING.includes(kind))) {
    habits.push({ key: 'reading-length', label: 'Average length of a finished read',
      value: `${amount(insights.readingLength)} pages` });
  }
  const mix = (number(totalMinutes) > 0 && number(rangeDays) > 0 ? kinds : []).map(kind => ({
    kind, label: types[kind].label, color: types[kind].color, minutes: number(types[kind].minutes),
  })).filter(type => type.minutes > 0).sort((a, b) => b.minutes - a.minutes)
    .map(type => ({ ...type, time: duration(type.minutes), tracked: formatDailyMinutes(type.minutes, format),
      daily: formatDailyMinutes(number(rangeDays) > 0 ? type.minutes / rangeDays : 0, format),
      share: timeShare(type.minutes, number(totalMinutes)) }));
  return {
    ...history(kinds, types),
    mix,
    total: duration(totalMinutes),
    daily: formatDailyMinutes(number(rangeDays) > 0 ? number(totalMinutes) / rangeDays : 0, format),
    rangeDays: number(rangeDays),
    activeDays: days,
    activeShare: days && number(rangeDays) ? Math.round(days / rangeDays * 100) : null,
    activeDay: days ? duration(number(totalMinutes) / days) : null,
    activeDayAverage: days ? formatDailyMinutes(number(totalMinutes) / days, format) : null,
    columns: columns.map(column => column.unit),
    rows: periods.map(([key, label]) => ({ key, label, values: columns.map(column => value(column, key)) })),
    habits,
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

function normalizeStreakRow(row, live) {
  return {
    key: row.key,
    kind: row.kind,
    grouping: row.grouping || '',
    title: row.title || '',
    image: row.image || '',
    landscape: row.landscape || '',
    href: row.href || '',
    detail: row.detail || '',
    typeLabel: row.type_label || '',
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
      rankings[grouping] = (rows || []).map(row => normalizeStreakRow(row, live));
    }
    return {
      kind,
      label: item.label || kind,
      singularLabel: item.singular_label || item.label || kind,
      color: item.color || '',
      grouping: item.grouping || '',
      groupings: (item.groupings || []).map(group => ({ ...group })),
      rankings,
      contentCount: number(item.content_count),
      ...streak,
    };
  }).filter(type => type.longest > 0 || type.current > 0 || type.activeDays > 0)
    .sort((a, b) => b.current - a.current || b.longest - a.longest
      || b.longestEnd.localeCompare(a.longestEnd) || a.label.localeCompare(b.label));
  const topContent = (streaks.top_content || [])
    .filter(row => kinds.includes(row.kind))
    .map(row => normalizeStreakRow(row, live))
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
  return type ? { type, title: `${type.singularLabel} Streaks` } : null;
}

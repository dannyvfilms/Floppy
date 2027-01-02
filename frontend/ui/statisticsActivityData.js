// Data shaping for the Statistics activity row. Pure functions, shared by the
// web and Expo, over the server's own chart values.

export const TREND_OPTIONS = { month: 'Most Active Month', weekday: 'Most Active Day', time: 'Most Active Time' };
export const VIEW_OPTIONS = { rhythm: 'Activity Rhythm', heatmap: 'Activity Heat Map', media_types: 'Hours by Media Type', reading: 'Reading Progress' };
export const TREND_SERIES = { month: 'hoursByMonth', weekday: 'hoursByWeekday', time: 'hoursByTimeOfDay' };

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const WEEKDAYS = { Mon: 'Monday', Tue: 'Tuesday', Wed: 'Wednesday', Thu: 'Thursday', Fri: 'Friday', Sat: 'Saturday', Sun: 'Sunday' };
const HEAT_THRESHOLDS = [0, 3, 6, 9];

const number = value => Number(value) || 0;
export const sum = values => values.reduce((total, value) => total + number(value), 0);

export const hourName = hour => `${hour % 12 || 12} ${hour < 12 ? 'AM' : 'PM'}`;

export const plural = (count, one, many = `${one}s`) => `${Math.round(count).toLocaleString()} ${Math.round(count) === 1 ? one : many}`;

export function hoursText(hours) {
  const value = number(hours);
  if (value > 0 && value < 1) return plural(Math.max(1, value * 60), 'minute');
  return plural(value, 'hour');
}

// Level 0 is empty, 1 to 4 scale with the busiest cell.
export function intensity(value, peak) {
  if (number(value) <= 0) return 0;
  return Math.min(4, Math.max(1, Math.ceil((number(value) / Math.max(1, peak)) * 4)));
}

function mergeSeries(models) {
  const base = models.find(model => model?.labels?.length) || {};
  const labels = base.labels || [];
  return { labels, data: labels.map((_, index) => sum(models.map(model => model?.data?.[index]))) };
}

function mergeRhythm(models) {
  return {
    matrix: Array.from({ length: 7 }, (_, day) => Array.from({ length: 24 }, (_unused, hour) =>
      sum(models.map(model => model?.matrix?.[day]?.[hour])))),
  };
}

// The server sends a heat map as its first day, week count and the days that
// had activity, as day-number and count pairs (_compact_heatmap_weeks); this rebuilds the weeks the charts
// draw. A heat map that already has weeks, as Expo builds, passes through.
const expandedHeatmaps = new WeakMap();
export function expandHeatmap(heatmap) {
  if (!heatmap || heatmap.weeks || !heatmap.firstDay) return heatmap;
  if (expandedHeatmaps.has(heatmap)) return expandedHeatmaps.get(heatmap);
  const [year, month, day] = heatmap.firstDay.split('-').map(Number);
  const counts = new Map();
  for (let at = 0; at + 1 < (heatmap.counts || []).length; at += 2) counts.set(heatmap.counts[at], heatmap.counts[at + 1]);
  const last = heatmap.lastDay || '';
  const weeks = Array.from({ length: heatmap.weekCount || 0 }, (_week, weekIndex) => ({
    days: Array.from({ length: Math.min(7, (heatmap.dayCount ?? heatmap.weekCount * 7) - weekIndex * 7) }, (_day, dayIndex) => {
      const offset = weekIndex * 7 + dayIndex;
      const key = new Date(Date.UTC(year, month - 1, day + offset)).toISOString().slice(0, 10);
      const future = !last || key > last;
      const count = future ? 0 : number(counts.get(offset));
      const level = count <= 0 ? 0 : HEAT_THRESHOLDS.findIndex(limit => count <= limit);
      return { key, count, level: level === -1 ? 4 : level, future };
    }),
  }));
  const { firstDay, weekCount, dayCount, lastDay, counts: _counts, ...labels } = heatmap;
  const model = { ...labels, weeks };
  expandedHeatmaps.set(heatmap, model);
  return model;
}

const expandedCharts = new WeakMap();
function withHeatmap(chart) {
  if (!chart?.heatmap || chart.heatmap.weeks) return chart;
  if (!expandedCharts.has(chart)) expandedCharts.set(chart, { ...chart, heatmap: expandHeatmap(chart.heatmap) });
  return expandedCharts.get(chart);
}

function mergeHeatmap(models, fallback) {
  const base = fallback || models[0] || {};
  return {
    ...base,
    weeks: (base.weeks || []).map((week, weekIndex) => ({
      days: (week.days || []).map((day, dayIndex) => {
        if (day.future) return day;
        const count = sum(models.map(model => model?.weeks?.[weekIndex]?.days?.[dayIndex]?.count));
        const level = count <= 0 ? 0 : HEAT_THRESHOLDS.findIndex(limit => count <= limit);
        return { ...day, count, level: level === -1 ? 4 : level };
      }),
    })),
  };
}

// The chart family for the page's media-type filter: none selected is all of
// them, one is that type's own, several are added together.
export function selectActivityCharts(activity, selectedTypes = []) {
  const types = activity?.types || {};
  const chosen = selectedTypes.map(type => withHeatmap(types[type])).filter(Boolean);
  if (!chosen.length) return withHeatmap(activity?.all) || {};
  if (chosen.length === 1) return chosen[0];
  const pick = key => chosen.map(model => model?.[key]);
  return {
    rhythm: mergeRhythm(pick('rhythm')),
    heatmap: mergeHeatmap(pick('heatmap'), expandHeatmap(activity?.all?.heatmap)),
    hoursByMonth: mergeSeries(pick('hoursByMonth')),
    hoursByWeekday: mergeSeries(pick('hoursByWeekday')),
    hoursByTimeOfDay: mergeSeries(pick('hoursByTimeOfDay')),
  };
}

// The bars and the takeaway for one of the three trends.
export function trendModel(kind, series) {
  const labels = series?.labels || [];
  const values = labels.map((_, index) => number(series?.data?.[index]));
  const bars = labels.map((label, index) => {
    if (kind === 'month') return { name: MONTHS[index] || label, short: (MONTHS[index] || label).slice(0, 3) };
    if (kind === 'weekday') return { name: WEEKDAYS[label] || label, short: label };
    return { name: hourName(index), short: index % 6 === 0 ? hourName(index) : '' };
  }).map((bar, index) => ({ ...bar, value: values[index] }));
  const peak = Math.max(0, ...values);
  const leader = peak > 0 ? values.indexOf(peak) : -1;
  if (leader === -1) return { bars, peak, leader, headline: '', sentence: '' };
  const subject = kind === 'month' ? 'month' : kind === 'weekday' ? 'day of the week' : 'hour of the day';
  return {
    bars,
    peak,
    leader,
    headline: bars[leader].name,
    sentence: `Your most active ${subject} with ${hoursText(peak)}.`,
  };
}

export function rhythmPeak(matrix = []) {
  let best = { day: 0, hour: 0, count: 0 };
  matrix.forEach((row, day) => row.forEach((count, hour) => {
    if (number(count) > best.count) best = { day, hour, count: number(count) };
  }));
  return best;
}

const parseDay = key => {
  const [year, month, day] = String(key).split('-').map(Number);
  return new Date(year, (month || 1) - 1, day || 1);
};
const isoDay = date => [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'), String(date.getDate()).padStart(2, '0')].join('-');
export const shortDate = (key, options = { month: 'short', day: 'numeric' }) => parseDay(key).toLocaleDateString('en-US', options);

// Pages, chapters and issues read, one daily chart per unit so that unlike
// units are never added together.
export function readingCharts(daily, selectedTypes = []) {
  const datasets = (daily?.reading || []).filter(dataset =>
    !selectedTypes.length || selectedTypes.includes(dataset.media_type));
  return [...new Set(datasets.map(dataset => dataset.unit))].map(unit => ({
    unit,
    daily: { labels: daily.labels, datasets: datasets.filter(dataset => dataset.unit === unit) },
  }));
}

// Hours per media type, grouped so a long range stays readable: days up to 45,
// then weeks, months or years, whichever first fits in 36 bars.
export function bucketDailyHours(daily, selectedTypes = []) {
  const labels = daily?.labels || [];
  const datasets = (daily?.datasets || []).filter(dataset =>
    !selectedTypes.length || selectedTypes.includes(dataset.media_type));
  let unit = 'day';
  if (labels.length > 45) {
    const first = parseDay(labels[0]);
    const last = parseDay(labels[labels.length - 1]);
    const months = (last.getFullYear() - first.getFullYear()) * 12 + last.getMonth() - first.getMonth() + 1;
    unit = Math.ceil(labels.length / 7) <= 36 ? 'week' : months <= 36 ? 'month' : 'year';
  }
  const keys = [];
  const rows = new Map();
  const spansYears = labels.length > 0 && labels[0].slice(0, 4) !== labels[labels.length - 1].slice(0, 4);
  labels.forEach((label, index) => {
    let key = label;
    if (unit === 'week') {
      const date = parseDay(label);
      date.setDate(date.getDate() - ((date.getDay() + 6) % 7));
      key = isoDay(date);
    } else if (unit === 'month') key = label.slice(0, 7);
    else if (unit === 'year') key = label.slice(0, 4);
    if (!rows.has(key)) {
      rows.set(key, datasets.map(() => 0));
      keys.push(key);
    }
    datasets.forEach((dataset, series) => { rows.get(key)[series] += number(dataset.data?.[index]); });
  });
  const year = spansYears ? { year: 'numeric' } : {};
  const buckets = keys.map(key => {
    const values = rows.get(key);
    const short = unit === 'year' ? key
      : unit === 'month' ? shortDate(`${key}-01`, { month: 'short', ...(spansYears ? { year: '2-digit' } : {}) })
        : shortDate(key);
    const name = unit === 'year' ? key
      : unit === 'month' ? shortDate(`${key}-01`, { month: 'long', year: 'numeric' })
        : unit === 'week' ? `Week of ${shortDate(key, { month: 'short', day: 'numeric', ...year })}`
          : shortDate(key, { weekday: 'short', month: 'short', day: 'numeric', ...year });
    return { key, short, name, values, total: sum(values) };
  });
  const series = datasets.map((dataset, index) => ({
    key: dataset.media_type || dataset.label,
    label: dataset.label,
    color: dataset.background_color,
    total: sum(buckets.map(bucket => bucket.values[index])),
  }));
  return { unit, buckets, series, total: sum(series.map(item => item.total)), peak: Math.max(0, ...buckets.map(bucket => bucket.total)) };
}

// Calendar columns with their month captions, and the last week that has
// happened (all-future weeks are padding the calendar need not scroll to).
export function heatmapModel(heatmap) {
  const weeks = heatmap?.weeks || [];
  let lastWeek = 0;
  let activeDays = 0;
  let activities = 0;
  const captions = [];
  let month = '';
  weeks.forEach((week, index) => {
    (week.days || []).forEach(day => {
      if (day.future) return;
      lastWeek = index;
      if (number(day.count) > 0) activeDays += 1;
      activities += number(day.count);
    });
    const first = week.days?.[0]?.key;
    if (first && first.slice(0, 7) !== month) {
      const newYear = month && first.slice(0, 4) !== month.slice(0, 4);
      month = first.slice(0, 7);
      captions.push({ index, label: shortDate(first, newYear ? { month: 'short', year: '2-digit' } : { month: 'short' }) });
    }
  });
  // A caption needs three columns, so a clipped first month gives way.
  const spaced = captions.filter((caption, index) => !captions[index + 1] || captions[index + 1].index - caption.index > 2);
  return { weeks, lastWeek, activeDays, activities, captions: spaced };
}

// Cells are always square and in one grid, so the unit of a square changes
// with the room: a day, then a week, then a month. 9pt is the smallest pitch
// that still reads and can be tapped.
const HEAT_PITCH = 9;

export function heatmapUnit(width, weeks, months) {
  if (weeks * HEAT_PITCH <= width) return 'day';
  return months * HEAT_PITCH <= width ? 'week' : 'month';
}

// A week belongs to the month its middle day is in.
const weekMonth = week => (week.days?.[3] || week.days?.[0])?.key?.slice(0, 7) || '';
export const heatmapMonthCount = heatmap => new Set((heatmap?.weeks || []).map(weekMonth)).size;

// The grid as columns of cells, left to right in time, with its axis captions.
// Days: a column per week. Weeks: a column per month. Months: a column per
// calendar month and a row per year.
export function heatmapColumns(heatmap, unit) {
  if (unit === 'day') {
    const { weeks, captions } = heatmapModel(heatmap);
    return { columns: weeks.map(week => week.days || []), captions };
  }
  if (unit === 'week') {
    const byMonth = new Map();
    (heatmap?.weeks || []).forEach(week => {
      const month = weekMonth(week);
      if (!byMonth.has(month)) byMonth.set(month, []);
      const past = (week.days || []).filter(day => !day.future);
      byMonth.get(month).push({ key: week.days?.[0]?.key, future: !past.length, count: sum(past.map(day => day.count)) });
    });
    const peak = Math.max(0, ...[...byMonth.values()].flat().map(cell => cell.count));
    const spansYears = new Set([...byMonth.keys()].map(month => month.slice(0, 4))).size > 1;
    return {
      columns: [...byMonth.values()].map(cells => cells.map(cell => ({ ...cell, level: intensity(cell.count, peak) }))),
      captions: [...byMonth.keys()].map((month, index) => ({
        index, label: shortDate(`${month}-01`, { month: 'short', ...(spansYears ? { year: '2-digit' } : {}) }),
      })),
    };
  }
  const { years, peak } = heatmapMonths(heatmap);
  return {
    columns: MONTHS.map((_, index) => years.map(({ months: cells }) => (
      { ...cells[index], level: intensity(cells[index].count, peak) }))),
    captions: MONTHS.map((name, index) => ({ index, label: name[0] })),
  };
}

// Drop axis captions that would run into the one before.
export function spacedCaptions(captions, size, room) {
  let last = -Infinity;
  return captions.filter(caption => {
    if ((caption.index - last) * size < room) return false;
    last = caption.index;
    return true;
  });
}

// One entry per year, one cell per month, from the same daily counts.
export function heatmapMonths(heatmap) {
  const totals = new Map();
  let latest = '';
  (heatmap?.weeks || []).forEach(week => (week.days || []).forEach(day => {
    if (day.future || !day.key) return;
    const month = day.key.slice(0, 7);
    if (month > latest) latest = month;
    totals.set(month, (totals.get(month) || 0) + number(day.count));
  }));
  const active = [...totals].filter(([, count]) => count > 0).map(([month]) => month).sort();
  if (!active.length) return { years: [], peak: 0 };
  const years = [];
  for (let year = Number(active[0].slice(0, 4)); year <= Number(latest.slice(0, 4)); year += 1) {
    years.push({ year, months: Array.from({ length: 12 }, (_, index) => {
      const key = `${year}-${String(index + 1).padStart(2, '0')}`;
      return { key, count: totals.get(key) || 0, future: key > latest };
    }) });
  }
  return { years, peak: Math.max(...totals.values()) };
}

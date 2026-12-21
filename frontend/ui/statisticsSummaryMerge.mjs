// Adds up the per-type summary rows when several media types are selected.
// Web and native share it so the Statistics cards agree.

const WEEKDAY_NAMES = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
];
const DAY_MS = 86400000;

export function epochDayToIso(day) {
  return new Date(day * DAY_MS).toISOString().slice(0, 10);
}

function expandRuns(runs) {
  const days = new Set();
  for (const [start, length] of runs || []) {
    for (let offset = 0; offset < (Number(length) || 0); offset += 1) {
      days.add(Number(start) + offset);
    }
  }
  return days;
}

// One calendar-day streak model for a set of active epoch days. Multiple
// events on one day already collapse into the set. A live range ending today
// keeps a run ending yesterday active until today ends; a historical range
// requires activity on its end day.
export function streaksFromDays(daySet, endDay, live = false) {
  const days = [...daySet].sort((a, b) => a - b);
  if (!days.length) {
    return {
      current: 0,
      currentStart: null,
      currentEnd: null,
      longest: 0,
      longestStart: null,
      longestEnd: null,
      latest: null,
      activeDays: 0,
    };
  }
  let longest = 1;
  let longestStart = days[0];
  let longestEnd = days[0];
  let streakStart = days[0];
  let prev = days[0];
  const closeRun = () => {
    const length = prev - streakStart + 1;
    if (length > longest || (length === longest && prev > longestEnd)) {
      longest = length;
      longestStart = streakStart;
      longestEnd = prev;
    }
  };
  for (let index = 1; index < days.length; index += 1) {
    if (days[index] - prev === 1) {
      prev = days[index];
      continue;
    }
    closeRun();
    streakStart = days[index];
    prev = days[index];
  }
  closeRun();

  let current = 0;
  let currentStart = null;
  let currentEnd = null;
  const candidates = endDay === null || endDay === undefined ? [] : [Number(endDay)];
  if (live && candidates.length) candidates.push(candidates[0] - 1);
  for (const candidate of candidates) {
    if (!daySet.has(candidate)) continue;
    let start = candidate;
    while (daySet.has(start - 1)) start -= 1;
    const length = candidate - start + 1;
    if (length > current) {
      current = length;
      currentStart = start;
      currentEnd = candidate;
    }
    break;
  }
  return {
    current,
    currentStart,
    currentEnd,
    longest,
    longestStart,
    longestEnd,
    latest: days[days.length - 1],
    activeDays: days.length,
  };
}

export function streaksFromRuns(runs, endDay, live = false) {
  return streaksFromDays(expandRuns(runs), endDay, live);
}

export function mergeSummary(rows) {
  if (!rows.length) return {};
  let completed = 0;
  let total = 0;
  let totalMinutes = 0;
  let scoreSum = 0;
  let scoreCount = 0;
  const weekday = [0, 0, 0, 0, 0, 0, 0];
  const activeDays = new Set();
  let endDay;
  let rangeEndDay;
  let live = false;
  rows.forEach((row) => {
    completed += row.completed || 0;
    total += row.total || 0;
    totalMinutes += row.totalMinutes || 0;
    scoreSum += row.scoreSum || 0;
    scoreCount += row.scoreCount || 0;
    (row.weekdayMinutes || []).forEach((minutes, index) => {
      weekday[index] += minutes;
    });
    (row.activeRuns || []).forEach(([start, length]) => {
      for (let offset = 0; offset < length; offset += 1) {
        activeDays.add(start + offset);
      }
    });
    if (row.streakEndDay !== undefined && row.streakEndDay !== null) {
      endDay = row.streakEndDay;
    }
    if (row.streakRangeEndDay !== undefined && row.streakRangeEndDay !== null) {
      rangeEndDay = row.streakRangeEndDay;
    }
    if (row.streakLive) live = true;
  });
  if (rangeEndDay === undefined) rangeEndDay = endDay;

  const weekdayTotal = weekday.reduce((sum, minutes) => sum + minutes, 0);
  let mostActiveDay = '';
  let mostActivePercentage = 0;
  if (weekdayTotal > 0) {
    const top = weekday.indexOf(Math.max(...weekday));
    mostActiveDay = WEEKDAY_NAMES[top];
    mostActivePercentage = Math.round((weekday[top] / weekdayTotal) * 100);
  }
  const streaks = streaksFromDays(activeDays, rangeEndDay, live);
  const start = streaks.longestStart === null ? '' : epochDayToIso(streaks.longestStart);
  const end = streaks.longestEnd === null ? '' : epochDayToIso(streaks.longestEnd);
  const currentStart = streaks.currentStart === null ? '' : epochDayToIso(streaks.currentStart);
  const currentEnd = streaks.currentEnd === null ? '' : epochDayToIso(streaks.currentEnd);
  const latest = streaks.latest === null ? '' : epochDayToIso(streaks.latest);

  return {
    completed,
    total,
    totalMinutes,
    totalHours: Math.round(totalMinutes / 60),
    totalDays: Math.floor(totalMinutes / 60 / 24),
    averageScore: scoreCount ? Math.round((scoreSum / scoreCount) * 100) / 100 : null,
    hasScore: scoreCount > 0,
    mostActiveDay,
    mostActiveDayLabel: mostActiveDay,
    mostActiveDayPercentage: mostActivePercentage,
    currentStreak: streaks.current,
    currentStreakStart: currentStart,
    currentStreakEnd: currentEnd,
    longestStreak: streaks.longest,
    longestStreakStart: start,
    longestStreakEnd: end,
    longestStreakDates: start && start !== end ? `${start} – ${end}` : start,
    latestActivity: latest,
    activeDayCount: streaks.activeDays,
    streakLive: live,
    streakRangeEndDay: rangeEndDay,
    typeLabel: 'titles',
    typeFlavor: 'stories, ideas, and worlds',
  };
}

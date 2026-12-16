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

function epochDayToIso(day) {
  return new Date(day * DAY_MS).toISOString().slice(0, 10);
}

function streaksFromDays(daySet, endDay) {
  const days = [...daySet].sort((a, b) => a - b);
  if (!days.length) {
    return { current: 0, longest: 0, longestStart: null, longestEnd: null };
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
  if (endDay !== null && daySet.has(endDay)) {
    current = 1;
    while (daySet.has(endDay - current)) current += 1;
  }
  return { current, longest, longestStart, longestEnd };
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
  });

  const weekdayTotal = weekday.reduce((sum, minutes) => sum + minutes, 0);
  let mostActiveDay = '';
  let mostActivePercentage = 0;
  if (weekdayTotal > 0) {
    const top = weekday.indexOf(Math.max(...weekday));
    mostActiveDay = WEEKDAY_NAMES[top];
    mostActivePercentage = Math.round((weekday[top] / weekdayTotal) * 100);
  }
  const streaks = streaksFromDays(activeDays, endDay);
  const start = streaks.longestStart === null ? '' : epochDayToIso(streaks.longestStart);
  const end = streaks.longestEnd === null ? '' : epochDayToIso(streaks.longestEnd);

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
    longestStreak: streaks.longest,
    longestStreakStart: start,
    longestStreakDates: start && start !== end ? `${start} – ${end}` : start,
    typeLabel: 'titles',
    typeFlavor: 'stories, ideas, and worlds',
  };
}

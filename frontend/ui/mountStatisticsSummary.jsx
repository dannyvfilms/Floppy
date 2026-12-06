import React, { useEffect, useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { StatisticsView } from '../pages/StatisticsView';
import { StatisticsActivityOverview } from './StatisticsSummary';
import { StatisticsToolbar } from './StatisticsToolbar';
import { StatisticsPreferencesButton, StatisticsPreferencesModal } from './StatisticsPreferences';
import { rootStyle } from './rootStyle.web';
import { useShelfCardWidth } from './shelfWidth.web';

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

function themeRadius(css) {
  const value = parseFloat(css.getPropertyValue('--theme-radius'));
  return Number.isFinite(value) && value > 0 ? value : 18;
}

function surfaceColor(css, token) {
  const base = token('--color-surface', '#27272a');
  const opacity = parseFloat(css.getPropertyValue('--theme-surface-opacity'));
  const percent = Number.isFinite(opacity) ? opacity : 100;
  const hex = base.replace('#', '');
  if (percent >= 100 || !/^[0-9a-fA-F]{6}$/.test(hex)) return base;
  const r = parseInt(hex.slice(0, 2), 16);
  const g = parseInt(hex.slice(2, 4), 16);
  const b = parseInt(hex.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${percent / 100})`;
}

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  return {
    light: css.colorScheme === 'light',
    background: token('--color-page-bg', '#18181b'),
    surface: surfaceColor(css, token),
    surfaceStrong: token('--color-surface-strong', '#3f3f46'),
    surfaceMuted: token('--color-surface-muted', '#52525b'),
    border: token('--color-surface-border', token('--color-border', '#3f3f46')),
    text: token('--color-text', '#fafafa'),
    textSecondary: token('--color-text-secondary', '#d4d4d8'),
    textMuted: token('--color-text-muted', '#a1a1aa'),
    accent: token('--color-accent', '#6366f1'),
    accentStrong: token('--color-accent-strong', '#4f46e5'),
    accentContrast: '#ffffff',
    link: token('--color-link', '#818cf8'),
    danger: token('--color-danger', '#ef4444'),
    warning: token('--color-warning', '#f59e0b'),
    success: token('--color-success', '#10b981'),
    radius: themeRadius(css),
    radiusSmall: 6,
  };
}

function readSelectedTypes(validTypes, preferred = []) {
  const params = new URLSearchParams(window.location.search);
  const wanted = new Set(
    params.has('media-type')
      ? params.get('media-type').split(',').map(value => value.trim())
      : preferred,
  );
  return validTypes.filter(value => wanted.has(value));
}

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

function mergeSummary(rows) {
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

function useStatisticsPalette() {
  const [palette, setPalette] = useState(readPalette);
  useEffect(() => {
    const update = () => setPalette(readPalette());
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'style'],
    });
    const scheme = window.matchMedia('(prefers-color-scheme: dark)');
    scheme.addEventListener('change', update);
    return () => {
      observer.disconnect();
      scheme.removeEventListener('change', update);
    };
  }, []);
  return palette;
}

function ToolbarAdapter({ host }) {
  const bridge = host.parentElement;
  const [state, setState] = useState(() => bridge.statisticsToolbar);
  const palette = useStatisticsPalette();
  useEffect(() => {
    const update = () => setState(bridge.statisticsToolbar);
    bridge.addEventListener('stats-toolbar-state', update);
    update();
    return () => bridge.removeEventListener('stats-toolbar-state', update);
  }, [bridge]);
  const send = (name, detail) => bridge.dispatchEvent(new CustomEvent(`stats-toolbar-${name}`, { detail }));
  return state ? <StatisticsToolbar {...state} palette={palette}
    onChangeRange={range => send('range', range)}
    onChangeMediaTypes={types => send('media', types)}
    onCompareMode={mode => send('compare', mode)}
    onRefresh={() => send('refresh')} /> : null;
}

function PreferencesAdapter({ host }) {
  const palette = useStatisticsPalette();
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const values = useMemo(() => ({
    activity_history_view: host.dataset.activityHistoryView,
    duration_format: host.dataset.durationFormat,
    week_start_day: host.dataset.weekStartDay,
    rating_scale: host.dataset.ratingScale,
    stats_split_tv_anime: host.dataset.animeSplit === 'true',
  }), [host]);
  const translate = window.gettext || (message => message);

  useEffect(() => {
    // A standalone Duo exposes its interactive rail as a viewport inset.
    // Safari's decorative extension outside the viewport cannot receive taps.
    const portrait = window.matchMedia('(orientation: portrait)');
    const update = () => {
      const css = rootStyle();
      const right = parseFloat(css.getPropertyValue('--safe-right'));
      const left = parseFloat(css.getPropertyValue('--safe-left'));
      const edge = right >= 40 ? 'right' : left >= 40 ? 'left' : null;
      if (portrait.matches && edge) host.dataset.statisticsInsetRail = edge;
      else delete host.dataset.statisticsInsetRail;
    };
    update();
    window.addEventListener('resize', update);
    window.visualViewport?.addEventListener('resize', update);
    portrait.addEventListener('change', update);
    return () => {
      window.removeEventListener('resize', update);
      window.visualViewport?.removeEventListener('resize', update);
      portrait.removeEventListener('change', update);
    };
  }, [host]);

  function close() {
    if (!saving) {
      setOpen(false);
      setError('');
    }
  }

  async function save(next) {
    setSaving(true);
    setError('');
    try {
      const response = await fetch(host.dataset.saveUrl, {
        method: 'POST',
        headers: { 'X-CSRFToken': host.dataset.csrf },
        body: new URLSearchParams(next),
      });
      if (!response.ok) throw new Error(String(response.status));
      window.location.reload();
    } catch {
      setError(translate('Statistics preferences could not be saved. Try again.'));
      setSaving(false);
    }
  }

  return <>
    <StatisticsPreferencesButton label={translate('Statistics preferences')}
      palette={{ ...palette, accentStrong: `var(--stats-button-surface, ${palette.accentStrong})`,
        accent: `var(--stats-button-surface, ${palette.accent})`, accentText: 'var(--stats-button-ink, #fff)' }}
      onPress={() => setOpen(true)} />
    <StatisticsPreferencesModal open={open} values={values}
      splitAvailable={host.hasAttribute('data-anime-split')} saving={saving} error={error}
      palette={palette} variant="web" translate={translate} onClose={close} onSave={save} />
  </>;
}

function Adapter({ props }) {
  const palette = useStatisticsPalette();
  const highlightCardWidth = useShelfCardWidth();
  const validTypes = useMemo(() => [...new Set([
    ...Object.keys(props.types || {}), ...Object.keys(props.highlightGoals?.byType || {}),
  ])], [props.types, props.highlightGoals]);
  const [selectedTypes, setSelectedTypes] = useState(() => readSelectedTypes(validTypes, props.selectedMediaTypes));

  useEffect(() => {
    const updateSelection = () => setSelectedTypes(readSelectedTypes(validTypes));
    window.addEventListener('stats-media-type-changed', updateSelection);
    window.addEventListener('popstate', updateSelection);
    return () => {
      window.removeEventListener('stats-media-type-changed', updateSelection);
      window.removeEventListener('popstate', updateSelection);
    };
  }, [validTypes]);

  const model = useMemo(() => {
    const single = selectedTypes.length === 1 ? selectedTypes[0] : null;
    const summary = single
      ? props.types?.[single] || props.all
      : selectedTypes.length > 1
        ? mergeSummary(selectedTypes.map(type => props.types?.[type]).filter(Boolean))
        : props.all;
    return {
      summary: summary || {},
      highlightGoals: props.highlightGoals || {},
      highlightCardWidth,
      rankings: props.rankings,
      rankingRange: props.rankingRange,
      mediaTypes: { selected: selectedTypes },
      scaleMax: props.scaleMax || 10,
      rangeDays: props.rangeDays || 0,
      updatedLabel: props.updatedLabel || '',
      loading: false,
      error: false,
    };
  }, [props, selectedTypes, highlightCardWidth]);

  function openHighlight(item) {
    if (item?.href) window.location.assign(item.href);
  }

  const translate = window.gettext || (message => message);
  return <StatisticsView
    title=""
    subtitle=""
    chrome={false}
    sections={['summary']}
    palette={palette}
    summary={<StatisticsActivityOverview
      model={model}
      palette={palette}
      labels={{
        averageDaily: translate('Avg. Daily'),
        averageRating: translate('Avg. Rating'),
        completion: translate('Completion'),
        mostActiveDay: translate('Busiest Day'),
        currentStreak: translate('Streak'),
        hoursShort: translate('hrs'),
        highlightsTitle: translate('Your Highlights'),
        highlightsCopy: translate('Standouts from your library this period.'),
      }}
      onSelectHighlight={openHighlight} />} />;
}

export function mountStatisticsSummary(host, props) {
  if (host.matches('[data-statistics-preferences-root]')) return mountRoot(host, <PreferencesAdapter host={host} />);
  return mountRoot(host, host.matches('[data-statistics-toolbar-root]')
    ? <ToolbarAdapter host={host} />
    : <Adapter props={props} />);
}

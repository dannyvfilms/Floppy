import { uiCount, uiMessage, uiText } from './uiText';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { StatisticsView } from '../pages/StatisticsView';
import { StatisticsActivityOverview } from './StatisticsSummary';
import { StatisticsToolbar } from './StatisticsToolbar';
import { StatisticsPreferencesButton, StatisticsPreferencesModal } from './StatisticsPreferences';
import { readRail, rootStyle } from './rootStyle.web';
import { useShelfCardWidth } from './shelfWidth.web';
import { mergeSummary } from './statisticsSummaryMerge.mjs';
import { deliverExport, exportActions, exportOptions } from './statisticsExport.web';
import {
  DAILY_KEY, interestKey, mergeRankings, mergeStory, mergeStreaks, missingStoryScope, storyKey, streakKey,
} from './statisticsDeferred.mjs';
import { useStatisticsDetail } from './statisticsDetail.web';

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
  // The page owns the selected range and media filter; it hands over the address.
  const exporter = useMemo(() => state?.exportUrl ? {
    options: exportOptions(state.labels),
    actions: exportActions(state.labels),
    deliver: deliverExport,
    load: async option => {
      const response = await fetch(`${state.exportUrl(option.format)}&download=1`, { credentials: 'same-origin' });
      if (!response.ok) throw new Error(uiMessage('The server answered %(value_1)s.', response.status));
      const filename = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') || '')?.[1];
      const content = await response.text();
      return {
        filename: filename || `floppy-statistics.${option.format === 'csv' ? 'csv' : 'md'}`,
        content_type: option.format === 'csv' ? 'text/csv' : 'text/markdown',
        content,
      };
    },
  } : undefined, [state]);
  return state ? <StatisticsToolbar {...state} palette={palette} exporter={exporter}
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
    duration_format: host.dataset.durationFormat,
    week_start_day: host.dataset.weekStartDay,
    stats_split_tv_anime: host.dataset.animeSplit === 'true',
  }), [host]);
  const translate = window.gettext || (message => message);

  useEffect(() => {
    // A standalone Duo exposes its interactive rail as a viewport inset.
    // Safari's decorative extension outside the viewport cannot receive taps.
    const portrait = window.matchMedia('(orientation: portrait)');
    const update = () => {
      const { right, left } = readRail();
      const edge = right ? 'right' : left ? 'left' : null;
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

// Single-type summaries are translated by Django. A combined selection has
// its own count, so choose the plural again after adding up the selected rows.
function mergedSummary(rows) {
  const summary = mergeSummary(rows);
  return {
    ...summary,
    typeLabel: uiCount('title', 'titles', summary.total ?? 0),
    typeFlavor: uiText('stories, ideas, and worlds'),
    mostActiveDayLabel: summary.mostActiveDay ? uiText(summary.mostActiveDay) : '',
  };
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

  // Parts the page left out are read when first needed (statistics_detail).
  const { results, request, version } = useStatisticsDetail(props.detailUrl);
  const requestInterestMode = useCallback((mode, rating) => request(
    interestKey(mode, rating), { section: 'interests', mode, rating: rating ? '1' : '0' },
  ), [request]);
  const requestStreakRankings = useCallback(kind => request(
    streakKey(kind), { section: 'streak', kind },
  ), [request]);
  const requestDailyHours = useCallback(() => request(DAILY_KEY, { section: 'daily' }), [request]);
  const missingScope = missingStoryScope(props.mediaStory, selectedTypes);
  useEffect(() => {
    if (missingScope) request(storyKey(missingScope), { section: 'story', scope: missingScope });
  }, [missingScope, request]);

  const model = useMemo(() => {
    const single = selectedTypes.length === 1 ? selectedTypes[0] : null;
    const summary = single
      ? props.types?.[single] || props.all
      : selectedTypes.length > 1
        ? mergedSummary(selectedTypes.map(type => props.types?.[type]).filter(Boolean))
        : props.all;
    return {
      summary: summary || {},
      highlightGoals: props.highlightGoals || {},
      highlightCardWidth,
      rankings: props.detailUrl && props.rankings
        ? { ...mergeRankings(props.rankings, results), requestInterestMode }
        : props.rankings,
      mediaStory: mergeStory(props.mediaStory, results),
      activity: props.detailUrl && props.activity ? {
        ...props.activity,
        dailyHours: results.get(DAILY_KEY)?.dailyHours || props.activity.dailyHours,
        dailyDeferred: props.activity.dailyDeferred && !results.has(DAILY_KEY),
        requestDailyHours,
      } : props.activity,
      insights: props.detailUrl && props.insights
        ? { ...mergeStreaks(props.insights, results), requestStreakRankings }
        : props.insights,
      rankingRange: props.rankingRange,
      mediaTypes: { selected: selectedTypes },
      scaleMax: props.scaleMax || 10,
      rangeDays: props.rangeDays || 0,
      updatedLabel: props.updatedLabel || '',
      loading: false,
      error: false,
    };
  }, [props, selectedTypes, highlightCardWidth, results, version, requestInterestMode, requestDailyHours, requestStreakRankings]);

  function openHighlight(item) {
    if (item?.href) window.location.assign(item.href);
  }

  const translate = window.gettext || (message => message);
  // Saved through the same form post as the preferences sheet.
  function saveActivityChoice(key, value) {
    const form = document.querySelector('[data-statistics-preferences-root]')?.dataset;
    if (!form?.saveUrl) return;
    fetch(form.saveUrl, {
      method: 'POST',
      headers: { 'X-CSRFToken': form.csrf },
      body: new URLSearchParams({ [key]: value }),
      keepalive: true,
    }).catch(failure => console.warn(uiText('Statistics choice could not be saved'), failure));
  }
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
        title: translate('Your Media Story'),
        copy: translate('Patterns in what held your attention over time.'),
        emptyPeriod: translate('No activity'),
        showPeriod: translate('Show story for'),
      }}
      onSelectHighlight={openHighlight}
      onActivityPreference={saveActivityChoice} />} />;
}

export function mountStatisticsSummary(host, props) {
  if (host.matches('[data-statistics-preferences-root]')) return mountRoot(host, <PreferencesAdapter host={host} />);
  return mountRoot(host, host.matches('[data-statistics-toolbar-root]')
    ? <ToolbarAdapter host={host} />
    : <Adapter props={props} />);
}

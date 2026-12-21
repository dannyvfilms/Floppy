import { Modal, ModalCloseButton } from './Modal';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { actionIcons } from './actionIcons';
import { Badge } from './Badge';
import { Button } from './Button';
import { Button as FilterButton } from './Button.jsx';
import { RowGroup, GroupedRow, GroupedSelectRow, GroupedTextRow } from './GroupedRows';
import { DateTimePicker } from './DateTimePicker';
import { DropdownItem, DropdownSeparator } from './DropdownMenu';
import { toggleDropdownSelection } from './dropdownMetrics';
import { Title } from './Title';
import { Icon } from './Icon';
import { MediaCard } from './MediaCard.jsx';
import { HistoryRow } from './HistoryRow';
import { blockCollapsed, blockSignature, itemsPerRow, recycledBlocks } from './historyRecycling';
import { libraryGridLayout } from './mediaCardSizing';
import { RatingStars } from './RatingStars';
import { RefreshNotice } from './RefreshNotice';
import { TrackDateRow } from './TrackDateRow';

const DEFAULT_PALETTE = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentContrast: '#ffffff',
  link: '#818cf8',
  danger: '#ef4444',
  warning: '#f59e0b',
  success: '#10b981',
  radius: 8,
  radiusSmall: 6,
  mediaCard: {
    card: '#27272a',
    text: '#fafafa',
    textSecondary: '#d4d4d8',
    textMuted: '#a1a1aa',
    border: '#3f3f46',
    link: '#818cf8',
    star: '#facc15',
    chipBackground: 'rgba(24, 24, 27, 0.92)',
    chipText: '#ffffff',
    placeholder: '#3f3f46',
    progressTrack: 'rgba(24, 24, 27, 0.6)',
    progressFill: '#6366f1',
    progressPaused: 'rgba(99, 102, 241, 0.4)',
  },
};

const DEFAULT_LABELS = {
  history: 'History',
  previousYear: 'Go back one year',
  previousMonth: 'Go to previous month',
  nextMonth: 'Go to next month',
  currentMonth: 'Go to current month',
  filters: 'Filter',
  filterTitle: 'Filter',
  hideFilters: 'Hide filters',
  clearFilters: 'Clear filters',
  saveView: 'Save view',
  saveViewName: 'Name this view',
  apply: 'Apply',
  allTypes: 'All types',
  editTracking: 'Edit tracking',
  addToLists: 'Add to custom lists',
  viewYourActivity: 'View your activity history',
  mediaType: 'Media type',
  viewMode: 'View mode',
  layout: 'Layout',
  layoutGrid: 'Grid',
  layoutList: 'List',
  activity: 'History',
  release: 'Releases',
  releaseOne: 'release',
  genre: 'Genres',
  allGenres: 'All genres',
  noGenresSelected: 'No genres selected',
  allMedia: 'All media',
  videoGames: 'Video games',
  back: 'Back',
  from: 'From',
  to: 'To',
  dateRange: 'Date range',
  refreshing: 'Refreshing history in background...',
  dismiss: 'Dismiss refresh notice',
  refreshFailed: 'History could not be refreshed. Showing saved activity.',
  retryRefresh: 'Try again',
  loadMore: 'Load more',
  loadDay: 'Load this day',
  loadingDay: 'Loading this day...',
  loadDayError: 'This day could not be loaded.',
  retryDay: 'Retry day',
  noHistory: 'No watch history yet',
  noHistoryCopy: 'Start tracking movies and episodes to see them here.',
  loadError: 'History could not be loaded.',
  retry: 'Try again',
  loading: 'Loading history...',
  edit: 'Edit',
  delete: 'Delete',
  showMore: 'Show more',
  showLess: 'Show less',
  status: 'Status',
  rate: 'Rate',
  score: 'Score',
  close: 'Close',
  viewActivity: 'Activity',
  activityHistory: 'Activity history',
  activityCopy: 'Every session and repeat for this item.',
  jumpToDay: 'Jump to a session day',
  allDays: 'All days',
  noSessions: 'No sessions recorded for this entry.',
  sessions: 'Sessions',
  firstSession: 'First session',
  lastSession: 'Last session',
  averageSession: 'Average session',
  editHistory: 'Edit history entry',
  editHistoryCopy: 'Change the date, score or status for this entry.',
  editDate: 'Date',
  deleteHistory: 'Delete history entry',
  deleteConfirm: 'Delete this entry from your history? This cannot be undone.',
  save: 'Save',
  cancel: 'Cancel',
  clearDay: 'Show all days',
  altTitle: 'Show alternative title',
  nextEpisode: 'Jump to next episode',
  noStatus: 'No Status',
  open: 'Open',
  items: 'items',
  item: 'item',
  releases: 'releases',
  activeDays: 'Active days',
  entries: 'Activity entries',
  trackedTime: 'Tracked time',
  averagePerDay: 'Average per active day',
  averageGap: 'Average gap',
  longestStreak: 'Longest streak',
  mostActiveWeekday: 'Most active weekday',
  previousPage: 'Previous page',
  nextPage: 'Next page',
  page: 'Page',
  clear: 'Clear',
};

const DEFAULT_MEDIA_TYPES = [
  { value: 'tv', label: 'TV Show' },
  { value: 'movie', label: 'Movie' },
  { value: 'anime', label: 'Anime' },
  { value: 'game', label: 'Game' },
  { value: 'music', label: 'Music' },
  { value: 'book', label: 'Book' },
  { value: 'manga', label: 'Manga' },
  { value: 'comic', label: 'Comic' },
  { value: 'podcast', label: 'Podcast' },
  { value: 'video', label: 'Video' },
  { value: 'boardgame', label: 'Board Game' },
];

function mergeLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function mergePalette(palette) {
  return {
    ...DEFAULT_PALETTE,
    ...(palette || {}),
    mediaCard: { ...DEFAULT_PALETTE.mediaCard, ...(palette?.mediaCard || {}) },
  };
}

function buttonPalette(palette) {
  return {
    radius: palette.radiusSmall,
    primary: {
      background: palette.accentStrong,
      pressed: palette.accentStrong,
      hovered: palette.accent,
      text: palette.accentContrast,
      border: 'transparent',
    },
    surface: {
      background: palette.surfaceStrong,
      pressed: palette.surfaceMuted,
      hovered: palette.surfaceMuted,
      text: palette.text,
      border: palette.border,
    },
    'ghost-danger': {
      background: 'transparent',
      pressed: palette.danger,
      hovered: palette.danger,
      text: palette.danger,
      border: 'transparent',
    },
    focusStyle: {},
  };
}

function chipPalette(palette) {
  return {
    indigo: {
      color: palette.accentContrast,
      backgroundColor: palette.accentStrong,
    },
    outline: {
      color: palette.textSecondary,
      borderColor: palette.border,
      borderWidth: 1,
    },
  };
}

function dateTimePalette(palette) {
  return {
    text: palette.text,
    textSecondary: palette.textSecondary,
    textMuted: palette.textMuted,
    surface: palette.surface,
    surfaceStrong: palette.surfaceStrong,
    surfaceMuted: palette.surfaceMuted,
    border: palette.border,
    accent: palette.accent,
    accentContrast: palette.accentContrast,
    link: palette.link,
    danger: palette.danger,
    radius: palette.radius,
    radiusSmall: palette.radiusSmall,
    fontSize: 14,
    smallFontSize: 12,
  };
}

function mediaTypeLabel(options, value) {
  const match = (options || []).find(item => item.value === value);
  return match ? match.label : value;
}

function minutesFromRuntime(value) {
  if (typeof value === 'number') return value;
  const match = /^(?:(\d+)h)?\s*(?:(\d+)min)?$/.exec(String(value || '').trim());
  if (!match) return 0;
  return (Number(match[1]) || 0) * 60 + (Number(match[2]) || 0);
}

function durationLabel(minutes) {
  if (!minutes) return '';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest}min`;
  return rest ? `${hours}h ${rest}min` : `${hours}h`;
}

const SQUARE_TYPES = new Set(['music', 'podcast']);

// The compact poster card the web feed renders for each entry. Activity, edit
// and delete reveal as the card's own action buttons, like the web hover row.
function cardModel(entry, copy, webActions) {
  const parts = [];
  if (entry.verb) parts.push({ text: entry.verb, link: true });
  if (entry.when) parts.push({ text: `${parts.length ? ' ' : ''}${entry.when}`, muted: true });
  const items = [];
  if (webActions) {
    // The web card's overlay: Edit tracking, Add to custom lists, View your
    // activity history. Delete stays in the edit and activity dialogs.
    if (entry.canEdit) items.push({ key: 'edit', title: copy.editTracking, icon: actionIcons.edit, glyph: 'E', tone: 'indigo' });
    if (entry.item) items.push({ key: 'lists', title: copy.addToLists, icon: actionIcons.listAdd, glyph: 'L', tone: 'emerald' });
    if (entry.canViewActivity !== false) items.push({ key: 'activity', title: copy.viewYourActivity, icon: actionIcons.history, glyph: 'H', tone: 'amber' });
  } else {
    if (entry.canViewActivity !== false) items.push({ key: 'activity', title: copy.viewActivity, icon: actionIcons.history, glyph: 'H', tone: 'amber' });
    if (entry.canEdit) items.push({ key: 'edit', title: copy.edit, icon: actionIcons.edit, glyph: 'E', tone: 'indigo' });
    if (entry.canDelete) items.push({ key: 'delete', title: copy.delete, icon: actionIcons.trash, glyph: 'D', tone: 'rose' });
  }
  return {
    mediaType: entry.mediaType,
    shape: entry.mediaType === 'video' ? 'landscape' : SQUARE_TYPES.has(entry.mediaType) ? 'square' : 'poster',
    video: entry.mediaType === 'video',
    href: entry.href || '',
    image: entry.image || { src: null, fallback: '', source: 'primary' },
    title: entry.title,
    altTitle: entry.altTitle || null,
    statusChip: entry.status ? { kind: 'status-native', status: entry.status, label: entry.status } : null,
    cornerChips: entry.musicGrouped
      ? [{ kind: 'runtime-top', text: `${entry.playCount} ${entry.playCount === 1 ? 'play' : 'plays'}` }]
      : entry.runtime ? [{ kind: 'runtime-top', text: entry.runtime }] : [],
    titleLinks: [],
    progressBar: null,
    scoreText: entry.score == null ? null : String(entry.score),
    matched: entry.subtitle ? { text: entry.subtitle, title: entry.subtitle } : null,
    lines: entry.musicGrouped
      ? [{ join: 'plain', clamp: true, parts: entry.subtitle ? [{ text: entry.subtitle }] : [] }]
      : parts.length ? [{ join: 'plain', parts }] : [],
    actions: items.length ? { items } : null,
  };
}

export function HistoryDaySummary({ day, mode = 'activity', labels, palette }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const count = day.entryCount ?? day.entries?.length ?? 0;
  let text;
  if (mode === 'release') {
    text = `${day.releaseCount ?? count} ${day.releaseCount === 1 ? copy.releaseOne : copy.releases}`;
  } else {
    const noun = count === 1 ? copy.item : copy.items;
    text = `${count} ${noun}${day.runtimeLabel ? ` · ${day.runtimeLabel}` : ''}`;
  }
  return <Text accessibilityLabel={text} style={[styles.daySummary, { color: colors.textMuted }]}>{text}</Text>;
}

export function HistoryEntryCard({
  entry,
  labels,
  palette,
  width,
  onOpen,
  onOpenActivity,
  onEdit,
  onDelete,
  onAddToList,
  webActions = false,
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  function act(action) {
    runEntryAction(action, entry, { onOpenActivity, onEdit, onDelete, onAddToList });
  }
  return <MediaCard
    model={cardModel(entry, copy, webActions)}
    labels={copy}
    palette={colors.mediaCard}
    width={width}
    onOpen={onOpen && !entry.unlinked ? () => onOpen(entry) : undefined}
    onAction={act}
    renderActionIcon={action => (action.icon
      ? <Icon spec={action.icon} color={colors.accentContrast} size={16} /> : null)} />;
}

// Keeps only the entries near the screen mounted. Each History entry carries its
// own system menu and artwork, so a long day that keeps every one it has shown
// makes scrolling uneven. `watchDay` is the screen's proximity watcher.
function RecycledRows({ entries, watchKey, watchDay, itemWidth, gap = 0, style, children }) {
  const [width, setWidth] = useState(0);
  const perRow = itemsPerRow(width, itemWidth, gap);
  return <View style={gap ? { gap } : null} onLayout={event => setWidth(event.nativeEvent.layout.width)}>
    {recycledBlocks(entries, perRow).map((block, index) => <RecycledBlock key={`${perRow}:${index}`}
      watchKey={`${watchKey}:${index}`} watchDay={watchDay} signature={blockSignature(block)} style={style}>
      {() => children(block)}
    </RecycledBlock>)}
  </View>;
}

function RecycledBlock({ watchKey, watchDay, signature, style, children }) {
  const [level, setLevel] = useState(null);
  // State, not a ref: the screen can report "far" before the height is known.
  const [measured, setMeasured] = useState(null);
  const stop = useRef(null);
  // React calls this with null on unmount, which also stops the watch.
  const ref = useCallback(node => {
    stop.current?.();
    stop.current = node ? watchDay(watchKey, node, setLevel) || null : null;
  }, [watchDay, watchKey]);
  const collapsed = blockCollapsed(level, measured, signature);
  return <View ref={ref} collapsable={false}
    style={collapsed ? { height: measured.height } : style}
    onLayout={event => {
      const { width, height } = event.nativeEvent.layout;
      // A new width (folding a Duo) makes the blank space the wrong size, so draw it again.
      if (collapsed) {
        if (width !== measured.width) setMeasured(null);
      } else setMeasured({ signature, width, height });
    }}>
    {collapsed ? null : children()}
  </View>;
}

// The list layout: one row per entry, each carrying its own date.
// The last measured list width: later lists start at the right size.
let knownListWidth = 0;

function DayList({ entries, labels, palette, onOpen, onOpenActivity, onEdit, onDelete, onAddToList, webActions, recycle, footer }) {
  // The press-and-hold menu sizes its child to the content, so each row is told the list's width.
  const [width, setWidth] = useState(knownListWidth);
  const rows = block => block.map(entry => <HistoryRow key={entry.key} entry={entry} dateLabel={entry.dateLine} width={width}
    palette={palette}
    actions={cardModel(entry, labels, webActions).actions} onOpen={onOpen}
    onAction={action => runEntryAction(action, entry, { onOpenActivity, onEdit, onDelete, onAddToList })} />);
  return <View onLayout={event => {
    knownListWidth = event.nativeEvent.layout.width;
    setWidth(knownListWidth);
  }}>
    {/* No rows before the width is known, so none draws once and then reflows. */}
    {!width ? null : recycle ? <RecycledRows entries={entries} {...recycle}>{rows}</RecycledRows> : rows(entries)}
    {/* "Load more" starts watching only once the rows are above it. Before that it sits
        at the top of an empty list and would fetch the whole day at once. */}
    {width ? footer : null}
  </View>;
}

function runEntryAction(action, entry, { onOpenActivity, onEdit, onDelete, onAddToList }) {
  if (action.key === 'lists') onAddToList?.(entry);
  else if (action.key === 'activity') onOpenActivity?.(entry);
  else if (action.key === 'edit') onEdit?.(entry);
  else if (action.key === 'delete') onDelete?.(entry);
}

function DayGrid({ entries, layout, recycle, ...cardProps }) {
  if (!entries.length) return null;
  const style = [styles.grid, { gap: layout.gap }];
  const cards = block => block.map(entry => <HistoryEntryCard key={entry.key} entry={entry} width={layout.width} {...cardProps} />);
  return recycle ? <RecycledRows entries={entries} {...recycle} itemWidth={layout.width} gap={layout.gap} style={style}>
    {cards}
  </RecycledRows> : <View style={style}>{cards(entries)}</View>;
}

// A waiting day loads itself once the platform reports it on or near the
// screen. `watchDay(key, node, onChange)` is the same contract Home uses for
// its rows (frontend/ui/homeRowWatcher.web.js, expo homeRowWatcherCore):
// it calls `onChange('visible' | 'near' | 'far')` and returns a stop function.
// One automatic request per day; a failed day keeps its Retry button.
function useWaitingDayRef(day, watchDay, onLoadDay) {
  const latest = useRef({ day, onLoadDay });
  latest.current = { day, onLoadDay };
  const stop = useRef(null);
  const requested = useRef(false);
  // A day that has loaded and later waits again (a new filter on the same
  // month) may load itself again.
  if (!day.lazy) requested.current = false;
  const key = day.key;
  const ref = useCallback(node => {
    if (stop.current) {
      stop.current();
      stop.current = null;
    }
    if (!node || typeof watchDay !== 'function') return;
    stop.current = watchDay(key, node, level => {
      if (level === 'far' || requested.current) return;
      const current = latest.current.day;
      if (!current?.lazy || current.loading || current.error) return;
      requested.current = true;
      latest.current.onLoadDay?.(current);
    }) || null;
  }, [watchDay, key]);
  useEffect(() => () => {
    if (stop.current) stop.current();
    stop.current = null;
  }, []);
  return ref;
}

// The rest of a day past the per-page cap. Where the platform can report what is
// near the screen it loads itself, like a waiting day, and the button appears
// only if that load brought nothing. Without a watcher the button is the way.
function MoreOfDay({ day, copy, colors, watchDay, onLoadMore }) {
  const count = day.entries?.length ?? 0;
  const latest = useRef({ day, onLoadMore });
  latest.current = { day, onLoadMore };
  const stop = useRef(null);
  const [askedAt, setAskedAt] = useState(-1);
  const asked = useRef(-1);
  const auto = typeof watchDay === 'function';
  const failed = askedAt === count && !day.loadingMore;
  // `count` is a dependency so the next page watches afresh once this one lands.
  const ref = useCallback(node => {
    stop.current?.();
    stop.current = null;
    if (!node || !auto) return;
    stop.current = watchDay(`${latest.current.day.key}:more`, node, level => {
      if (level === 'far' || asked.current === count || latest.current.day.loadingMore) return;
      asked.current = count;
      setAskedAt(count);
      latest.current.onLoadMore?.(latest.current.day);
    }) || null;
  }, [watchDay, auto, count]);
  useEffect(() => () => stop.current?.(), []);
  return <View ref={ref} collapsable={false} style={styles.loadMore}>
    {auto && !failed
      ? <ActivityIndicator size="small" color={colors.textMuted} accessibilityLabel={copy.loadingDay} />
      : <Button label={day.remaining ? `${copy.loadMore} (${day.remaining})` : copy.loadMore}
        size="sm" tone="surface" palette={buttonPalette(colors)} disabled={day.loadingMore}
        busy={day.loadingMore} onPress={() => onLoadMore?.(day)} />}
  </View>;
}

// The last measured day width: later days size their cards right at once.
let knownDayWidth = 0;

export function HistoryDayGroup({
  day,
  mode = 'activity',
  labels,
  palette,
  onOpenEntry,
  onOpenActivity,
  onEditEntry,
  onDeleteEntry,
  onAddToList,
  webActions = false,
  onLoadMore,
  onLoadDay,
  onRetryDay,
  watchDay,
  recycleRows = false,
  display = 'grid',
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const entries = day.entries || [];
  const asList = display === 'list';
  const waitingRef = useWaitingDayRef(day, watchDay, onLoadDay);
  const { width: viewportWidth } = useWindowDimensions();
  // Cards are sized to the day's own width: a side rail or sidebar takes part
  // of the screen, and cards sized to the whole screen wrap one short.
  const [dayWidth, setDayWidth] = useState(knownDayWidth);
  const onDayLayout = event => {
    knownDayWidth = event.nativeEvent.layout.width;
    setDayWidth(knownDayWidth);
  };
  const available = dayWidth || viewportWidth - 32;
  const layout = libraryGridLayout(viewportWidth, 'compact', available);
  const gridProps = {
    labels: copy, palette: colors, layout, onOpen: onOpenEntry, onOpenActivity,
    onEdit: onEditEntry, onDelete: onDeleteEntry, onAddToList, webActions,
  };
  const recycle = section => (recycleRows && watchDay ? { watchDay, watchKey: `${day.key}:${section}` } : undefined);
  const more = day.hasMore ? <MoreOfDay day={day} copy={copy} colors={colors} watchDay={watchDay}
    onLoadMore={onLoadMore} /> : null;
  // The list reads as one run of rows, so it has no day headings.
  return <View style={asList ? styles.listDay : styles.dayGroup} onLayout={onDayLayout}>
    {asList ? null : <View style={[styles.dayHeader, { borderBottomColor: colors.border }]}>
      <View style={styles.dayDate}>
        {day.weekday ? <Text style={[styles.weekday, { color: colors.text }]}>{day.weekday}</Text> : null}
        <Text style={[styles.dateLabel, { color: colors.text }, !day.weekday && styles.dateLabelOnly]}>{day.dateLabel}</Text>
      </View>
      <HistoryDaySummary day={day} mode={mode} labels={copy} palette={colors} />
    </View>}
    {day.lazy ? <View ref={waitingRef} style={[styles.lazyDay, { borderColor: colors.border }]}>
      {day.error ? <>
        <Text style={[styles.lazyText, { color: colors.danger }]}>{copy.loadDayError}</Text>
        <Button label={copy.retryDay} size="sm" tone="surface" palette={buttonPalette(colors)}
          onPress={() => onRetryDay?.(day)} />
      </> : <>
        {day.loading ? <Text accessibilityLiveRegion="polite" style={[styles.lazyText, { color: colors.textMuted }]}>
          {copy.loadingDay}
        </Text> : null}
        <Button label={copy.loadDay} size="sm" tone="surface" palette={buttonPalette(colors)}
          disabled={day.loading} busy={day.loading} onPress={() => onLoadDay?.(day)} />
      </>}
    </View> : <>
      {asList ? <DayList entries={entries} {...gridProps} recycle={recycle('list')} footer={more} /> : <>
        <DayGrid entries={entries.filter(entry => !SQUARE_TYPES.has(entry.mediaType) && entry.mediaType !== 'video')}
          {...gridProps} recycle={recycle('posters')} />
        <DayGrid entries={entries.filter(entry => SQUARE_TYPES.has(entry.mediaType))} {...gridProps}
          recycle={recycle('squares')} />
        <DayGrid entries={entries.filter(entry => entry.mediaType === 'video')} {...gridProps}
          layout={libraryGridLayout(viewportWidth, 'comfortable', available)} recycle={recycle('videos')} />
      </>}
      {asList ? null : more}
    </>}
  </View>;
}

export function HistoryActivitySummary({ stats, labels, palette }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  if (!stats?.length) return null;
  return <View style={[styles.summary, { borderColor: colors.border, backgroundColor: colors.surface }]}>
    {stats.map(stat => <View key={stat.label} style={styles.summaryItem}>
      <Text style={[styles.summaryValue, { color: colors.text }]}>{stat.value}</Text>
      <Text style={[styles.summaryLabel, { color: colors.textMuted }]}>{stat.label}</Text>
    </View>)}
  </View>;
}

function filterList(filters, key, legacyKey) {
  if (Array.isArray(filters[key])) return [...filters[key]];
  if (Array.isArray(filters[legacyKey])) return [...filters[legacyKey]];
  const legacy = filters[legacyKey];
  return legacy ? [legacy] : [];
}

export function HistoryFilterPanel({
  filters = {},
  options = {},
  labels,
  palette,
  onApply,
  onClear,
  onCancel,
  onSaveView,
  layout,
  renderSelectPicker,
  renderMultiSelectPicker,
  renderMonthYear,
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const [state, setState] = useState(() => ({
    from: filters.from || '',
    to: filters.to || '',
    mediaTypes: [...(filters.mediaTypes || [])],
    genres: filterList(filters, 'genres', 'genre'),
    impliedGenres: filterList(filters, 'impliedGenres', 'impliedGenre'),
    genreAny: [...(filters.genreAny || [])],
    mode: filters.mode || 'activity',
    ...(layout ? { layout } : {}),
  }));
  const [openDate, setOpenDate] = useState(null);
  const [genreMenu, setGenreMenu] = useState(null);
  const [naming, setNaming] = useState(false);
  const [viewName, setViewName] = useState('');
  const mediaTypes = options.mediaTypes?.length ? options.mediaTypes : DEFAULT_MEDIA_TYPES;
  const actions = buttonPalette(colors);

  function change(name, value) {
    setState(current => ({ ...current, [name]: value }));
  }

  function selectRow({ name, label, icon, choices, multiple = false }) {
    const value = state[name];
    const summary = multiple && value.length > 1 ? `${value.length} selected` : undefined;
    const pickerOptions = multiple ? [{ value: '', label: copy.allTypes }, ...choices] : choices;
    const pickerValue = multiple && !value.length ? [''] : value;
    const renderPicker = !multiple ? renderSelectPicker : renderMultiSelectPicker && (props =>
      renderMultiSelectPicker({ ...props, summary: summary || choices.find(option => option.value === value[0])?.label || copy.allTypes,
        selected: new Set(pickerValue),
        onToggle: choice => setState(current => ({
          ...current, [name]: choice ? toggleDropdownSelection(current[name], choice) : [],
        })),
      }));
    return <GroupedSelectRow label={label} icon={icon} name={name} palette={colors}
      value={pickerValue} options={pickerOptions} multiple={multiple} displayValue={summary} iconChevron
      renderPicker={renderPicker}
      onChange={({ target }) => change(name, multiple
        ? (value.length && target.value.includes('') ? [] : target.value.filter(Boolean))
        : target.value)} />;
  }

  const legacyGenres = options.genres || [];
  const legacyImplied = options.impliedGenres || [];
  const groups = options.genreGroups
    ? mediaTypes.filter(type => options.genreGroups[type.value]?.length).map(type => ({
      key: type.value, label: type.value === 'game' ? copy.videoGames : type.label,
      names: options.genreGroups[type.value],
    }))
    : [{ key: 'all', label: copy.allMedia, names: [...new Set([...legacyGenres, ...legacyImplied])] }].filter(group => group.names.length);
  const selectedGenres = new Set([...state.genreAny, ...state.genres, ...state.impliedGenres].map(name => name.toLowerCase()));
  const currentGroup = groups.find(group => group.key === genreMenu);
  const genreSummary = selectedGenres.size ? `${selectedGenres.size} selected` : copy.allGenres;
  const hasNativeGenreMenu = Boolean(renderMultiSelectPicker && groups.length);

  function clearGenreGroup(group) {
    const names = new Set(group.names.map(name => name.toLowerCase()));
    const remaining = values => values.filter(name => !names.has(name.toLowerCase()));
    setState(current => ({
      ...current,
      genreAny: remaining(current.genreAny),
      genres: remaining(current.genres),
      impliedGenres: remaining(current.impliedGenres),
    }));
  }

  function toggleGenre(name) {
    const key = name.toLowerCase();
    if (options.genreGroups) {
      setState(current => {
        const selected = new Map([...current.genres, ...current.impliedGenres, ...current.genreAny]
          .map(value => [value.toLowerCase(), value]));
        if (selected.has(key)) selected.delete(key);
        else selected.set(key, name);
        return { ...current, genreAny: [...selected.values()], genres: [], impliedGenres: [] };
      });
      return;
    }
    if (selectedGenres.has(key)) {
      setState(current => ({
        ...current,
        genreAny: current.genreAny.filter(value => value.toLowerCase() !== key),
        genres: current.genres.filter(value => value.toLowerCase() !== key),
        impliedGenres: current.impliedGenres.filter(value => value.toLowerCase() !== key),
      }));
      return;
    }
    // Older servers expose flat lists and only recognize the individual filter keys.
    const field = legacyGenres.includes(name) ? 'genres' : 'impliedGenres';
    setState(current => ({ ...current, [field]: toggleDropdownSelection(current[field], name) }));
  }

  return <View style={styles.filterPanel}>
    <RowGroup variant="inset" palette={colors}>
      {layout ? selectRow({ name: 'layout', label: copy.layout, icon: actionIcons.grid,
        choices: [{ value: 'grid', label: copy.layoutGrid }, { value: 'list', label: copy.layoutList }] }) : null}
      {selectRow({ name: 'mediaTypes', label: copy.mediaType, icon: actionIcons.funnel,
        choices: mediaTypes, multiple: true })}
      {selectRow({ name: 'mode', label: copy.viewMode, icon: actionIcons.list,
        choices: [{ value: 'activity', label: copy.activity }, { value: 'release', label: copy.release }] })}
      <GroupedRow label={copy.genre} icon={actionIcons.tag} palette={colors}
        value={hasNativeGenreMenu ? undefined : genreSummary} chevron={!hasNativeGenreMenu && Boolean(groups.length)}
        accessibilityLabel={`${copy.genre}: ${genreSummary}`}
        onPress={!hasNativeGenreMenu && groups.length ? () => setGenreMenu(groups.length === 1 ? groups[0].key : 'groups') : undefined}>
        {hasNativeGenreMenu ? renderMultiSelectPicker({
          summary: genreSummary, selected: selectedGenres, palette: colors,
          groups: groups.map(group => ({ ...group,
            options: group.names.map(name => ({ value: name.toLowerCase(), label: name })),
            reset: { label: copy.noGenresSelected, onPress: () => clearGenreGroup(group) },
          })),
          onToggle: (_, name) => toggleGenre(name),
        }) : null}
      </GroupedRow>
    </RowGroup>
    {genreMenu ? <DialogShell title={currentGroup?.label || copy.genre} colors={colors}
      closeLabel={copy.close} onClose={() => setGenreMenu(null)}>
      {currentGroup && groups.length > 1 ? <>
        <DropdownItem label={copy.back} icon={<Icon spec={actionIcons.chevronLeft} color={colors.textMuted} size={16} />}
          detail={currentGroup.label} palette={colors} onPress={() => setGenreMenu('groups')} />
        <DropdownSeparator palette={colors} />
      </> : null}
      <ScrollView style={[styles.dialogScroll, styles.genreMenu]} keyboardShouldPersistTaps="handled">
        {currentGroup ? <>
          <DropdownItem label={copy.noGenresSelected} accessibilityRole="checkbox" palette={colors}
            checked={!currentGroup.names.some(name => selectedGenres.has(name.toLowerCase()))}
            onPress={() => clearGenreGroup(currentGroup)} />
          {currentGroup.names.map(name => <DropdownItem key={name} label={name} accessibilityRole="checkbox"
            checked={selectedGenres.has(name.toLowerCase())} palette={colors} onPress={() => toggleGenre(name)} />)}
        </>
          : groups.map(group => <DropdownItem key={group.key} label={group.label} chevron palette={colors}
            onPress={() => setGenreMenu(group.key)} />)}
      </ScrollView>
      <DropdownSeparator palette={colors} />
      <DropdownItem label={copy.close} palette={colors} onPress={() => setGenreMenu(null)} />
    </DialogShell> : null}
    <RowGroup variant="inset" title={copy.dateRange} palette={colors}>
      {['from', 'to'].map(name => <TrackDateRow key={name} label={copy[name]} icon={actionIcons.calendar}
        value={state[name]} palette={colors} mode={openDate === name ? 'date' : null}
        onModeChange={mode => setOpenDate(mode ? name : null)} onChange={value => change(name, value)}
        renderMonthYear={renderMonthYear} />)}
    </RowGroup>
    <RowGroup variant="inset" palette={colors}>
      {onSaveView ? <GroupedRow label={copy.saveView} icon={actionIcons.bookmarkPlus} tone="accent" palette={colors}
        onPress={() => setNaming(current => !current)} /> : null}
      {naming && onSaveView ? <GroupedTextRow label={copy.saveViewName} value={viewName}
        onChangeText={value => setViewName(value.slice(0, 100))} palette={colors} /> : null}
      <GroupedRow label={copy.clearFilters} icon={actionIcons.x} palette={colors} onPress={onClear} />
    </RowGroup>
    {naming && onSaveView ? <FilterButton label={copy.save} width="full" palette={actions}
      disabled={!viewName.trim()}
      onPress={() => {
        onSaveView(state, viewName.trim());
        setNaming(false);
        setViewName('');
      }} /> : null}
    <View style={styles.filterActions}>
      <View style={styles.filterAction}><FilterButton label={copy.cancel} tone="ghost" size="lg" width="full"
        palette={{ ...actions, ghost: {
          background: 'transparent', pressed: colors.surfaceStrong, hovered: colors.surfaceStrong,
          text: colors.textSecondary, border: colors.border,
        } }} onPress={onCancel} /></View>
      <View style={styles.filterAction}><FilterButton label={copy.apply} size="lg" width="full"
        palette={actions} onPress={() => onApply?.(state)} /></View>
    </View>
  </View>;
}

export function HistoryState({ kind = 'empty', labels, palette, onRetry, onPress }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const content = {
    loading: { glyph: '◷', title: copy.loading, copy: '' },
    empty: { glyph: '◷', title: copy.noHistory, copy: copy.noHistoryCopy },
    error: { glyph: '!', title: copy.loadError, copy: '' },
  }[kind] || { glyph: '◷', title: copy.noHistory, copy: copy.noHistoryCopy };
  const retry = kind === 'error' ? onRetry : onPress;
  return <View style={[styles.state, { backgroundColor: colors.surface }]}>
    <View style={[styles.stateGlyph, { backgroundColor: colors.surfaceStrong }]}>
      <Text style={[styles.stateGlyphText, { color: colors.textMuted }]}>{content.glyph}</Text>
    </View>
    <Text style={[styles.stateTitle, { color: colors.text }]}>{content.title}</Text>
    {content.copy ? <Text style={[styles.stateCopy, { color: colors.textMuted }]}>{content.copy}</Text> : null}
    {retry ? <View style={styles.stateAction}>
      <Button label={kind === 'error' ? copy.retry : copy.open} size="sm" tone="surface"
        palette={buttonPalette(colors)} onPress={retry} />
    </View> : null}
  </View>;
}

function DialogShell({ title, closeLabel, onClose, colors, sheet = false, visible = true, onDismiss, children }) {
  return <Modal visible={visible} transparent animationType={sheet ? 'slide' : 'fade'}
    onRequestClose={onClose} onDismiss={onDismiss}>
    <View style={[styles.dialogBackdrop, sheet && styles.sheetBackdrop]}>
      <View accessibilityViewIsModal role="dialog" accessibilityLabel={title}
        style={[styles.dialog, { backgroundColor: colors.surface, borderColor: colors.border }, sheet && styles.sheet]}>
        <View style={styles.dialogHeader}>
          <Title color={colors.text} style={styles.dialogTitle}>{title}</Title>
          <ModalCloseButton accessibilityRole="button" accessibilityLabel={closeLabel} onPress={onClose}
            style={styles.dialogClose}>
            <Icon spec={actionIcons.x} size={18} color={colors.textMuted} />
          </ModalCloseButton>
        </View>
        {children}
      </View>
    </View>
  </Modal>;
}

function ratingPalette(palette) {
  return {
    lit: palette.warning,
    unlit: palette.surfaceMuted,
    muted: palette.textMuted,
    text: palette.text,
    textSecondary: palette.textSecondary,
    surface: palette.surface,
    border: palette.border,
    focusStyle: {},
  };
}

function ScoreStars({ entry, copy, colors, onSelect }) {
  const value = entry.score === null || entry.score === undefined || entry.score === '' ? null : Number(entry.score);
  return <View style={styles.scoreBlock}>
    <Text style={[styles.dialogLabel, { color: colors.textMuted }]}>{copy.score}</Text>
    <RatingStars scaleMax={10} value={value} label={copy.rate}
      palette={ratingPalette(colors)}
      renderStar={lit => <Text style={[styles.scoreStar, { color: lit ? colors.warning : colors.surfaceMuted }]}>★</Text>}
      onSelect={onSelect} />
  </View>;
}

export function HistoryActivityCalendar({ sessions, activityIntensity, selectedDay, onSelectDay, palette }) {
  const dates = sessions.map(session => session.date).filter(Boolean);
  return <View>
    <Text style={{ color: palette.text }}>Select a day to view its activity.</Text>
    <DateTimePicker inline value={selectedDay} initialViewDate={sessions[0]?.date}
      markerDays={dates} selectableDays={dates} activityIntensity={activityIntensity}
      palette={palette} onChange={onSelectDay} />
    {selectedDay ? sessions.filter(session => session.date === selectedDay).map((session, index) =>
      <Text key={session.key || index} style={{ color: palette.text }}>
        {[session.when, session.label, session.runtime].filter(Boolean).join(' · ')}
      </Text>) : null}
  </View>;
}

export function HistoryActivityDialog({
  entry,
  labels,
  palette,
  onClose,
  onEdit,
  onDelete,
  onSelectScore,
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const [selectedDay, setSelectedDay] = useState('');
  useEffect(() => { setSelectedDay(''); }, [entry?.key]);
  if (!entry) return null;
  const sessions = entry.sessions?.length
    ? entry.sessions
    : [{ date: entry.date, when: entry.when, runtime: entry.runtime, note: entry.note, score: entry.score }];
  const markerDays = sessions.map(session => session.date).filter(Boolean);
  const visible = selectedDay ? sessions.filter(session => session.date === selectedDay) : sessions;
  const totalMinutes = sessions.reduce((sum, session) => sum + minutesFromRuntime(session.runtimeMinutes ?? session.runtime), 0);
  // Activity sessions are supplied newest first.
  const firstSession = sessions[sessions.length - 1];
  const lastSession = sessions[0];
  const stats = [
    { label: copy.sessions, value: String(sessions.length) },
    { label: copy.trackedTime, value: durationLabel(totalMinutes) || 'None' },
    { label: copy.firstSession, value: firstSession?.when || firstSession?.date || 'None' },
    { label: copy.lastSession, value: lastSession?.when || lastSession?.date || 'None' },
    { label: copy.averageSession, value: durationLabel(Math.round(totalMinutes / Math.max(sessions.length, 1))) || 'None' },
  ];
  return <DialogShell title={copy.activityHistory} closeLabel={copy.close} onClose={onClose} colors={colors}>
    <ScrollView contentContainerStyle={styles.dialogBody} style={styles.dialogScroll}>
      <View style={styles.dialogItem}>
        <Text style={[styles.dialogItemTitle, { color: colors.text }]}>{entry.title}</Text>
        <Text style={[styles.dialogItemCopy, { color: colors.textMuted }]}>
          {[entry.subtitle, entry.verb, entry.runtime].filter(Boolean).join(' · ')}
        </Text>
      </View>
      <HistoryActivitySummary stats={stats} labels={copy} palette={colors} />
      {entry.canEdit ? <ScoreStars entry={entry} copy={copy} colors={colors} onSelect={onSelectScore} /> : null}
      <View>
        <Text style={[styles.dialogLabel, { color: colors.textMuted }]}>{copy.jumpToDay}</Text>
        <View style={styles.dayPickerRow}>
          <View style={styles.dayPickerField}>
            <DateTimePicker value={selectedDay} trackTime={false} markerDays={markerDays}
              activityIntensity={entry.activityIntensity}
              selectableDays={markerDays}
              labels={{ field: copy.jumpToDay }} palette={dateTimePalette(colors)}
              onChange={next => setSelectedDay(next || '')} />
          </View>
          {selectedDay ? <Button label={copy.clearDay} size="sm" tone="surface"
            palette={buttonPalette(colors)} onPress={() => setSelectedDay('')} /> : null}
        </View>
      </View>
      <View style={styles.sessionList}>
        {visible.length ? visible.map((session, index) => <View key={session.key || `${session.date}-${index}`}
          style={[styles.sessionRow, { borderColor: colors.border }]}>
          <View style={styles.sessionText}>
            <Text style={[styles.sessionWhen, { color: colors.text }]}>{session.when || session.date}</Text>
            <Text style={[styles.sessionMeta, { color: colors.textMuted }]}>
              {[session.label, session.runtime].filter(Boolean).join(' · ') || copy.sessions}
            </Text>
            {session.note ? <Text style={[styles.sessionNote, { color: colors.textSecondary }]}>{session.note}</Text> : null}
          </View>
          {session.score !== null && session.score !== undefined
            ? <Text style={[styles.sessionScore, { color: colors.warning }]}>★ {session.score}</Text>
            : null}
        </View>) : <Text style={[styles.dialogEmpty, { color: colors.textMuted }]}>{copy.noSessions}</Text>}
      </View>
      {entry.canEdit || entry.canDelete ? <View style={styles.dialogActions}>
        {entry.canDelete ? <Button label={copy.delete} size="sm" tone="ghost-danger"
          palette={buttonPalette(colors)} onPress={() => onDelete?.(entry)} /> : null}
        {entry.canEdit ? <Button label={copy.edit} size="sm" tone="surface"
          palette={buttonPalette(colors)} onPress={() => onEdit?.(entry)} /> : null}
        <View style={styles.dialogSpacer} />
        <Button label={copy.close} size="sm" palette={buttonPalette(colors)} onPress={onClose} />
      </View> : null}
    </ScrollView>
  </DialogShell>;
}

const EDIT_STATUSES = ['Completed', 'In progress', 'Paused', 'Planning', 'Dropped'];

export function HistoryEditDialog({ entry, labels, palette, onClose, onSave, onDelete }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const [value, setValue] = useState('');
  const [score, setScore] = useState(null);
  const [status, setStatus] = useState('');
  useEffect(() => {
    setValue(entry?.whenValue || '');
    setScore(entry?.score === null || entry?.score === undefined || entry?.score === '' ? null : Number(entry.score));
    setStatus(entry?.status || '');
  }, [entry?.key]);
  if (!entry) return null;
  const hasField = name => !entry.editFields || entry.editFields.includes(name);
  return <DialogShell title={copy.editHistory} closeLabel={copy.close} onClose={onClose} colors={colors}>
    <ScrollView contentContainerStyle={styles.dialogBody} style={styles.dialogScroll}>
      <View style={styles.dialogItem}>
        <Text style={[styles.dialogItemTitle, { color: colors.text }]}>{entry.title}</Text>
        <Text style={[styles.dialogItemCopy, { color: colors.textMuted }]}>{copy.editHistoryCopy}</Text>
      </View>
      <View>
        <Text style={[styles.dialogLabel, { color: colors.textMuted }]}>{copy.editDate}</Text>
        <DateTimePicker value={value} trackTime labels={{ field: copy.editDate }}
          palette={dateTimePalette(colors)} onChange={next => setValue(next)} />
      </View>
      {hasField('score') ? <ScoreStars entry={{ ...entry, score }} copy={copy} colors={colors} onSelect={setScore} /> : null}
      {hasField('status') ? <View>
        <Text style={[styles.dialogLabel, { color: colors.textMuted }]}>{copy.status}</Text>
        <View style={styles.chipRow}>
          {EDIT_STATUSES.map(item => <Badge key={item} label={item} size="sm"
            tone={status === item ? 'indigo' : 'outline'} palette={chipPalette(colors)}
            accessibilityLabel={item}
            onPress={() => setStatus(current => current === item ? '' : item)} />)}
        </View>
      </View> : null}
      <View style={styles.dialogActions}>
        {entry.canDelete ? <Button label={copy.delete} size="sm" tone="ghost-danger"
          palette={buttonPalette(colors)} onPress={() => onDelete?.(entry)} /> : null}
        <View style={styles.dialogSpacer} />
        <Button label={copy.cancel} size="sm" tone="surface" palette={buttonPalette(colors)} onPress={onClose} />
        <Button label={copy.save} size="sm" palette={buttonPalette(colors)}
          onPress={() => onSave?.(entry, { value, score, status })} />
      </View>
    </ScrollView>
  </DialogShell>;
}

export function HistoryDeleteDialog({ entry, labels, palette, onClose, onConfirm }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  if (!entry) return null;
  return <DialogShell title={copy.deleteHistory} closeLabel={copy.close} onClose={onClose} colors={colors}>
    <View style={styles.dialogBody}>
      <View style={styles.dialogItem}>
        <Text style={[styles.dialogItemTitle, { color: colors.text }]}>{entry.title}</Text>
        <Text style={[styles.dialogItemCopy, { color: colors.textMuted }]}>{copy.deleteConfirm}</Text>
      </View>
      <View style={styles.dialogActions}>
        <Button label={copy.cancel} size="sm" tone="surface" palette={buttonPalette(colors)} onPress={onClose} />
        <Button label={copy.delete} size="sm" tone="danger-solid" palette={buttonPalette(colors)}
          onPress={() => onConfirm?.(entry)} />
      </View>
    </View>
  </DialogShell>;
}

function MonthButton({ label, icon, trailing = false, disabled, colors, onPress, accessibilityLabel }) {
  const tint = disabled ? colors.textMuted : colors.text;
  const glyph = <Icon spec={icon} color={tint} size={14} />;
  return <Pressable accessibilityRole="button" accessibilityLabel={accessibilityLabel || label}
    accessibilityState={{ disabled: !!disabled }} disabled={disabled} onPress={onPress}
    style={({ pressed, hovered }) => [styles.monthButton, {
      backgroundColor: disabled ? colors.surfaceMuted : pressed || hovered ? colors.surfaceStrong : colors.surface,
    }]}>
    {trailing ? null : glyph}
    <Text style={[styles.monthButtonText, { color: tint }]}>{label}</Text>
    {trailing ? glyph : null}
  </Pressable>;
}

// The round filter button the web pins to the bottom right of History.
export function HistoryFilterFab({ count = 0, label, onPress, palette, style }) {
  const copy = mergeLabels({ filters: label });
  const colors = mergePalette(palette);
  return <Pressable accessibilityRole="button" accessibilityLabel={copy.filters} onPress={onPress}
    style={[styles.fab, { backgroundColor: colors.accentStrong }, style]}>
    <Icon spec={actionIcons.funnel} color={colors.accentContrast} size={20} />
    {count > 0 ? <View style={[styles.fabBadge, { backgroundColor: colors.danger }]}>
      <Text style={[styles.fabBadgeText, { color: colors.accentContrast }]}>{String(count)}</Text>
    </View> : null}
  </Pressable>;
}

export function HistoryFeed({
  model = {},
  labels,
  palette,
  chrome = true,
  onNavigate,
  onLoadMore,
  onLoadDay,
  onOpenEntry,
  onOpenActivity,
  onEditEntry,
  onDeleteEntry,
  onApplyFilters,
  onClearFilters,
  onSaveView,
  onRequestOptions,
  onRetry,
  onRetryDay,
  onRefresh,
  filtersOpen: controlledOpen,
  onFiltersOpenChange,
  webActions = false,
  onAddToList,
  watchDay,
  recycleRows = false,
  display = 'grid',
  layoutChoice = false,
  // The platform draws the filters itself (a presentation sheet), so the feed does not.
  externalFilters = false,
  renderDays,
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const { width: viewportWidth } = useWindowDimensions();
  const [ownOpen, setOwnOpen] = useState(false);
  const filtersOpen = controlledOpen ?? ownOpen;
  const setFiltersOpen = onFiltersOpenChange || setOwnOpen;
  const pendingFilterAction = useRef(null);
  // The web template hides the year jumps below 24rem.
  const showYears = viewportWidth >= 384;
  const mode = model.mode || 'activity';
  const days = model.days || [];
  const nav = model.nav || {};
  const filters = model.filters || {};
  const options = model.options || {};
  const activeCount = filters.activeCount ?? 0;
  // A background refresh shows as a small spinner by the month, not a banner.
  const showRefresh = chrome && model.refreshing && days.length > 0;

  return <View style={styles.feed}>
    {chrome && model.refreshError ? <RefreshNotice state="error" message={copy.refreshFailed}
      labels={{ retry: copy.retryRefresh }} palette={colors} background={colors.surface}
      border={colors.danger} color={colors.text} onRetry={() => onRefresh?.()} /> : null}

    {chrome && nav.monthLabel ? <View style={styles.monthNav}>
      <View style={styles.monthNavSide}>
        {showYears && nav.previousYear ? <MonthButton label={nav.previousYear.label || copy.previousYear}
          icon={actionIcons.chevronsLeft} colors={colors} disabled={nav.previousYear.disabled}
          accessibilityLabel={copy.previousYear}
          onPress={() => onNavigate?.({ kind: 'year', direction: -1, url: nav.previousYear.url })} /> : null}
        {nav.previousMonth ? <MonthButton label={nav.previousMonth.label || copy.previousMonth}
          icon={actionIcons.chevronLeft} colors={colors} disabled={nav.previousMonth.disabled}
          onPress={() => onNavigate?.({ kind: 'month', direction: -1, url: nav.previousMonth.url })} /> : null}
      </View>
      <View style={styles.monthTitle}>
        <Text accessibilityRole="header" numberOfLines={1} style={[styles.monthLabel, { color: colors.text }]}>{nav.monthLabel}</Text>
        {showRefresh ? <ActivityIndicator size="small" color={colors.textMuted} accessibilityLabel={copy.refreshing}
          style={styles.monthSpinner} /> : null}
      </View>
      <View style={styles.monthNavSide}>
        {nav.nextMonth ? <MonthButton label={nav.nextMonth.label || copy.nextMonth} trailing
          icon={actionIcons.chevronRight} colors={colors} disabled={nav.nextMonth.disabled}
          onPress={() => onNavigate?.({ kind: 'month', direction: 1, url: nav.nextMonth.url })} /> : null}
        {showYears && nav.currentMonth ? <MonthButton label={nav.currentMonth.label || copy.currentMonth} trailing
          icon={actionIcons.chevronsRight} colors={colors} disabled={nav.currentMonth.disabled}
          accessibilityLabel={copy.currentMonth}
          onPress={() => onNavigate?.({ kind: 'current', url: nav.currentMonth.url })} /> : null}
      </View>
    </View> : null}

    {chrome && !externalFilters ? <DialogShell title={copy.filterTitle} closeLabel={copy.close} sheet={viewportWidth < 768}
      visible={filtersOpen} onClose={() => setFiltersOpen(false)} colors={colors}
      onDismiss={() => {
        const action = pendingFilterAction.current;
        pendingFilterAction.current = null;
        action?.();
      }}>
      <ScrollView style={styles.dialogScroll} contentContainerStyle={styles.dialogBody}>
        <HistoryFilterPanel filters={filters} options={options} labels={copy}
          palette={colors} layout={layoutChoice ? display : undefined}
          onCancel={() => setFiltersOpen(false)}
          onApply={state => { pendingFilterAction.current = () => onApplyFilters?.(state); setFiltersOpen(false); }}
          onClear={() => { pendingFilterAction.current = onClearFilters; setFiltersOpen(false); }} onSaveView={onSaveView} />
      </ScrollView>
    </DialogShell> : null}

    {chrome && model.summary?.length ? <HistoryActivitySummary stats={model.summary} labels={copy} palette={colors} /> : null}

    {model.error ? <HistoryState kind="error" labels={copy} palette={colors} onRetry={onRetry} /> : null}
    {!model.error && model.loading && !days.length
      ? <HistoryState kind="loading" labels={copy} palette={colors} />
      : null}
    {!model.error && !model.loading && !days.length
      ? <HistoryState kind="empty" labels={copy} palette={colors} onPress={onRetry} />
      : null}

    {days.length ? (renderDays ? renderDays({ days, mode, display, palette: colors }) : <View style={[chrome && nav.monthLabel && display === 'list' && styles.listDaysBelowMonth, display === 'grid' && styles.days]}>{days.map(day => <HistoryDayGroup key={day.key} day={day} mode={mode} labels={copy}
      display={display} palette={colors} onOpenEntry={onOpenEntry} onOpenActivity={onOpenActivity}
      webActions={webActions} onAddToList={onAddToList}
      onEditEntry={onEditEntry} onDeleteEntry={onDeleteEntry} onLoadMore={onLoadMore}
      onLoadDay={onLoadDay} onRetryDay={onRetryDay} watchDay={watchDay} recycleRows={recycleRows} />)}</View>) : null}

    {chrome && model.pagination && model.pagination.pageCount > 1 ? <View style={styles.pagination}>
      <Button label={copy.previousPage} size="sm" tone="surface" palette={buttonPalette(colors)}
        disabled={!model.pagination.previousUrl}
        onPress={() => onNavigate?.({ kind: 'page', direction: -1, url: model.pagination.previousUrl })} />
      {model.pagination.pages?.length
        ? model.pagination.pages.map((page, index) => page
          ? <Button key={page.number} label={String(page.number)} size="sm"
            tone={page.current ? undefined : 'surface'} disabled={page.current}
            accessibilityLabel={`${copy.page} ${page.number}`}
            palette={buttonPalette(colors)}
            onPress={() => onNavigate?.({ kind: 'page', url: page.url })} />
          : <Text key={`gap-${index}`} style={[styles.pageLabel, { color: colors.textMuted }]}>…</Text>)
        : <Text style={[styles.pageLabel, { color: colors.textMuted }]}>
          {`${copy.page} ${model.pagination.page} / ${model.pagination.pageCount}`}
        </Text>}
      <Button label={copy.nextPage} size="sm" tone="surface" palette={buttonPalette(colors)}
        disabled={!model.pagination.nextUrl}
        onPress={() => onNavigate?.({ kind: 'page', direction: 1, url: model.pagination.nextUrl })} />
    </View> : null}
  </View>;
}

const styles = StyleSheet.create({
  feed: { gap: 16 },
  monthNav: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  monthNavSide: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  monthButton: { flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 6, paddingVertical: 6, borderRadius: 6 },
  monthButtonText: { fontSize: 14 },
  monthTitle: { flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8 },
  monthSpinner: { position: 'absolute', right: -6, transform: [{ scale: 0.65 }] },
  monthLabel: { flexShrink: 1, textAlign: 'center', fontSize: 16, fontWeight: '600' },
  fab: { position: 'absolute', right: 24, bottom: 24, width: 56, height: 56, borderRadius: 28, alignItems: 'center', justifyContent: 'center', elevation: 6, shadowColor: 'black', shadowOpacity: 0.3, shadowRadius: 8, shadowOffset: { width: 0, height: 4 } },
  fabBadge: { position: 'absolute', top: -4, right: -4, width: 20, height: 20, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
  fabBadgeText: { fontSize: 12, fontWeight: '700' },
  filterPanel: { gap: 12 },
  genreMenu: { maxHeight: 360 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  filterActions: { flexDirection: 'row', gap: 8, paddingTop: 12, paddingBottom: 8 },
  filterAction: { flex: 1 },
  summary: { flexDirection: 'row', flexWrap: 'wrap', borderWidth: 1, borderRadius: 8, padding: 12, gap: 12 },
  summaryItem: { minWidth: 96, flexGrow: 1 },
  summaryValue: { fontSize: 16, fontWeight: '600' },
  summaryLabel: { fontSize: 11, marginTop: 2 },
  days: { gap: 16 },
  listDaysBelowMonth: { marginTop: -16 },
  dayGroup: { gap: 16 },
  listDay: {},
  dayHeader: { flexDirection: 'row', alignItems: 'flex-end', justifyContent: 'space-between', gap: 12, borderBottomWidth: 1, paddingBottom: 12 },
  dayDate: { flexDirection: 'row', alignItems: 'baseline', gap: 6, flexWrap: 'wrap', flex: 1 },
  weekday: { fontSize: 20, fontWeight: '600' },
  dateLabel: { fontSize: 20 },
  dateLabelOnly: { fontWeight: '600' },
  daySummary: { fontSize: 14 },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
  lazyDay: { borderWidth: 1, borderStyle: 'dashed', borderRadius: 8, alignItems: 'center', gap: 8, paddingVertical: 20 },
  lazyText: { fontSize: 12 },
  loadMore: { alignItems: 'center', paddingTop: 4 },
  state: { borderRadius: 8, alignItems: 'center', paddingVertical: 32, paddingHorizontal: 16, gap: 6 },
  stateGlyph: { width: 48, height: 48, borderRadius: 24, alignItems: 'center', justifyContent: 'center', marginBottom: 4 },
  stateGlyphText: { fontSize: 20, fontWeight: '700' },
  stateTitle: { fontSize: 16, fontWeight: '600' },
  stateCopy: { fontSize: 12, textAlign: 'center' },
  stateAction: { marginTop: 6 },
  pagination: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 12, paddingTop: 4 },
  pageLabel: { fontSize: 12 },
  dialogBackdrop: { flex: 1, backgroundColor: 'rgba(0, 0, 0, 0.6)', alignItems: 'center', justifyContent: 'center', padding: 16 },
  dialog: { width: '100%', maxWidth: 520, maxHeight: '90%', borderWidth: 1, borderRadius: 12, padding: 16, gap: 12 },
  sheetBackdrop: { padding: 0, justifyContent: 'flex-end', alignItems: 'stretch' },
  sheet: { maxWidth: '100%', borderBottomLeftRadius: 0, borderBottomRightRadius: 0, borderTopLeftRadius: 16, borderTopRightRadius: 16, borderWidth: 0, padding: 24, gap: 20 },
  dialogHeader: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  dialogTitle: { flex: 1 },
  dialogClose: { padding: 4 },
  dialogCloseText: { fontSize: 16, fontWeight: '700' },
  dialogScroll: { flexGrow: 0 },
  dialogBody: { gap: 14, paddingBottom: 4 },
  dialogItem: { gap: 2 },
  dialogItemTitle: { fontSize: 16, fontWeight: '600' },
  dialogItemCopy: { fontSize: 12 },
  dialogLabel: { fontSize: 11, marginBottom: 4 },
  dialogActions: { flexDirection: 'row', alignItems: 'center', gap: 8, flexWrap: 'wrap', paddingTop: 4 },
  dialogSpacer: { flex: 1 },
  dialogEmpty: { fontSize: 12, paddingVertical: 8 },
  scoreBlock: { gap: 2 },
  scoreStar: { fontSize: 20 },
  dayPickerRow: { flexDirection: 'row', alignItems: 'flex-end', gap: 8 },
  dayPickerField: { flex: 1, minWidth: 0 },
  sessionList: { gap: 8 },
  sessionRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 12, borderWidth: 1, borderRadius: 8, padding: 10 },
  sessionText: { flex: 1, gap: 2 },
  sessionWhen: { fontSize: 13, fontWeight: '600' },
  sessionMeta: { fontSize: 12 },
  sessionNote: { fontSize: 12, lineHeight: 18 },
  sessionScore: { fontSize: 12, fontWeight: '600' },
});

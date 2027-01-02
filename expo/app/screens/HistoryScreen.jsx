import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Platform, ScrollView, useWindowDimensions } from 'react-native';
import { TrackAction } from '../surfaces/MediaCardSlot';
import { TrackPresentation } from '../surfaces/TrackPresentation';
import { AdaptivePresentationSheet } from '../components/AdaptivePresentationSheet';
import {
  HistoryActivityDialog,
  HistoryDeleteDialog,
  HistoryEditDialog,
  HistoryFeed,
  HistoryFilterFab,
  HistoryFilterPanel,
} from '../../../frontend/ui/HistoryFeed.native.jsx';
import { HistoryView } from '../../../frontend/pages/HistoryView';
import { Screen } from '../components/Screen';
import {
  createHistoryTransport,
  historyDaysFromPayload,
  historyMonthNav,
  historySavedViewQuery,
  monthBounds,
  monthKey,
  parseHistoryFilterUrl,
  shiftMonth,
} from '../data/historyTransport';
import { readLocalSetting, writeLocalSetting } from '../data/localSettings';
import LibrarySettings from '../surfaces/LibrarySettings';
import { renderMultiSelectRowPicker, renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import { renderMonthYearWheels } from '../surfaces/TrackDatePanels';
import { useCalendarRail } from '../surfaces/CalendarRailControls';
import { firstViewDayCount } from '../../../frontend/ui/historyFirstView';
import { createMeasuredRowWatcher, measureInWindow } from '../data/homeRowWatcherCore';
import { useAccountDisplay } from '../data/accountDisplay';
import { getActiveAuthSession } from '../data/authSession';
import { createListTransport } from '../data/listTransport';
import { listsFromPayload } from '../data/listTransportCore';
import { DiscoverListPicker } from '../surfaces/DiscoverListPicker';
import { formatUserDate, formatUserDateTime, formatUserTime } from '../data/userDate';
import { historyPalette } from '../theme';

export const surface = {
  id: 'HISTORY',
  status: 'in_progress',
  title: 'History feed and activity',
  where: 'History screen and per-item activity, edit and delete dialogs',
  note: 'HistoryView owns the heading and notices. Expo renders Grid or List with one month bar and a grouped filter sheet. The side rail owns the layout menu where present. The History API supplies activity, releases, day pages, filters, saved views and entry actions. Django web renders its grid using a separate adapter.',
};

const SERVER_PAGE_DAYS = 31;
const SERVER_DAY_ENTRIES = 30;
// Grid or list, kept on this device.
const LAYOUT_SETTING = 'historyLayout';
// The layout last read or chosen, so a later visit draws it from the first frame.
let knownLayout = null;

const labels = {
  mediaType: 'Media type',
  filters: 'Filter',
  edit: 'Edit',
  delete: 'Delete',
};

const signedOutLabels = {
  noHistory: 'Sign in to see your history',
  noHistoryCopy: 'Connect your Floppy server to load your watch history.',
};

// A phone-width compact grid prints the title only, like the web card; wider
// layouts add the verb and date line the web card shows under the title.
// A list row's line: when it happened and for how long. Mirrors the web's
// `_history_row_date_line`.
function rowDateLine(item, mode) {
  const value = item.whenValue || item.date;
  if (mode === 'release') return formatUserDate(item.date);
  let when;
  if (item.timeRange) {
    when = `${formatUserDate(value)} ${item.timeRange}`;
  } else {
    // A repeats game entry is stamped midnight; a play kept within that day
    // shows its saved end. Exact midnight otherwise means only the date is known.
    const day = formatUserDate(value);
    const played = (item.mediaType === 'game' || item.mediaType === 'boardgame')
      && formatUserTime(value) === 'midnight' && item.endedAt
      && [item.startedAt, item.endedAt].every(at => !at || formatUserDate(at) === day)
      ? item.endedAt : value;
    when = formatUserTime(played) === 'midnight' ? formatUserDate(played) : formatUserDateTime(played);
  }
  // A video row prints its own watch time under this line.
  // Non-breaking, so a narrow row wraps before the duration, not inside it.
  const duration = item.mediaType === 'video' ? '' : String(item.duration || '').replace(/ /g, '\u00a0');
  return [when, duration].filter(Boolean).join(' · ');
}

function decorate(days, mode, captions) {
  return days.map(day => ({
    ...day,
    dateLabel: formatUserDate(day.date) || day.dateLabel,
    entries: day.entries.map(item => {
      const entry = { ...item, dateLine: rowDateLine(item, mode) };
      const base = mode === 'release'
        ? { ...entry, verb: 'Released', when: formatUserDate(entry.date), canViewActivity: false, canEdit: false, canDelete: false }
        : entry.musicGrouped ? { ...entry, verb: '', when: '' }
        : entry.sessionCount ? { ...entry, verb: `${entry.sessionCount} ${entry.sessionCount === 1 ? 'session' : 'sessions'}`, when: entry.timeRange }
        : { ...entry, when: formatUserDate(entry.whenValue || entry.date) };
      return captions ? base : { ...base, verb: '', when: '' };
    }),
  }));
}

function filterParams(filters, queryFrom, queryTo, scope) {
  // `artwork` brings the wide thumbnails the list layout shows.
  const params = { artwork: 'list' };
  if (scope && Object.keys(scope).length) params.scope = scope;
  if (queryFrom) params.from = queryFrom;
  if (queryTo) params.to = queryTo;
  if (filters.mediaTypes?.length) params.mediaTypes = filters.mediaTypes;
  if (filters.genres?.length) params.genre = filters.genres.join(',');
  if (filters.impliedGenres?.length) params.impliedGenre = filters.impliedGenres.join(',');
  if (filters.genreAny?.length) params.genreAny = filters.genreAny.join(',');
  return params;
}

const pageTop = { paddingTop: 12 };
// The floating search bar on the iOS side rail already provides extra space.
const railPageTop = { paddingTop: -12 };
const filterSheet = { scroll: { flex: 1 }, body: { paddingHorizontal: 16, paddingBottom: 48 } };

// The last History pages loaded for the signed-in session. Coming back to History shows
// them at once while the fresh copy loads, instead of an empty screen each visit.
const historyCaches = new WeakMap();
const NO_SESSION = {};
function sessionCache() {
  const key = getActiveAuthSession() || NO_SESSION;
  if (!historyCaches.has(key)) historyCaches.set(key, new Map());
  return historyCaches.get(key);
}

function filtersFromSavedQuery(query) {
  const params = new URLSearchParams(query || '');
  const values = key => (params.get(key) || '').split(',').map(value => value.trim()).filter(Boolean);
  const filters = {
    from: params.get('start-date') || '',
    to: params.get('end-date') || '',
    mediaTypes: values('media_type'),
    genres: values('genre'),
    impliedGenres: values('implied_genre'),
    genreAny: values('genre_any'),
    mode: params.get('history_mode') === 'release' ? 'release' : 'activity',
  };
  return { ...filters, activeCount: countFilters(filters) };
}

function countFilters(filters) {
  return Number(Boolean(filters.from)) + Number(Boolean(filters.to)) + Number(Boolean(filters.mediaTypes?.length))
    + Number(Boolean(filters.genres?.length || filters.impliedGenres?.length || filters.genreAny?.length))
    + Number(filters.mode !== 'activity');
}

function VideoHistoryEditor({ entry, onClose, onSaved, onDelete }) {
  const pending = useRef(false);
  const close = useRef(null);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [tabs, setTabs] = useState([]);
  const [tab, setTab] = useState('general');
  const action = useMemo(() => ({
    playDeleteUrl: entry.playDeleteUrl,
    media: { mediaType: 'video', mediaId: entry.item.media_id, source: entry.item.source,
      instanceId: entry.trackerId, title: entry.title },
  }), [entry]);
  return <TrackPresentation open title="Tracking" busy={busy} dirty={dirty} tabs={tabs}
    activeTab={tab} onTabChange={setTab} onClose={() => (close.current || onClose)()}>
    {({ railTabs }) => <TrackAction action={action} busy={busy} onBusyChange={setBusy} requestPending={pending}
      closeRef={close} onDirtyChange={setDirty} onClose={onClose} onSaved={onSaved}
      railTabs={railTabs} activeTab={tab} onTabChange={setTab} onTabs={setTabs}
      onDeletePlay={() => onDelete(entry)} />}
  </TrackPresentation>;
}

export default function HistoryScreen({ navigate, onBack, params, transport: injectedTransport }) {
  const [transport] = useState(() => injectedTransport || createHistoryTransport());
  // A link into History (a person's plays, an album) scopes the whole feed.
  const [scope] = useState(() => parseHistoryFilterUrl(params?.filters));
  const server = transport.mode === 'server';
  const [transportError, setTransportError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [rawDays, setRawDays] = useState([]);
  const [monthCursor, setMonthCursor] = useState(() => monthKey());
  const [filters, setFilters] = useState(() => filtersFromSavedQuery(params?.savedQuery));
  const [genreOptions, setGenreOptions] = useState({ genres: [], impliedGenres: [] });
  const [genreOptionsLoaded, setGenreOptionsLoaded] = useState(false);
  const [refreshing, setRefreshing] = useState(server);
  const [refreshError, setRefreshError] = useState(false);
  const [loading, setLoading] = useState(server);
  const [reloadToken, setReloadToken] = useState(0);
  const [serverOffset, setServerOffset] = useState(0);
  const [serverTotal, setServerTotal] = useState(null);
  const [activityEntry, setActivityEntry] = useState(null);
  const [editingEntry, setEditingEntry] = useState(null);
  const [deletingEntry, setDeletingEntry] = useState(null);
  const [loadingDays, setLoadingDays] = useState({});
  const [listPicker, setListPicker] = useState(null);
  const [visibleQuery, setVisibleQuery] = useState(null);
  const daysRef = useRef([]);
  const pendingFilterAction = useRef(null);
  const [cache] = useState(sessionCache);

  useEffect(() => { daysRef.current = rawDays; }, [rawDays]);

  const mode = filters.mode || 'activity';
  const from = filters.from || '';
  const to = filters.to || '';
  const bounds = useMemo(() => monthBounds(monthCursor), [monthCursor]);
  const queryFrom = from || (to ? '' : bounds.from);
  const queryTo = to || (from ? '' : bounds.to);
  const mediaTypeKey = (filters.mediaTypes || []).join(',');
  const genreKey = (filters.genres || []).join(',');
  const impliedGenreKey = (filters.impliedGenres || []).join(',');
  const genreAnyKey = (filters.genreAny || []).join(',');
  const { width, height } = useWindowDimensions();
  const display = useAccountDisplay();
  // The month arrives whole, but only about two screens of cards mount at
  // first; later days wait as placeholders and mount as they scroll near
  // (frontend/ui/historyFirstView.js, the rule the web page uses).
  const [dayWatcher] = useState(() => createMeasuredRowWatcher({ measure: measureInWindow, viewportHeight: height }));
  useEffect(() => { dayWatcher.setViewportHeight(height); }, [height, dayWatcher]);
  const [shownDays, setShownDays] = useState(() => new Set());
  // The server-side card hides the caption line on a compact phone grid.
  const captions = !(width <= 768 && display.compact);
  const [filtersOpen, setFiltersOpen] = useState(false);
  // null until the saved choice is read; the feed waits for it rather than draw the
  // grid and then rearrange into the list.
  const [layout, setLayout] = useState(knownLayout);
  // On a side rail the filter button becomes the rail's settings menu, which also chooses the layout.
  const rail = useCalendarRail();
  // The Expo browser sheet overlays portaled pickers. Use the shared dialog host on web.
  const nativeFilterSheet = Platform.OS !== 'web';
  // Android's half-height Compose sheet clips inline overlays.
  const hostFilterOverlays = Platform.OS === 'ios';
  useEffect(() => {
    let active = true;
    Promise.resolve(readLocalSetting(LAYOUT_SETTING)).catch(() => null).then(saved => {
      knownLayout = saved === 'list' ? 'list' : 'grid';
      if (active) setLayout(knownLayout);
    });
    return () => { active = false; };
  }, []);

  function chooseLayout(next) {
    knownLayout = next;
    setLayout(next);
    writeLocalSetting(LAYOUT_SETTING, next);
  }

  const queryKey = JSON.stringify([mode, mediaTypeKey, genreKey, impliedGenreKey, genreAnyKey, queryFrom, queryTo, scope, serverOffset, layout]);
  const requestedQuery = useMemo(() => ({
    key: queryKey, mode, from, to, monthCursor, offset: serverOffset, layout,
  }), [queryKey, mode, from, to, monthCursor, serverOffset, layout]);
  const shownQuery = visibleQuery || requestedQuery;
  const visibleQueryKey = useRef(shownQuery.key);
  visibleQueryKey.current = shownQuery.key;

  // Before paint, show the saved copy of this query if there is one; the fetch below refreshes it.
  useLayoutEffect(() => {
    const saved = server ? cache.get(queryKey) : null;
    if (!saved) return;
    setRawDays(saved.days);
    setServerTotal(saved.total);
    setVisibleQuery(requestedQuery);
    setLoading(false);
    setRefreshing(true);
  }, [server, cache, queryKey, requestedQuery]);

  useEffect(() => {
    if (!server || !layout) return undefined;
    let active = true;
    if (!cache.has(queryKey)) setLoading(true);
    setLoadError('');
    setRefreshError(false);
    setTransportError('');
    const params = filterParams(
      {
        mediaTypes: mediaTypeKey ? mediaTypeKey.split(',') : [],
        genres: genreKey ? genreKey.split(',') : [],
        impliedGenres: impliedGenreKey ? impliedGenreKey.split(',') : [],
        genreAny: genreAnyKey ? genreAnyKey.split(',') : [],
      },
      queryFrom,
      queryTo,
      scope,
    );
    const request = mode === 'release'
      ? transport.loadRelease({ ...params, limit: SERVER_PAGE_DAYS, offset: serverOffset })
      : transport.load({ ...params, layout, limit: SERVER_PAGE_DAYS, offset: serverOffset, maxEntriesPerDay: SERVER_DAY_ENTRIES });
    request
      .then(payload => {
        if (!active) return;
        const loadedDays = historyDaysFromPayload(payload);
        const total = Number(payload?.pagination?.total);
        const loadedTotal = Number.isFinite(total) ? total : null;
        cache.set(queryKey, { days: loadedDays, total: loadedTotal });
        setRawDays(loadedDays);
        setServerTotal(loadedTotal);
        setVisibleQuery(requestedQuery);
        setLoading(false);
        setRefreshing(false);
      })
      .catch(error => {
        if (!active) return;
        if (daysRef.current.length) {
          setRefreshError(true);
        } else {
          setLoadError(error?.message || 'History could not be loaded.');
        }
        setLoading(false);
        setRefreshing(false);
      });
    return () => { active = false; };
  }, [transport, cache, queryKey, requestedQuery, reloadToken, serverOffset, queryFrom, queryTo, mode, layout, mediaTypeKey, genreKey, impliedGenreKey, genreAnyKey]);

  // The server fetches missing backdrops in the background. While the list layout is
  // waiting on some, read the page once more so they appear without leaving it.
  const artRetried = useRef(new Set());
  useEffect(() => {
    if (!server || layout !== 'list' || loading || refreshing || artRetried.current.has(queryKey)) return undefined;
    if (!rawDays.some(day => day.entries.some(entry => entry.landscapePending))) return undefined;
    const timer = setTimeout(() => {
      artRetried.current.add(queryKey);
      setReloadToken(current => current + 1);
    }, 6000);
    return () => clearTimeout(timer);
  }, [server, layout, loading, refreshing, queryKey, rawDays]);

  function beginRefresh() {
    if (!server) return;
    setRefreshError(false);
    setRefreshing(true);
    setReloadToken(current => current + 1);
  }

  function requestOptions() {
    if (!server || genreOptionsLoaded) return;
    transport.loadGenreOptions()
      .then(options => {
        setGenreOptions(options);
        setGenreOptionsLoaded(true);
      })
      .catch(() => {
        // Leave the flag unset so the next panel open retries, matching the
        // web dropdown which clears its lists when this request fails.
      });
  }

  // Keep visible days mounted while a new query loads.
  useEffect(() => { setShownDays(new Set()); setLoadingDays({}); }, [shownQuery.key]);

  const days = useMemo(() => {
    const eager = firstViewDayCount(rawDays.map(day => day.entries.length));
    return decorate(
      rawDays.map((day, index) => ({
        ...day,
        lazy: index >= eager && !shownDays.has(day.key),
        loadingMore: Boolean(loadingDays[day.key]),
      })),
      shownQuery.mode,
      captions,
    );
  }, [rawDays, loadingDays, shownDays, shownQuery.mode, captions, display.loaded]);

  // A waiting day already has its entries; showing it is all "load" means here.
  function showDay(day) {
    setShownDays(current => (current.has(day.key) ? current : new Set(current).add(day.key)));
  }

  const pagination = useMemo(() => {
    if (!server || !serverTotal || serverTotal <= SERVER_PAGE_DAYS) return null;
    const pageCount = Math.ceil(serverTotal / SERVER_PAGE_DAYS);
    const offset = shownQuery.offset;
    const page = Math.floor(offset / SERVER_PAGE_DAYS) + 1;
    return {
      page,
      pageCount,
      previousUrl: page > 1 ? `?offset=${Math.max(0, offset - SERVER_PAGE_DAYS)}` : null,
      nextUrl: page < pageCount ? `?offset=${offset + SERVER_PAGE_DAYS}` : null,
    };
  }, [server, serverTotal, shownQuery.offset]);

  const model = useMemo(() => {
    if (!server) {
      // Signed out: no month chrome, just the sign-in prompt.
      return {
        mode: 'activity',
        loading: false,
        error: false,
        refreshing: false,
        refreshError: false,
        summary: [],
        days: [],
        filters,
        options: {},
        nav: {},
      };
    }
    const hasRange = Boolean(shownQuery.from || shownQuery.to);
    return {
      mode: shownQuery.mode,
      loading,
      error: Boolean(loadError),
      refreshing,
      refreshError,
      // The web page shows no summary tiles on the feed.
      summary: [],
      days,
      filters: {
        ...filters,
        rangeLabel: hasRange ? `${shownQuery.from || 'earliest'} to ${shownQuery.to || 'today'}` : null,
      },
      options: genreOptions,
      nav: hasRange ? {} : historyMonthNav(shownQuery.monthCursor),
      pagination,
    };
  }, [server, days, filters, genreOptions, loadError, loading, shownQuery, pagination, refreshing, refreshError]);

  function handleNavigate(intent) {
    if (intent?.kind === 'page') {
      setServerOffset(current => Math.max(0, current + (intent.direction || 0) * SERVER_PAGE_DAYS));
    } else if (intent?.kind === 'current') {
      setMonthCursor(monthKey());
      setServerOffset(0);
    } else if (intent?.kind === 'year') {
      setMonthCursor(current => shiftMonth(current, -12));
      setServerOffset(0);
    } else if (intent?.kind === 'month') {
      setMonthCursor(current => shiftMonth(current, intent.direction || 0));
      setServerOffset(0);
    } else {
      return;
    }
    beginRefresh();
  }

  function applyFilters({ layout: chosenLayout, ...state }) {
    if (chosenLayout && chosenLayout !== layout) chooseLayout(chosenLayout);
    if (serverOffset === 0 && historySavedViewQuery(state) === historySavedViewQuery(filters)) return;
    setFilters({ ...state, activeCount: countFilters(state) });
    setServerOffset(0);
    beginRefresh();
  }

  function clearFilters() {
    applyFilters(filtersFromSavedQuery());
  }

  // Show the tapped entry at once, then replace its one-row session list with
  // every session the server has for the item.
  function openActivity(entry) {
    setActivityEntry(entry);
    transport.loadSessions(entry)
      .then(payload => {
        if (!Array.isArray(payload?.sessions) || !payload.sessions.length) return;
        setActivityEntry(current => (current?.key === entry.key
          ? { ...entry, sessions: payload.sessions, activityIntensity: payload.activityIntensity || {} }
          : current));
      })
      .catch(() => {
        // The entry's own session stays on screen.
      });
  }

  function requestEdit(entry) {
    setActivityEntry(null);
    setEditingEntry(entry);
  }

  function requestDelete(entry) {
    setActivityEntry(null);
    setEditingEntry(null);
    setDeletingEntry(entry);
  }

  async function saveEntry(entry, { value, score, status }) {
    setEditingEntry(null);
    if (!server || entry.instanceId == null) return;
    const fields = entry.editFields || [];
    try {
      await transport.updateEntry({
        mediaType: entry.mediaType,
        instanceId: entry.instanceId,
        recordType: entry.recordType,
        date: value && value !== entry.whenValue ? value : undefined,
        score: fields.includes('score') && score !== entry.score && score !== null ? score : undefined,
        status: fields.includes('status') && status !== (entry.status || '') ? status : undefined,
      });
    } catch (error) {
      setTransportError(error?.message || 'The server rejected the history change.');
      return;
    }
    beginRefresh();
  }

  async function deleteEntry(entry) {
    if (!server || entry.instanceId == null) return;
    try {
      await transport.deleteEntry({ mediaType: entry.mediaType, instanceId: entry.instanceId,
        recordType: entry.recordType, playDeleteUrl: entry.playDeleteUrl });
    } catch (error) {
      if (error?.status !== 404) throw error;
    }
    setDeletingEntry(null);
    beginRefresh();
  }

  async function saveView(state, name) {
    try {
      await transport.saveView({ name, query: historySavedViewQuery(state) });
      setTransportError('');
    } catch (error) {
      setTransportError(error?.message || 'The view could not be saved.');
    }
  }

  // A day past the per-day cap keeps its loaded entries and appends the next
  // page from the day route.
  async function loadMore(day) {
    if (shownQuery.key !== queryKey) return;
    setLoadingDays(current => ({ ...current, [day.key]: true }));
    try {
      const payload = await transport.loadDay({
        dayKey: day.key,
        offset: day.entries.length,
        layout: shownQuery.layout,
        ...filterParams(filters, '', '', scope),
      });
      const [next] = payload?.day ? historyDaysFromPayload({ results: [payload.day] }) : [];
      if (next && visibleQueryKey.current === queryKey) {
        setRawDays(current => current.map(existing => {
          if (existing.key !== day.key) return existing;
          const known = new Set(existing.entries.map(entry => entry.key));
          const entries = [...existing.entries, ...next.entries.filter(entry => !known.has(entry.key))];
          const count = Math.max(next.entryCount, entries.length);
          return { ...existing, entries, entryCount: count, hasMore: count > entries.length, remaining: Math.max(count - entries.length, 0) };
        }));
      }
    } catch (error) {
      if (visibleQueryKey.current === queryKey) setTransportError(error?.message || 'This day could not be loaded.');
    } finally {
      if (visibleQueryKey.current === queryKey) setLoadingDays(current => ({ ...current, [day.key]: false }));
    }
  }

  // Music and podcast entries live on the Music screen, like the web's links.
  function openEntry(item) {
    if (item?.mediaType === 'music' && item.album?.id) {
      navigate('Music', { albumId: item.album.id });
    } else if (item?.mediaType === 'podcast' && item.show?.id) {
      navigate('Music', { showId: item.show.id });
    } else {
      navigate('Detail', { item });
    }
  }

  // "Add to custom lists": the lists the account can edit, then the same PUT
  // the web's list modal sends for the chosen one.
  function openListPicker(entry) {
    const session = getActiveAuthSession();
    const lists = createListTransport(session ? { auth: session } : {});
    setListPicker({ entry, title: entry.title, lists: [], loading: true, error: '', savingId: null });
    lists.load().then(payload => {
      const rows = listsFromPayload(payload, session?.user?.username).filter(list => list.canEdit && !list.isSmart);
      setListPicker(current => (current ? { ...current, lists: rows, loading: false } : current));
    }).catch(cause => {
      setListPicker(current => (current ? { ...current, loading: false, error: cause?.message || 'Your lists could not be loaded.' } : current));
    });
  }

  function chooseList(list) {
    const target = listPicker?.entry;
    const item = target?.item || {};
    const session = getActiveAuthSession();
    setListPicker(current => ({ ...current, savingId: list.id, error: '' }));
    createListTransport(session ? { auth: session } : {}).addItem({
      listId: list.id,
      item: {
        identity: {
          mediaType: item.media_type || target.mediaType,
          source: item.source,
          mediaId: String(item.media_id),
          seasonNumber: item.season_number ?? undefined,
          episodeNumber: item.episode_number ?? undefined,
        },
      },
    }).then(() => {
      setListPicker(null);
      setTransportError('');
    }).catch(cause => {
      setListPicker(current => (current ? { ...current, savingId: null, error: cause?.message || `Could not add "${target.title}" to ${list.name}.` } : current));
    });
  }

  const notice = transportError
    || (server ? '' : transport.reason || 'Sign in to your Floppy server to see your history.');

  function toggleFilters(open) {
    if (open) requestOptions();
    setFiltersOpen(open);
  }

  function dismissFilters(action) {
    pendingFilterAction.current = action;
    setFiltersOpen(false);
  }

  function onFilterSheetDismissed() {
    const action = pendingFilterAction.current;
    pendingFilterAction.current = null;
    action?.();
  }

  return <Screen chrome={false} contentStyle={rail ? railPageTop : pageTop}
    onScroll={dayWatcher.check} onContentSizeChange={dayWatcher.check}
    floating={!server ? null : rail ? <LibrarySettings palette={historyPalette} items={[
      { heading: 'Layout' },
      { label: 'Grid', symbol: 'square.grid.3x3', selected: layout === 'grid', onSelect: () => chooseLayout('grid') },
      { label: 'List', symbol: 'list.bullet', selected: layout === 'list', onSelect: () => chooseLayout('list') },
      { separator: true },
      {
        key: 'filters',
        label: filters.activeCount ? `${labels.filters} (${filters.activeCount})` : labels.filters,
        symbol: 'line.3.horizontal.decrease',
        onSelect: () => toggleFilters(true),
      },
    ]} /> : <HistoryFilterFab count={filters.activeCount} label={labels.filters}
      palette={historyPalette} onPress={() => toggleFilters(true)} />}>
    {layout ? <HistoryView
      title={null}
      subtitle={null}
      filtersOpen={filtersOpen}
      onFiltersOpenChange={toggleFilters}
      Feed={HistoryFeed}
      display={shownQuery.layout || layout}
      layoutChoice={!rail}
      externalFilters={nativeFilterSheet}
      model={model}
      labels={server ? labels : { ...labels, ...signedOutLabels }}
      palette={historyPalette}
      notice={notice}
      onNavigate={handleNavigate}
      onRequestOptions={requestOptions}
      onOpenEntry={openEntry}
      onOpenActivity={openActivity}
      onAddToList={openListPicker}
      onEditEntry={requestEdit}
      onDeleteEntry={requestDelete}
      onLoadMore={loadMore}
      onLoadDay={showDay}
      onRetryDay={showDay}
      watchDay={dayWatcher.watchRow}
      onApplyFilters={applyFilters}
      onClearFilters={clearFilters}
      onSaveView={server ? saveView : undefined}
      onRetry={server ? beginRefresh : undefined}
      onRefresh={beginRefresh}>
      {nativeFilterSheet ? <AdaptivePresentationSheet isPresented={filtersOpen} title={labels.filters}
        hostNestedOverlays={hostFilterOverlays}
        onDismiss={() => toggleFilters(false)} onClose={() => toggleFilters(false)} onDismissed={onFilterSheetDismissed}
        titleColor={historyPalette.text} containerColor={historyPalette.background}>
        <ScrollView style={filterSheet.scroll} contentContainerStyle={filterSheet.body}
          keyboardShouldPersistTaps="handled">
          <HistoryFilterPanel filters={filters} options={genreOptions} labels={labels}
            palette={historyPalette} layout={rail ? undefined : layout}
            renderSelectPicker={renderSelectRowPicker} renderMultiSelectPicker={renderMultiSelectRowPicker}
            renderMonthYear={renderMonthYearWheels}
            onCancel={() => toggleFilters(false)}
            onApply={state => dismissFilters(() => applyFilters(state))}
            onClear={() => dismissFilters(clearFilters)}
            onSaveView={server ? saveView : undefined} />
        </ScrollView>
      </AdaptivePresentationSheet> : null}
      <DiscoverListPicker picker={listPicker} onChoose={chooseList} onClose={() => setListPicker(null)} />
      <HistoryActivityDialog
        entry={activityEntry}
        labels={labels}
        palette={historyPalette}
        onClose={() => setActivityEntry(null)}
        onEdit={requestEdit}
        onDelete={requestDelete} />
      {editingEntry?.mediaType === 'video' ? <VideoHistoryEditor entry={editingEntry}
        onClose={() => setEditingEntry(null)} onSaved={() => { setEditingEntry(null); beginRefresh(); }}
        onDelete={requestDelete} /> : <HistoryEditDialog
        entry={editingEntry} use12Hour={display.use12Hour}
        labels={labels}
        palette={historyPalette}
        onClose={() => setEditingEntry(null)}
        onSave={saveEntry}
        onDelete={requestDelete} />}
      <HistoryDeleteDialog
        entry={deletingEntry}
        labels={labels}
        palette={historyPalette}
        onClose={() => setDeletingEntry(null)}
        onConfirm={deleteEntry} />
    </HistoryView> : null}
  </Screen>;
}

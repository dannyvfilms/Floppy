import { uiText } from '../ui/uiText.js';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { setRatingDecimals } from '../ui/ratingPrecision';
import { fromDisplay } from '../ui/ratingSessionModel';

// Loading and view state for the Ratings page, shared by web and Expo. The
// caller supplies `request(path, { method, body, query })`, which resolves the
// parsed JSON of a same-origin (web) or authenticated (native) /api/v1 call.

export const DEFAULT_RANGE = 'Last 12 Months';
export const ratingTabs = [
  { key: 'rate', label: uiText('To Rate') },
  { key: 'mine', label: uiText('My Ratings') },
  { key: 'agreement', label: uiText('Agreement') },
];
export const agreementSides = [
  { key: 'audience', label: uiText('Audiences') },
  { key: 'critics', label: uiText('Critics') },
];

// Whose curves Agreement draws. Averages always stay on titles both sides rated.
export const agreementTitles = [
  { key: 'rated', label: uiText('Rated only') },
  { key: 'finished', label: uiText('All finished') },
];

const statuses = [
  { value: 'Completed', label: uiText('Completed') },
  { value: 'In progress', label: uiText('In Progress') },
  { value: 'Paused', label: uiText('Paused') },
  { value: 'Dropped', label: uiText('Dropped') },
];
const tvLevels = [
  { value: 'tv', label: uiText('Shows') },
  { value: 'season', label: uiText('Seasons') },
  { value: 'episode', label: uiText('Episodes') },
];
const TV_TYPES = ['tv', 'anime'];

const defaults = {
  rate: { statuses: ['Completed'], sort: 'consumed', direction: 'desc', fields: {}, seed: 1 },
  mine: { statuses: [], sort: 'rated', direction: 'desc', fields: {}, seed: 1 },
};

const words = value => (value || '').split(',').filter(Boolean);
const known = (options, value) => options.some(option => option.value === value);

/** The page's state as a query string's values, so a filtered view can be linked and restored. */
export function ratingsRoute({ tab, scope, filters, against, titles }) {
  const query = {};
  if (tab !== 'rate') query.tab = tab;
  if (scope.startDate || scope.endDate) {
    query.start_date = scope.startDate;
    query.end_date = scope.endDate;
  } else if (scope.range !== DEFAULT_RANGE) query.range = scope.range;
  if (scope.mediaTypes.length) query.media_types = scope.mediaTypes.join(',');
  if (scope.tvLevel !== 'tv') query.tv = scope.tvLevel;
  if (tab === 'agreement') {
    if (against !== 'audience') query.against = against;
    if (titles === 'finished') query.titles = titles;
    return query;
  }
  const own = filters[tab];
  const base = defaults[tab];
  if (own.statuses.join() !== base.statuses.join()) query.status = own.statuses.join(',') || 'any';
  if (own.sort !== base.sort) query.sort = own.sort;
  if (own.direction !== base.direction) query.direction = own.direction;
  for (const key of ['score', 'show', 'season']) if (own.fields[key]) query[key] = own.fields[key];
  return query;
}

export function stateFromRoute(route = {}) {
  const tab = ratingTabs.some(item => item.key === route.tab) ? route.tab : 'rate';
  const state = {
    tab,
    scope: {
      range: route.range || DEFAULT_RANGE,
      startDate: route.start_date || '',
      endDate: route.end_date || '',
      mediaTypes: words(route.media_types),
      tvLevel: known(tvLevels, route.tv) ? route.tv : 'tv',
    },
    filters: defaults,
    against: route.against === 'critics' ? 'critics' : 'audience',
    titles: route.titles === 'finished' ? 'finished' : 'rated',
  };
  if (tab === 'agreement') return state;
  const base = defaults[tab];
  const fields = {};
  for (const key of ['score', 'show', 'season']) if (route[key]) fields[key] = route[key];
  state.filters = { ...defaults, [tab]: {
    ...base,
    statuses: route.status ? words(route.status).filter(value => known(statuses, value)) : base.statuses,
    sort: route.sort || base.sort,
    direction: route.direction || base.direction,
    fields,
  } };
  return state;
}

function scopeQuery({ range, startDate, endDate, mediaTypes, tvLevel }) {
  return {
    ...(startDate || endDate ? { start_date: startDate, end_date: endDate } : { range }),
    media_types: mediaTypes.join(','),
    tv_level: tvLevel,
  };
}

/** The list endpoint's query for a tab; Rapid Rating pages through the same one. */
export function listQuery(tab, scope, filters, scale, search = '') {
  const { fields } = filters;
  const query = {
    ...scopeQuery(scope),
    state: tab === 'mine' ? 'rated' : 'unrated',
    // No status chosen means every one; the server would read an empty value as its own default.
    statuses: (filters.statuses.length ? filters.statuses : statuses.map(item => item.value)).join(','),
    sort: filters.sort,
    direction: filters.direction,
  };
  if (filters.sort === 'random') query.seed = filters.seed;
  if (scope.tvLevel === 'episode') {
    if (fields.show) query.show = fields.show;
    if (fields.show && fields.season) query.season = fields.season;
  }
  if (tab === 'mine') {
    const score = Number(fields.score);
    if (fields.score && Number.isFinite(score)) {
      query.score_min = fromDisplay(score, scale);
      if (score < (scale?.max || 10)) query.score_below = fromDisplay(score + 1, scale);
    }
    if (search.trim()) query.search = search.trim();
  }
  return query;
}

export function useRatingsPage({ request, initial }) {
  const first = useMemo(() => stateFromRoute(initial), []); // eslint-disable-line react-hooks/exhaustive-deps
  const [tab, setTab] = useState(first.tab);
  const [scope, setScope] = useState(first.scope);
  const [filters, setFilters] = useState(first.filters);
  const [against, setAgainst] = useState(first.against);
  const [titles, setTitles] = useState(first.titles);
  const [searchText, setSearchText] = useState('');
  const [search, setSearch] = useState('');
  const [coverage, setCoverage] = useState(null);
  const [list, setList] = useState({ status: 'loading', rows: [], total: 0, hasMore: false, filters: null });
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState(false);
  const [agreement, setAgreement] = useState({ status: 'loading', data: null });
  const [reload, setReload] = useState(0);
  const [session, setSession] = useState(null);
  const tokens = useRef({ coverage: 0, list: 0, agreement: 0 });

  const scale = coverage?.scale || null;
  const listTab = tab === 'agreement' ? null : tab;
  useEffect(() => { if (scale) setRatingDecimals(scale.decimals); }, [scale]);
  const scoped = JSON.stringify(scopeQuery(scope));
  // A score filter needs to know the scale before it can be turned into stored scores.
  const waiting = tab === 'mine' && filters.mine.fields.score && !scale && !coverage?.failed;
  const query = listTab && !waiting ? listQuery(listTab, scope, filters[listTab], scale, search) : null;
  const queryKey = query ? JSON.stringify(query) : '';

  useEffect(() => {
    const timer = setTimeout(() => setSearch(searchText), searchText ? 250 : 0);
    return () => clearTimeout(timer);
  }, [searchText]);

  useEffect(() => {
    const mine = ++tokens.current.coverage;
    request('/api/v1/ratings/coverage/', { query: { ...JSON.parse(scoped), statuses: 'Completed' } })
      .then(data => { if (mine === tokens.current.coverage) setCoverage(data); })
      .catch(() => { if (mine === tokens.current.coverage) setCoverage(current => ({ ...current, failed: true })); });
  }, [request, scoped, reload]);

  useEffect(() => {
    if (!queryKey) return;
    const mine = ++tokens.current.list;
    // Earlier results stay on screen while a filter reloads, so the page does not jump.
    setList(current => ({ ...current, status: current.key === listTab && current.rows.length ? 'refreshing' : 'loading' }));
    setMoreError(false);
    request('/api/v1/ratings/', { query: JSON.parse(queryKey) })
      .then(data => {
        if (mine !== tokens.current.list) return;
        const rows = data.results || [];
        setList({ key: listTab, status: rows.length ? 'ready' : 'empty', rows, total: data.pagination?.total || 0,
          hasMore: Boolean(data.pagination?.has_more), filters: data.filters || null });
      })
      .catch(() => { if (mine === tokens.current.list) setList(current => ({ ...current, status: 'error', rows: [] })); });
  }, [request, queryKey, listTab, reload]);

  useEffect(() => {
    if (tab !== 'agreement') return;
    const mine = ++tokens.current.agreement;
    setAgreement(current => ({ ...current, status: current.data ? 'refreshing' : 'loading' }));
    request('/api/v1/ratings/agreement/', { query: { ...JSON.parse(scoped), against, titles } })
      .then(data => { if (mine === tokens.current.agreement) setAgreement({ status: 'ready', data }); })
      .catch(() => { if (mine === tokens.current.agreement) setAgreement({ status: 'error', data: null }); });
  }, [request, tab, scoped, against, titles, reload]);

  const loadMore = useCallback(() => {
    if (loadingMore || !list.hasMore || !queryKey) return;
    const mine = tokens.current.list;
    setLoadingMore(true);
    setMoreError(false);
    request('/api/v1/ratings/', { query: { ...JSON.parse(queryKey), offset: list.rows.length } })
      .then(data => {
        if (mine !== tokens.current.list) return;
        setList(current => ({ ...current, rows: [...current.rows, ...(data.results || [])],
          hasMore: Boolean(data.pagination?.has_more) }));
      })
      .catch(() => { if (mine === tokens.current.list) setMoreError(true); })
      .finally(() => setLoadingMore(false));
  }, [request, queryKey, list.rows.length, list.hasMore, loadingMore]);

  const editFilters = useCallback(change => {
    setFilters(current => ({ ...current, [tab]: change(current[tab]) }));
  }, [tab]);

  // Applies a FilterBar intent.
  const changeFilter = useCallback(intent => {
    if (intent.key === 'tvLevel') {
      setScope(current => ({ ...current, tvLevel: intent.type === 'field' ? intent.value : 'tv' }));
      editFilters(current => ({ ...current, fields: { ...current.fields, show: '', season: '' } }));
      return;
    }
    if (intent.type === 'clear') {
      setScope(current => ({ ...current, tvLevel: 'tv' }));
      editFilters(() => defaults[tab]);
      return;
    }
    editFilters(current => {
      if (intent.type === 'set') {
        const next = { ...current, [intent.key]: intent.value };
        // Choosing Random again shuffles again.
        if (intent.key === 'sort' && intent.value === 'random') next.seed = 1 + Math.floor(Math.random() * 1e6);
        return next;
      }
      if (intent.type === 'toggle') {
        const chosen = current[intent.key] || [];
        return { ...current, [intent.key]: chosen.includes(intent.value)
          ? chosen.filter(value => value !== intent.value) : [...chosen, intent.value] };
      }
      if (intent.type === 'field' || intent.type === 'clearField') {
        const fields = { ...current.fields, [intent.key]: intent.type === 'field' ? intent.value : '' };
        if (intent.key === 'show') fields.season = '';
        return { ...current, fields };
      }
      return current;
    });
  }, [editFilters, tab]);

  const changeRange = useCallback(option => setScope(current => ({
    ...current,
    range: option.value === 'custom' ? current.range : option.value,
    startDate: option.value === 'custom' ? option.startDate : '',
    endDate: option.value === 'custom' ? option.endDate : '',
  })), []);
  const changeMediaTypes = useCallback(mediaTypes => setScope(current => ({ ...current, mediaTypes })), []);

  const startSession = useCallback((index = 0, mode = 'direct') => {
    if (!queryKey || !list.rows.length || !scale) return;
    setSession({ mode, rows: list.rows, index, total: list.total, hasMore: list.hasMore, query: JSON.parse(queryKey), scale });
  }, [queryKey, list, scale]);
  // `row` comes from outside the list, such as an Agreement shelf, so it is rated on its own.
  const rateOne = useCallback(row => {
    if (scale) setSession({ rows: [row], index: 0, total: 1, hasMore: false, query: { state: 'rated' }, scale });
  }, [scale]);
  const endSession = useCallback(changed => {
    setSession(null);
    if (changed) setReload(value => value + 1);
  }, []);

  const own = listTab ? filters[listTab] : null;
  const hasTv = !scope.mediaTypes.length ? (coverage?.media_types || []).some(item => TV_TYPES.includes(item.value))
    : scope.mediaTypes.some(type => TV_TYPES.includes(type));
  const filterOptions = useMemo(() => {
    if (!listTab) return null;
    const sections = [];
    if (listTab === 'mine') {
      const max = scale?.max || 10;
      sections.push({ key: 'score', label: uiText('Rating'), options: Array.from({ length: max }, (_, index) => {
        const value = String(max - index);
        return { value, label: value };
      }) });
    }
    if (hasTv) sections.push({ key: 'tvLevel', label: uiText('Rate TV by'), options: tvLevels, clearValue: 'tv' });
    if (hasTv && scope.tvLevel === 'episode' && list.filters?.shows?.length) {
      sections.push({ key: 'show', label: uiText('Show'), options: list.filters.shows, searchable: true });
      if (list.filters.seasons?.length) sections.push({ key: 'season', label: uiText('Season'), options: list.filters.seasons });
    }
    const sorts = [{ value: 'consumed', label: uiText('Date finished') }, { value: 'title', label: uiText('Title') }];
    if (listTab === 'mine') sorts.unshift({ value: 'rated', label: uiText('Date rated') }, { value: 'score', label: uiText('Rating') });
    if (scope.tvLevel === 'episode') sorts.push({ value: 'episode', label: uiText('Episode order') });
    sorts.push({ value: 'random', label: uiText('Random') });
    return { sections, statuses, sorts, filters: sections.length > 0 };
  }, [listTab, scale, hasTv, scope.tvLevel, list.filters]);

  return {
    tab, setTab,
    toolbar: {
      range: {
        selected: scope.startDate || scope.endDate ? 'custom' : scope.range,
        label: scope.startDate || scope.endDate ? `${scope.startDate} – ${scope.endDate}`
          : coverage?.ranges?.find(item => item.value === scope.range)?.label || (scope.range === DEFAULT_RANGE ? uiText('Last 12 Months') : scope.range),
        options: coverage?.ranges || [], startDate: scope.startDate, endDate: scope.endDate,
      },
      mediaTypes: { options: coverage?.media_types || [], selected: scope.mediaTypes },
      refreshing: list.status === 'refreshing' || agreement.status === 'refreshing',
    },
    changeRange, changeMediaTypes,
    allTime: () => changeRange({ value: 'All Time' }),
    filters: own && { ...own, fields: { ...own.fields, tvLevel: scope.tvLevel } }, filterOptions, changeFilter,
    searchText, setSearchText,
    scale, coverage: coverage?.coverage || null, coverageFailed: Boolean(coverage?.failed && !coverage.coverage),
    list, loadMore, loadingMore, moreError,
    agreement, against, setAgainst, titles, setTitles,
    session, startSession, rateOne, endSession,
    route: ratingsRoute({ tab, scope, filters, against, titles }),
    refresh: () => setReload(value => value + 1),
  };
}

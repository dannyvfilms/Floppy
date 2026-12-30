import { mergeSummary } from '../../../frontend/ui/statisticsSummaryMerge.mjs';

const OVERVIEW_PATH = '/api/v1/statistics/overview/';
const REFRESH_PATH = '/api/v1/statistics/refresh/';
const EXPORT_PATH = '/api/v1/statistics/export/';

const PREFERENCES_PATH = '/api/v1/statistics/preferences/';
const TALENT_PATH = '/api/v1/statistics/talent/';
const STREAK_RANKINGS_PATH = '/api/v1/statistics/streak-rankings/';
const FEATURED_PERSON_PATH = '/api/v1/statistics/featured-person/';

const READABLE_TYPES = {
  tv: 'TV Show',
  season: 'TV Season',
  episode: 'Episode',
  movie: 'Movie',
  anime: 'Anime',
  manga: 'Manga',
  game: 'Game',
  book: 'Book',
  comic: 'Comic',
  comicissue: 'Comic Issue',
  boardgame: 'Board Game',
  music: 'Music',
  podcast: 'Podcast',
  video: 'Video',
};

const TYPE_LABELS = {
  all: 'titles',
  movie: 'films',
  tv: 'shows',
  game: 'games',
  book: 'books',
  anime: 'titles',
  music: 'albums',
  podcast: 'podcasts',
  comic: 'comics',
  manga: 'manga',
  boardgame: 'board games',
  video: 'videos',
};

const TYPE_FLAVORS = {
  all: 'stories, ideas, and worlds',
  movie: 'film and storytelling',
  tv: 'episodes and seasons',
  game: 'play and adventure',
  book: 'reading and discovery',
  anime: 'anime and storytelling',
  music: 'music and discovery',
  podcast: 'listening and learning',
  comic: 'comics and art',
  manga: 'manga and art',
  boardgame: 'tabletop and strategy',
  video: 'video and motion',
};

const WEEKDAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const DEFAULT_COLOR = '#6366f1';

function readableType(type) {
  return READABLE_TYPES[type] || type;
}

function numberValue(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

// The statistics payload embeds the IMG_NONE placeholder as an inline SVG data
// URI when no artwork exists; hide it so cards fall back to their own empty art.
function artwork(image) {
  if (typeof image !== 'string' || !image || image.startsWith('data:image')) {
    return '';
  }
  return image;
}

function detailHref(item) {
  const source = item?.source;
  const mediaId = item?.media_id;
  const mediaType = item?.media_type;
  return source && mediaId && mediaType
    ? `/details/${source}/${mediaType}/${mediaId}`
    : '';
}

// Per-type accent colors: the payload does not carry media_type_colors, but the
// score distribution datasets carry the same config colors keyed by readable type.
export function typeColorsFromDistribution(distribution) {
  const colors = {};
  const datasets = Array.isArray(distribution?.datasets) ? distribution.datasets : [];
  datasets.forEach(dataset => {
    if (dataset?.label && dataset.background_color) {
      colors[dataset.label] = dataset.background_color;
    }
  });
  return colors;
}

function typeColor(colors, mediaType) {
  return colors[readableType(mediaType)] || '';
}

// Mirrors stats_activity heat levels via _statistics_level.
function levelFor(count) {
  const thresholds = [0, 3, 6, 9];
  for (let index = 0; index < thresholds.length; index += 1) {
    if (count <= thresholds[index]) return index;
  }
  return 4;
}

function shortDate(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

function highlightCard(entry, key, label, prefix) {
  if (!entry || (!entry.title && !entry.item?.title)) return null;
  const playedAt = entry.played_at || '';
  const dateLabel = playedAt ? `${prefix} ${shortDate(playedAt)}` : prefix;
  const mediaType = entry.media_type || entry.item?.media_type || '';
  return {
    key,
    label,
    title: entry.title || entry.item?.title || '',
    meta: mediaType ? readableType(mediaType) : '',
    date: dateLabel,
    image: artwork(entry.image),
    href: detailHref(entry.item),
  };
}

// Mirrors _statistics_highlights_model from the serialized highlight cards.
export function highlightsFromCards(cards) {
  if (!cards || typeof cards !== 'object') return [];
  const list = [
    highlightCard(cards.first_play, 'first', 'First Play', 'Played'),
    highlightCard(cards.last_play, 'last', 'Last Play', 'Played'),
  ];
  const todayCard = cards.today_card || {};
  const today = highlightCard(
    todayCard.entry,
    'today',
    todayCard.label || 'Today',
    todayCard.date_prefix || 'Played in',
  );
  if (today) {
    today.date = `${todayCard.date_prefix || 'Played in'} ${todayCard.year || ''}`.trim();
    list.push(today);
  }
  return list.filter(Boolean);
}

function summaryModel(row, mediaType, comparison = {}) {
  const totalMinutes = numberValue(row?.total_minutes);
  const start = row?.longest_streak_start || '';
  const end = row?.longest_streak_end || '';
  return {
    total: numberValue(row?.total),
    completed: numberValue(row?.completed),
    totalMinutes,
    totalHours: Math.round(totalMinutes / 60),
    totalDays: Math.floor(totalMinutes / 60 / 24),
    averageScore: row?.average_score === null || row?.average_score === undefined
      ? null
      : Math.round(numberValue(row.average_score) * 10) / 10,
    hasScore: Boolean(row?.has_score),
    mostActiveDay: row?.most_active_day || '',
    mostActiveDayLabel: row?.most_active_day || '',
    mostActiveDayPercentage: Math.round(numberValue(row?.most_active_day_percentage)),
    currentStreak: numberValue(row?.current_streak),
    currentStreakStart: row?.current_streak_start || '',
    currentStreakEnd: row?.current_streak_end || '',
    longestStreak: numberValue(row?.longest_streak),
    longestStreakStart: start,
    longestStreakEnd: end,
    longestStreakDates: start && end ? (start === end ? start : `${start} - ${end}`) : '',
    latestActivity: row?.latest_activity || '',
    activeDayCount: numberValue(row?.active_day_count),
    streakLive: Boolean(row?.streak_live),
    streakRangeEndDay: row?.streak_range_end_day ?? null,
    typeLabel: TYPE_LABELS[mediaType] || 'titles',
    typeFlavor: TYPE_FLAVORS[mediaType] || 'stories, ideas, and worlds',
    comparison,
    scoreSum: numberValue(row?.score_sum),
    scoreCount: numberValue(row?.score_count),
    weekdayMinutes: row?.weekday_minutes || [],
    activeRuns: row?.active_runs || [],
    streakEndDay: row?.streak_end_day,
    streakRangeEndDay: row?.streak_range_end_day,
    streakLive: Boolean(row?.streak_live),
  };
}

function heatmapModel(activity, mediaType) {
  const weeks = [];
  const calendarWeeks = Array.isArray(activity?.calendar_weeks) ? activity.calendar_weeks : [];
  calendarWeeks.forEach(week => {
    const days = (Array.isArray(week) ? week : []).map(day => {
      const future = Boolean(day?.future);
      const count = future
        ? 0
        : mediaType
          ? numberValue(day?.by_type?.[mediaType])
          : numberValue(day?.count);
      return {
        key: day?.date,
        count,
        level: future ? 0 : levelFor(count),
        future,
      };
    });
    weeks.push({ days });
  });
  const monthLabels = (Array.isArray(activity?.months) ? activity.months : [])
    .filter(([label]) => label)
    .map(([label, span]) => ({ label, span }));
  return {
    weeks,
    monthLabels,
    weekdayLabels: Array.isArray(activity?.weekday_labels) && activity.weekday_labels.length
      ? activity.weekday_labels
      : WEEKDAY_LABELS,
  };
}

function rhythmModel(weekdayHourData, mediaType) {
  const matrix = (mediaType ? weekdayHourData?.[mediaType] : weekdayHourData?.all) || [];
  return { matrix, weekdayLabels: WEEKDAY_LABELS };
}

function seriesModel(chart, fallbackColor) {
  if (!chart || typeof chart !== 'object') {
    return { labels: [], data: [], color: fallbackColor || DEFAULT_COLOR };
  }
  const datasets = Array.isArray(chart.datasets) ? chart.datasets : [];
  const dataset = datasets[0] || {};
  return {
    labels: Array.isArray(chart.labels) ? chart.labels : [],
    data: Array.isArray(dataset.data) ? dataset.data : [],
    color: dataset.color || dataset.background_color || fallbackColor || DEFAULT_COLOR,
  };
}

function chartFamily(payload, mediaType, colors) {
  return {
    rhythm: rhythmModel(payload.weekday_hour_chart_data, mediaType),
    heatmap: heatmapModel(payload.activity_data, mediaType),
    hoursByMonth: seriesModel(
      payload.combined_plays_charts?.by_month?.[mediaType || 'all'],
      mediaType ? typeColor(colors, mediaType) : DEFAULT_COLOR,
    ),
    hoursByWeekday: seriesModel(
      payload.combined_plays_charts?.by_weekday?.[mediaType || 'all'],
      mediaType ? typeColor(colors, mediaType) : DEFAULT_COLOR,
    ),
    hoursByTimeOfDay: seriesModel(
      payload.combined_plays_charts?.by_time_of_day?.[mediaType || 'all'],
      mediaType ? typeColor(colors, mediaType) : DEFAULT_COLOR,
    ),
  };
}

function overviewChartModel(key, title, chart, color) {
  const source = chart && typeof chart === 'object' ? chart : {};
  const datasets = Array.isArray(source.datasets) ? source.datasets : [];
  const dataset = datasets[0] || {};
  return {
    key,
    title,
    labels: Array.isArray(source.labels) ? source.labels : [],
    data: Array.isArray(dataset.data) ? dataset.data : [],
    color: dataset.background_color || color,
  };
}

// Mirrors _statistics_media_overview_models: only video games keep charts of
// their own.
export function overviewsFromPayload(payload, { showYearCharts = false } = {}) {
  const consumption = payload?.game_consumption || {};
  if (!consumption.has_data) return {};
  const colors = typeColorsFromDistribution(payload.score_distribution);
  const color = typeColor(colors, 'game') || DEFAULT_COLOR;
  const source = consumption.charts || {};
  const charts = [
    ['game-year', 'Game Hours by Year', 'by_year'],
    ['game-month', 'Game Hours by Month', 'by_month'],
    ['game-daily-average', 'Average Daily Playtime', 'by_daily_average'],
  ].filter(([, , name]) => showYearCharts || name !== 'by_year')
    .map(([key, title, name]) => overviewChartModel(key, title, source[name], color))
    .filter(chart => chart.labels.length);
  if (!charts.length) return {};
  return { game: { id: 'game', typeValue: 'game', typeLabel: 'Video Games', title: 'Activity Overview', charts } };
}

function compactHours(totalMinutes) {
  const minutes = Math.floor(numberValue(totalMinutes));
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h` : `${minutes}m`;
}

// Mirrors get_role_leaders from the top_talent payload.
export function talentFromTopTalent(topTalent, { roleSort = 'plays' } = {}) {
  const bySort = topTalent?.by_sort || {};
  const selectedSort = bySort[roleSort] ? roleSort : 'plays';
  const bucket = bySort[selectedSort] || {};
  const columns = [];
  [
    ['top_actors', 'actors', 'Actors'],
    ['top_actresses', 'actresses', 'Actresses'],
    ['top_directors', 'directors', 'Directors'],
    ['top_writers', 'writers', 'Writers'],
  ].forEach(([key, bucketName, label]) => {
    const entries = (Array.isArray(bucket[key]) ? bucket[key] : []).map((entry, index) => ({
      name: entry?.name || '',
      source: entry?.source || '',
      personId: String(entry?.person_id ?? ''),
      rank: index + 1,
      plays: numberValue(entry?.plays),
      titles: numberValue(entry?.unique_titles),
      time: entry?.watched_time || '',
      displayMetric: selectedSort === 'time'
        ? compactHours(entry?.watched_minutes)
        : selectedSort === 'titles'
          ? String(numberValue(entry?.unique_titles))
          : String(numberValue(entry?.plays)),
    }));
    if (entries.length) columns.push({ bucket: bucketName, label, entries });
  });

  return {
    roleLeaders: {
      title: 'Role Leaders',
      copy: 'The actors, directors and writers you return to most.',
      selected: selectedSort,
      sortOptions: [
        { value: 'plays', label: 'Plays' },
        { value: 'time', label: 'Time' },
        { value: 'titles', label: 'Titles' },
      ],
      columns,
    },
  };
}

// The server decides which media types the filter may offer; the summary keys
// are only the fallback for an older server.
function mediaTypeOptions(summaryStats, available) {
  const types = Array.isArray(available) && available.length
    ? available
    : Object.keys(summaryStats || {}).filter(key => key !== 'all');
  return types.map(type => ({ value: type, label: readableType(type) }));
}

// The Compare-to section: the server returns options, labels and per-type
// deltas; only row colours are added here from the chart palette.
function comparisonModel(comparison, colors) {
  if (!comparison || !Array.isArray(comparison.rows)) return {};
  return {
    title: comparison.title,
    copy: comparison.copy,
    selected: comparison.selected,
    options: comparison.options || [],
    rangeLabel: comparison.rangeLabel || '',
    rows: comparison.rows.map(row => ({ ...row, color: typeColor(colors, row.type) || undefined })),
  };
}

function summaryComparison(comparison, mediaType, currentRange) {
  if (!comparison) return {};
  if (!mediaType) return comparison.total || {};
  const row = (comparison.rows || []).find(item => item.type === mediaType);
  if (!row?.deltaLabel) return {};
  const periodLabel = comparison.total?.periodLabel || '';
  return {
    label: row.deltaLabel,
    state: row.state,
    periodLabel,
    details: row.comparisonLabel
      ? `${currentRange || 'Current period'}: ${row.currentLabel}\n${comparison.rangeLabel || periodLabel}: ${row.comparisonLabel}`
      : '',
  };
}

// The talent endpoint returns the web section's own models: role leaders plus
// the featured repeat player.
export function talentFromPayload(payload) {
  const talent = payload?.talent;
  return talent && typeof talent === 'object' ? talent : null;
}

export function featuredFromPerson(person) {
  if (!person || typeof person !== 'object') return null;
  const image = String(person.image || '');
  return {
    name: person.name || '',
    image: image && !/none\.svg$/.test(image) ? image : '',
    uniqueTitles: numberValue(person.unique_titles),
    uniqueMovies: numberValue(person.unique_movies),
    uniqueGames: numberValue(person.unique_games),
    uniqueShows: numberValue(person.unique_shows),
    pctOfLibrary: numberValue(person.pct_of_library),
    knownFor: (person.known_for_pills || []).map(pill => ({ label: pill.label })),
    source: person.source || '',
    personId: String(person.person_id ?? ''),
  };
}

// Map the /api/v1/statistics/overview payload into the shared StatisticsView
// models, mirroring the server's own _build_statistics_react_props. Only data
// the payload carries is mapped; comparison and taste sections have no payload
// source and stay empty.
export function statisticsModelFromPayload(payload, selectedTypes = [], options = {}) {
  const stats = payload?.statistics || payload || {};
  const selected = Array.isArray(selectedTypes) ? selectedTypes : [];
  const summaryStats = stats.summary_stats_by_type || {};
  const colors = typeColorsFromDistribution(stats.score_distribution);

  const mediaType = selected.length === 1 ? selected[0] : null;
  const activeSummary = mediaType
    ? summaryStats[mediaType] || summaryStats.all || {}
    : summaryStats.all || {};
  const highlightsByType = stats.history_highlights_by_type || {};
  const activeHighlights = mediaType
    ? highlightsByType[mediaType] || stats.history_highlights
    : stats.history_highlights;

  const overviewsByType = overviewsFromPayload(stats, {
    showYearCharts: !payload?.range?.range_name || payload?.range?.range_name === 'All Time',
  });
  const overviewItems = selected.length
    ? selected.map(type => overviewsByType[type]).filter(Boolean)
    : Object.values(overviewsByType);

  return {
    summary: selected.length > 1
      ? mergeSummary(selected.filter(type => summaryStats[type]).map(type => summaryModel(summaryStats[type], type)))
      : summaryModel(activeSummary, mediaType || 'all', summaryComparison(payload?.comparison, mediaType, payload?.range?.label)),
    insights: payload?.insights,
    highlights: highlightsFromCards(activeHighlights),
    highlightGoals: payload?.highlightGoals || {},
    rankings: stats.rankings || {},
    mediaStory: stats.media_story || {},
    // Every type's own charts, so the activity row can combine a multi-type
    // filter the way the web does.
    activity: {
      all: chartFamily(stats, null, colors),
      types: Object.fromEntries(Object.keys(summaryStats).filter(type => type !== 'all')
        .map(type => [type, chartFamily(stats, type, colors)])),
      dailyHours: stats.daily_hours_by_media_type || {},
    },
    comparison: comparisonModel(payload?.comparison, colors),
    overviews: overviewItems,
    talent: talentFromTopTalent(stats.top_talent, {
      roleSort: options.roleSort,
    }),
    mediaTypeOptions: mediaTypeOptions(summaryStats, payload?.media_types?.available),
    selectedMediaTypes: payload?.media_types?.selected || null,
    building: Boolean(payload?.building),
    refreshing: Boolean(payload?.refreshing),
    rangeStale: Boolean(payload?.range_stale),
    scaleMax: stats.score_distribution?.scale_max || 10,
    rangeDays: numberValue(payload?.range?.days),
    rangeName: payload?.range?.range_name || '',
    range: {
      name: payload?.range?.range_name || '',
      startDate: String(payload?.range?.start_date || '').slice(0, 10),
      endDate: String(payload?.range?.end_date || '').slice(0, 10),
      label: payload?.range?.label || '',
    },
  };
}

// The native feature boundary calls the scoped statistics endpoints through the
// authenticated session facade. Presentation receives plain models and complete
// action results; credentials, CSRF, base URLs and error handling stay in the
// request adapter behind this contract.
export function createRemoteStatisticsActions(request) {
  const patchPreferences = body => request(PREFERENCES_PATH, { method: 'PATCH', body });
  const rangeQuery = ({ rangeName, startDate, endDate, compare } = {}) => ({
    range_name: rangeName,
    start_date: rangeName ? undefined : startDate,
    end_date: rangeName ? undefined : endDate,
    compare,
  });
  return {
    mode: 'server',
    // With no range the server answers with the account's default range.
    // lean leaves each streak type's ranked rows out (tens of megabytes on a long
    // video or music history); loadStreakRankings reads them when a type is opened.
    loadModel(range = {}) {
      return request(OVERVIEW_PATH + queryString({ ...rangeQuery(range), lean: 1 }));
    },
    loadStreakRankings(range = {}, kind) {
      return request(STREAK_RANKINGS_PATH + queryString({ ...rangeQuery(range), kind }));
    },
    loadTalent(range = {}) {
      return request(TALENT_PATH + queryString(rangeQuery(range)));
    },
    // The finished text or CSV document for the range and media filter on screen.
    loadExport({ rangeName, startDate, endDate, mediaTypes = [], format = 'text' } = {}) {
      return request(EXPORT_PATH + queryString({
        range_name: rangeName,
        start_date: rangeName ? undefined : startDate,
        end_date: rangeName ? undefined : endDate,
        media_type: mediaTypes.join(','),
        format,
      }));
    },
    loadPreferences() {
      return request(PREFERENCES_PATH);
    },
    saveDisplayPreferences(values = {}) {
      return patchPreferences(values);
    },
    saveMediaTypes({ mediaTypes = [] }) {
      return patchPreferences({ media_types: mediaTypes });
    },
    saveCompareMode({ compareMode }) {
      return patchPreferences({ compare_mode: compareMode });
    },
    saveDefaultRange({ rangeName }) {
      return patchPreferences({ default_range: rangeName });
    },
    saveActivityChoice({ key, value }) {
      return patchPreferences({ [key]: value });
    },
    saveTopTalentSort({ sortBy }) {
      return patchPreferences({ top_talent_sort_by: sortBy });
    },
    selectFeaturedPerson({ source, personId, rangeName, startDate, endDate, sortBy } = {}) {
      return request(FEATURED_PERSON_PATH, {
        method: 'POST',
        body: {
          person_source: source,
          person_id: personId,
          sort_by: sortBy,
          ...(rangeName ? { range_name: rangeName } : { start_date: startDate, end_date: endDate }),
        },
      });
    },
    requestRefresh({ rangeName } = {}) {
      return request(REFRESH_PATH, {
        method: 'POST',
        form: { range_name: rangeName },
      });
    },
    loadRefreshStatus({ rangeName } = {}) {
      return request(REFRESH_PATH + queryString({ range_name: rangeName }));
    },
  };
}

function queryString(params = {}) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, value);
    }
  });
  const value = search.toString();
  return value ? `?${value}` : '';
}

export function createLocalStatisticsActions(reason) {
  return {
    mode: 'local',
    reason,
    loadModel: async () => null,
    loadTalent: async () => null,
    loadExport: async () => null,
    loadPreferences: async () => null,
    saveMediaTypes: async () => ({ local: true }),
    saveCompareMode: async () => ({ local: true }),
    saveDefaultRange: async () => ({ local: true }),
    saveActivityChoice: async () => ({ local: true }),
    saveTopTalentSort: async () => ({ local: true }),
    selectFeaturedPerson: async () => ({ local: true }),
    requestRefresh: async () => ({ local: true, reason }),
  };
}

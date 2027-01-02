// Pure detail-page model mapping shared by the native detail screen and its
// tests. All server access stays in detailTransport.js.
import { METADATA_PROVIDER_ALIASES } from '../../../frontend/ui/floppyIdentity.js';
import { formatUserDate, formatUserDateTime } from './userDate.js';
import { resolveServerUrl } from '../../../frontend/ui/serverUrl.js';

export { resolveServerUrl };


export function normalizeApiIdentity(raw, extras = {}) {
  if (!raw) return null;
  const mediaType = extras.mediaType || raw.mediaType || raw.media_type;
  const mediaId = raw.mediaId ?? raw.media_id;
  if (!mediaType || !raw.source || mediaId == null) return null;
  const season = raw.seasonNumber ?? raw.season_number;
  const episode = raw.episodeNumber ?? raw.episode_number;
  const libraryMediaType = raw.libraryMediaType || raw.library_media_type
    || (raw.parent_media_type === 'anime' ? 'anime' : undefined);
  return {
    ...extras,
    mediaType,
    source: raw.source,
    mediaId: String(mediaId),
    ...(season != null ? { seasonNumber: Number(season) } : {}),
    ...(episode != null ? { episodeNumber: Number(episode) } : {}),
    ...(libraryMediaType ? { libraryMediaType } : {}),
  };
}

export function collectionCopySummary(entry) {
  return [entry?.media_type, entry?.resolution, entry?.hdr, entry?.is_3d ? '3D' : '']
    .filter(Boolean)
    .join(' \u00b7 ');
}

const STATUS_LABELS = {
  0: 'Planning',
  1: 'In progress',
  2: 'Paused',
  3: 'Completed',
  4: 'Dropped',
};

export function statusLabel(code) {
  if (code == null) return '';
  if (typeof code === 'string') {
    return STATUS_LABELS[Object.keys(STATUS_LABELS).find(key => STATUS_LABELS[key] === code)] || code;
  }
  return STATUS_LABELS[code] || '';
}

function asArray(value) {
  if (Array.isArray(value)) return value.filter(Boolean);
  return value ? [String(value)] : [];
}

function yearOf(value) {
  const text = String(value || '');
  const match = text.match(/^(\d{4})/);
  return match ? match[1] : '';
}

function dateLabel(value) {
  return formatUserDate(value);
}

function hasValue(value) {
  return value !== undefined && value !== null && value !== '';
}

const SEASONED_TYPES = new Set(['tv', 'season', 'episode']);

function withCoordinates(base, season, episode) {
  const identity = { ...base };
  if (!SEASONED_TYPES.has(base.mediaType) || !hasValue(season) || Number.isNaN(Number(season))) {
    return identity;
  }
  identity.seasonNumber = Number(season);
  identity.mediaType = hasValue(episode) && !Number.isNaN(Number(episode)) ? 'episode' : 'season';
  if (identity.mediaType === 'episode') identity.episodeNumber = Number(episode);
  return identity;
}

/**
 * Resolve the provider identity a detail page needs from any item shape the
 * app navigates with: a card model (identity or href), a library row
 * (nested item), a search result, or a calendar release (web href). Season and
 * episode coordinates survive so season and episode pages address themselves.
 */
export function identityFromItem(item) {
  if (!item) return null;
  const identity = item.identity;
  if (identity && identity.mediaId && identity.source && identity.mediaType) {
    return withCoordinates(
      { mediaType: identity.mediaType, source: identity.source, mediaId: identity.mediaId },
      identity.seasonNumber,
      identity.episodeNumber,
    );
  }
  const nested = item.item;
  if (nested && nested.media_id && nested.source && nested.media_type) {
    return withCoordinates(
      { mediaType: nested.media_type, source: nested.source, mediaId: nested.media_id },
      nested.season_number,
      nested.episode_number,
    );
  }
  if (item.mediaId && item.source && item.mediaType) {
    return withCoordinates(
      { mediaType: item.mediaType, source: item.source, mediaId: item.mediaId },
      item.seasonNumber,
      item.episodeNumber,
    );
  }
  if (item.media_id && item.source && item.media_type) {
    return withCoordinates(
      { mediaType: item.media_type, source: item.source, mediaId: item.media_id },
      item.season_number,
      item.episode_number,
    );
  }
  // Card models carry the web detail URL, which may sit behind a base path
  // (for example the /dw development prefix), so match /details/ anywhere.
  const href = String(item.href || item.url || '').split(/[?#]/)[0];
  const match = href.match(/\/details\/([^/]+)\/([^/]+)\/([^/]+)/);
  if (!match) return null;
  const rest = href.slice(href.indexOf(match[0]) + match[0].length);
  const coordinates = rest.match(/\/season\/(\d+)(?:\/episode\/(\d+))?/);
  return withCoordinates(
    { source: match[1], mediaType: match[2], mediaId: match[3] },
    coordinates ? coordinates[1] : null,
    coordinates ? coordinates[2] : null,
  );
}

export function identityKey(identity) {
  if (!identity) return '';
  return [
    identity.mediaType,
    identity.source,
    identity.mediaId,
    identity.seasonNumber ?? '',
    identity.episodeNumber ?? '',
  ].join('|');
}

/** API path for one item; seasons and episodes live under the tv routes. */
export function mediaPath(identity) {
  const { mediaType, source, mediaId, seasonNumber, episodeNumber } = identity || {};
  const coordinated = mediaType === 'season' || mediaType === 'episode' || mediaType === 'tv';
  let path = `/api/v1/media/${encodeURIComponent(coordinated ? 'tv' : mediaType)}`
    + `/${encodeURIComponent(source)}`
    + `/${encodeURIComponent(mediaId)}`;
  if (coordinated && seasonNumber != null) path += `/${encodeURIComponent(seasonNumber)}`;
  if (coordinated && episodeNumber != null && (mediaType === 'episode' || mediaType === 'tv')) path += `/${encodeURIComponent(episodeNumber)}`;
  return path;
}

/**
 * Shows and seasons have a "Your Progress" card, and so does a grouped anime
 * show (a TV row filed as anime). MAL anime is a flat row with no seasons.
 */
export function hasProgressCard(identity) {
  if (identity?.mediaType === 'anime') return ['tmdb', 'tvdb'].includes(identity.source);
  return identity?.mediaType === 'tv' || identity?.mediaType === 'season';
}

/** Path of the show/season rewatch state and actions, mirroring progress-card. */
export function rewatchActionPath(identity) {
  const animeChild = identity?.libraryMediaType === 'anime'
    && ['season', 'episode'].includes(identity?.mediaType);
  return `${mediaPath(identity)}/rewatch/${animeChild ? '?library_media_type=anime' : ''}`;
}

export function detailScopeParams(identity) {
  const params = new URLSearchParams();
  if (identity.publicView) params.set('public_view', '1');
  if (identity.publicList) params.set('public_list', identity.publicList);
  const kind = identity.detailType || (['season', 'episode'].includes(identity.mediaType) ? identity.mediaType : null);
  if (kind) params.set('detail_type', kind);
  if (identity.seasonNumber != null) params.set('season_number', String(identity.seasonNumber));
  if (identity.episodeNumber != null) params.set('episode_number', String(identity.episodeNumber));
  if (identity.mediaType === 'anime' || identity.libraryMediaType === 'anime') params.set('library_media_type', 'anime');
  return params;
}

export function buildSessionQuery({
  mediaType, detailType, mediaId, source, seasonNumber, episodeNumber,
  albumId, podcastShowId, floppyKind, floppyId, preferFloppyOnly = false,
}) {
  if (preferFloppyOnly && mediaType === 'episode' && floppyKind === 'episode' && floppyId) {
    return { floppy_kind: 'episode', floppy_id: floppyId };
  }
  if (albumId) return { album: albumId };
  if (podcastShowId) return { media_type: 'podcast', podcast_show: podcastShowId };
  if (!mediaType) return null;
  const query = {
    media_type: ['season', 'episode'].includes(mediaType) || ['season', 'episode'].includes(detailType)
      ? 'tv' : mediaType,
  };
  if (mediaId != null && mediaId !== '') query.media_id = mediaId;
  if (source != null && source !== '') query.source = source;
  if (seasonNumber != null) query.season_number = seasonNumber;
  if (episodeNumber != null) query.episode_number = episodeNumber;
  if (floppyKind === 'episode' && floppyId) {
    query.floppy_kind = 'episode';
    query.floppy_id = floppyId;
  }
  if (mediaType === 'game' || mediaType === 'boardgame') query.logging_style = 'sessions';
  return query;
}

export function activitySessionQuery(identity) {
  if (identity.musicKind === 'album') return { album: identity.musicId };
  if (identity.podcastId) return { media_type: 'podcast', podcast_show: identity.podcastId };
  if (!identity.mediaType || !identity.mediaId || !identity.source) return null;
  return buildSessionQuery(identity);
}

export function seasonEpisodesPath(identity, seasonNumber) {
  return `/api/v1/media/tv/${encodeURIComponent(identity.source)}`
    + `/${encodeURIComponent(identity.mediaId)}`
    + `/${encodeURIComponent(seasonNumber)}/episodes/`;
}

/**
 * Query entries for a child-list sort (issue #1958): the shared catalog
 * keys the server advertises, or none when the list keeps its canonical
 * order. The server resolves and validates; this only carries the keys.
 */
export function childSortParams(sort, direction) {
  if (!sort) return [];
  const params = [['sort', String(sort)]];
  if (direction === 'asc' || direction === 'desc') params.push(['direction', direction]);
  return params;
}

/** The server-declared sort options echoed on a child-list payload. */
export function childSortFromPayload(payload) {
  return {
    sorts: Array.isArray(payload?.sorts) ? payload.sorts : [],
    sort: payload?.sort || null,
    direction: payload?.direction || null,
  };
}

/** Path of one episode watch action (`watch` or `drop`) or its score. */
export function episodeActionPath(identity, action) {
  return `/api/v1/media/tv/${encodeURIComponent(identity.source)}`
    + `/${encodeURIComponent(identity.mediaId)}`
    + `/${encodeURIComponent(identity.seasonNumber)}`
    + `/episodes/${encodeURIComponent(identity.episodeNumber)}/${action}/`
    + (identity.libraryMediaType === 'anime' ? '?library_media_type=anime' : '');
}

function episodeIdentity(identity, seasonNumber, episodeNumber) {
  return {
    mediaType: 'episode',
    source: identity.source,
    mediaId: identity.mediaId,
    seasonNumber: Number(seasonNumber),
    episodeNumber: Number(episodeNumber),
    ...(identity.libraryMediaType ? { libraryMediaType: identity.libraryMediaType } : {}),
  };
}

function watchedSummary(row) {
  if (typeof row.watched === 'boolean') {
    return row.watched ? ['Watched', dateLabel(row.last_watched_at)].filter(Boolean).join(' ') : '';
  }
  const status = statusLabel(row.status);
  if (row.end_date) {
    const date = dateLabel(row.end_date);
    return date ? `Watched ${date}` : 'Watched';
  }
  return status || '';
}

/**
 * Map the season rows from a media detail payload (`related.seasons`) to the
 * season model the shared DetailChildren renders.
 */
export function seasonsFromDetail(detail, identity) {
  const rows = detail?.related?.seasons;
  if (!Array.isArray(rows)) return [];
  return rows.map(row => {
    const item = row.item || {};
    const number = item.season_number;
    const progress = row.progress == null ? 0 : Number(row.progress);
    const total = row.episodes_left != null
      ? progress + Number(row.episodes_left)
      : null;
    return {
      key: `season-${number}`,
      number,
      title: item.title || `Season ${number}`,
      statusLabel: statusLabel(row.status),
      countLabel: total == null ? String(progress) : `${progress}/${total}`,
      image: item.image || '',
      score: row.score == null ? null : Number(row.score),
      percent: total ? Math.round((progress / total) * 100) : null,
      identity: {
        mediaType: 'season',
        source: item.source || identity.source,
        mediaId: item.media_id || identity.mediaId,
        seasonNumber: number,
        title: item.title,
      },
      href: item.url || '',
      progress,
      total,
    };
  });
}

/**
 * Map one page of the season episodes endpoint to the episode rows the
 * shared DetailChildren renders.
 */
/** The issues endpoint as the native "Issues" cards read it. */
export function issuesFromPayload(payload, identity) {
  const pagination = payload?.pagination || {};
  return {
    total: Number(pagination.total) || 0,
    rows: (payload?.results || []).map(issue => ({
      key: `issue-${issue.media_id}`,
      title: issue.title || 'Unknown',
      subtitle: `Issue #${issue.issue_number}${issue.cover_date ? ` \u00b7 ${issue.cover_date}` : ''}`,
      image: issue.image || '',
      read: Boolean(issue.read),
      identity: { mediaType: 'comicissue', source: issue.source || identity.source, mediaId: String(issue.media_id) },
    })),
  };
}

/** The web episode runtime: "59m", or "1h 0m" from an hour up. */
function episodeRuntime(minutes) {
  if (typeof minutes === 'string' && /[hm]/i.test(minutes)) return minutes;
  const total = Number(minutes);
  if (!Number.isFinite(total) || total <= 0) return '';
  return total >= 60 ? `${Math.floor(total / 60)}h ${Math.round(total % 60)}m` : `${total}m`;
}

export function episodesFromPayload(payload, identity, seasonNumber) {
  const rows = Array.isArray(payload) ? payload : payload?.results || [];
  return rows.map(row => {
    const item = row.item || {};
    const number = row.display_episode_number ?? item.episode_number;
    const airDate = formatUserDate(row.air_date || item.release_datetime);
    const hasWatchState = typeof row.watched === 'boolean';
    const watched = hasWatchState ? row.watched : Boolean(row.end_date) || statusLabel(row.status) === 'Completed';
    const lastWatch = dateLabel(hasWatchState ? row.last_watched_at : row.end_date);
    const count = row.watch_count;
    const watchesLabel = Number.isInteger(count) && count > 0 ? `${count}\u00d7 watched` : 'Watched';
    const scaleMax = Number(row.scale_max || row.scaleMax || payload?.scale_max) || 10;
    return {
      key: `episode-${item.source || identity.source}-${item.season_number ?? seasonNumber}-${item.episode_number}`,
      number,
      code: `E${number}`,
      title: item.title || `Episode ${number}`,
      image: item.image ? { src: item.image } : null,
      dateLabel: hasWatchState ? airDate : dateLabel(row.end_date || item.release_datetime),
      airDate,
      subtitle: [`Episode ${number}`, airDate, episodeRuntime(row.runtime ?? item.runtime_minutes)]
        .filter(Boolean).join(' \u2022 '),
      overview: row.overview || item.synopsis || 'No synopsis available.',
      collected: Boolean(row.collected),
      endedLabel: watched && lastWatch ? `Ended: ${lastWatch}` : '',
      playsLabel: watched ? watchesLabel : '',
      runtime: episodeRuntime(row.runtime ?? item.runtime_minutes),
      watched,
      score: Object.hasOwn(row, 'display_score') ? row.display_score
        : row.score == null ? null : Number(row.score) * scaleMax / 10,
      scaleMax,
      canWatch: row.can_watch !== false,
      canCollect: Boolean(row.can_collect),
      canRate: row.can_rate !== false,
      canList: row.can_list !== false,
      history: { summary: watchedSummary(row) },
      identity: {
        ...episodeIdentity({ ...identity, source: item.source || identity.source, mediaId: item.media_id || identity.mediaId }, item.season_number ?? seasonNumber, item.episode_number),
        ...(item.floppy_kind === 'episode' && item.floppy_id ? { floppyKind: 'episode', floppyId: item.floppy_id } : {}),
      },
      href: item.url || '',
    };
  });
}

function watchProviders(source) {
  const providers = source?.watch_providers;
  if (!providers || typeof providers !== 'object') return [];
  return Object.entries(providers)
    .filter(([, value]) => Array.isArray(value) && value.length)
    .map(([market, names]) => ({ market: String(market).toUpperCase(), names: names.map(String) }));
}

function consumptionRows(state, detail) {
  const fromState = state && Array.isArray(state.consumptions) ? state.consumptions : null;
  if (fromState) return fromState;
  return Array.isArray(detail?.consumptions) ? detail.consumptions : [];
}

/**
 * Build the tracking summary values from a /state/ payload. Returns null when
 * the item is untracked. `first` is the latest entry, as the API orders them.
 */
export function trackingFromState(state, detail) {
  const rows = consumptionRows(state, detail);
  const tracked = state ? Boolean(state.tracked) : Boolean(detail?.tracked);
  if (!tracked) return null;
  const consumption = rows[0] || {};
  const tracking = {
    id: consumption.consumption_id ?? null,
    status: statusLabel(consumption.status),
    score: consumption.score == null ? null : Number(consumption.score),
    progress: consumption.progress == null ? null : Number(consumption.progress),
    startDate: dateLabel(consumption.start_date),
    endDate: dateLabel(consumption.end_date),
    notes: String(consumption.notes || ''),
    reviewVisibility: consumption.review_visibility || 'private',
    reviewContainsSpoilers: Boolean(consumption.review_contains_spoilers),
    reviewUrl: consumption.review_url || '',
  };
  if (consumption.progress_volumes != null) {
    tracking.progressVolumes = Number(consumption.progress_volumes);
  }
  return tracking;
}

/** Bounded repeat entries, with exact instance identities for editing. */
export function trackingEntriesFromPayload(payload = {}) {
  const entries = (payload.tracking_entries || []).map(entry => {
    const scaleMax = Number(entry.scale_max) || 10;
    const score = entry.display_score;
    const progress = entry.formatted_progress ?? entry.completed_episode_count ?? entry.progress;
    const chapterLabel = progress == null ? '' : `${progress}${entry.max_progress ? `/${entry.max_progress}` : ''}`;
    const volumes = entry.progress_volumes;
    const volumeLabel = volumes == null ? '' : `Vol. ${volumes}${entry.max_progress_volumes ? `/${entry.max_progress_volumes}` : ''}`;
    return {
      id: String(entry.id),
      scoreLabel: score == null ? '' : `${score}${scaleMax === 5 ? '/5' : ''}`,
      statusLabel: statusLabel(entry.status),
      progressLabel: [chapterLabel, volumeLabel].filter(Boolean).join(' · '),
      progressVolumes: volumes == null ? null : Number(volumes),
      maxProgressVolumes: entry.max_progress_volumes == null ? null : Number(entry.max_progress_volumes),
      startedLabel: formatUserDate(entry.start_date),
      finishedLabel: formatUserDate(entry.end_date),
      notes: entry.notes || '',
      reviewVisibility: entry.review_visibility || 'private',
      reviewContainsSpoilers: Boolean(entry.review_contains_spoilers),
      reviewUrl: entry.review_url || '',
      editable: Boolean(entry.can_edit),
      identity: { ...entry.identity, mediaType: entry.media_type || entry.identity?.detailType || entry.identity?.mediaType,
        ...(entry.identity?.mediaType === 'anime' ? { libraryMediaType: 'anime' } : {}) },
    };
  });
  return { entries, count: payload.tracking_entries_count ?? entries.length, hasMore: Boolean(payload.tracking_entries_has_more) };
}

/** Notes written on any play, newest first, as the web "Your Notes" section. */
export function notesFromConsumptions(rows) {
  return (rows || [])
    .filter(row => row && String(row.notes || '').trim())
    .map(row => ({
      id: String(row.consumption_id),
      text: String(row.notes),
      date: dateLabel(row.end_date || row.progressed_at || row.created),
      reviewVisibility: row.review_visibility || 'private',
      reviewContainsSpoilers: Boolean(row.review_contains_spoilers),
      reviewUrl: row.review_url || '',
    }));
}

/** Play history rows for the page history section. */
export function historyFromConsumptions(rows, mediaType) {
  return (rows || []).map(row => {
    const start = dateLabel(row.start_date);
    const end = dateLabel(row.end_date);
    const range = start && end && start !== end ? `${start} - ${end}` : (end || start);
    // A video's progress is a position in seconds, and its history already says it as time.
    const progress = mediaType === 'video' ? null : row.progress;
    return {
      id: String(row.consumption_id),
      title: statusLabel(row.status) || 'Play',
      detail: [
        progress != null && progress !== '' ? `Progress ${progress}` : '',
        row.score != null ? `Score ${Number(row.score)}` : '',
      ].filter(Boolean).join(' · '),
      date: range || dateLabel(row.created),
    };
  });
}

function plural(count, one, many) {
  return count === 1 ? one : many.replace('%s', String(count));
}

const PROGRESS_LINE_TYPES = new Set(['tv', 'season', 'anime', 'manga', 'book', 'comic']);

const ACTIVITY_VERBS = {
  movie: 'Watched',
  tv: 'Watched',
  season: 'Watched',
  episode: 'Watched',
  anime: 'Watched',
  manga: 'Read',
  book: 'Read',
  comic: 'Read',
  game: 'Played',
  boardgame: 'Played',
  music: 'Listened',
  podcast: 'Listened',
};

function runtimeText(minutes) {
  const total = Number(minutes);
  if (!Number.isFinite(total) || total <= 0) return '';
  const hours = Math.floor(total / 60);
  const rest = Math.round(total % 60);
  if (!hours) return `${rest}min`;
  return rest ? `${hours}h ${rest}min` : `${hours}h`;
}

/**
 * The activity line under the title: "1h 58min (Watched once)". Mirrors the
 * web subtitle's runtime plus play count; empty when there is neither.
 */
export function activityLine({ mediaType, runtime, plays, progress, maxProgress }) {
  if (PROGRESS_LINE_TYPES.has(mediaType)) {
    // The web subtitle for these types prints the tracked progress, with the
    // total for shows and the reading types, instead of a play count.
    if (progress == null || progress === '') return '';
    const withTotal = mediaType !== 'season' && maxProgress
      && !(['tv', 'book', 'manga', 'comic'].includes(mediaType) && Number(progress) === 0);
    return `Progress: ${progress}${withTotal ? `/${maxProgress}` : ''}`;
  }
  const verb = ACTIVITY_VERBS[mediaType] || 'Played';
  const count = plays || 0;
  const played = count
    ? `${verb} ${plural(count, 'once', '%s times')}`
    : '';
  if (runtime && played) return `${runtime} (${played})`;
  return runtime || played;
}

/**
 * A show's hero line with the watched time in front, as the web prints it:
 * "Progress: 4/6" becomes "2h 48min (4/6)". Unchanged without a watched time.
 */
export function activityLineWithWatched(line, watched) {
  if (!watched) return line || '';
  const progress = String(line || '').replace(/^Progress:\s*/, '');
  return progress ? `${watched} (${progress})` : watched;
}

/** The phone hero subtitle, in the same order as detail_activity_subtitle.html. */
export function detailHeaderText(activity, details = {}) {
  const metadata = details || {};
  const mobileMeta = [
    yearOf(metadata.year || metadata.start_year || metadata.release_date || metadata.first_air_date),
    metadata.runtime,
  ].filter(hasValue).join(' · ');
  // The cover header puts the year and runtime on the activity line; the backdrop header does not.
  const headerMeta = mobileMeta;
  if (!activity) return { activityText: '', mobileMeta, headerMeta };

  const primary = String(activity.primary_text || '').trim();
  const duration = String(activity.duration_text || '').trim();
  const start = formatUserDate(activity.date_start);
  const end = formatUserDate(activity.date_end);
  const dates = start && end
    ? (activity.collapse_same_day || start === end ? start : `${start} - ${end}`)
    : start || end;
  const activityText = [dates, duration].filter(Boolean).join(' • ') || primary;
  if (!activityText) return { activityText: '', mobileMeta, headerMeta };
  return { activityText, mobileMeta: '', headerMeta };
}

function activityDates(rows, label = dateLabel) {
  const dated = (rows || []).filter(row => row.end_date || row.start_date);
  if (!dated.length) return '';
  const ends = dated.map(row => String(row.end_date || row.start_date)).sort();
  const first = label(dated.map(row => String(row.start_date || row.end_date)).sort()[0]);
  const last = label(ends[ends.length - 1]);
  if (!first || !last) return first || last;
  return first === last ? first : `${first} - ${last}`;
}

const DETAIL_ORDER = [
  'release_date', 'first_air_date', 'last_air_date', 'air_date', 'runtime', 'total_runtime',
  'format', 'status', 'seasons', 'episodes', 'certification', 'country', 'languages',
  'studios', 'authors', 'publisher', 'isbn', 'number_of_pages', 'platforms', 'developers',
  'publishers', 'designers', 'players', 'playtime', 'min_age', 'year', 'budget', 'revenue',
];
const DETAIL_LABELS = {
  release_date: 'Release Date',
  first_air_date: 'AIR DATES',
  last_air_date: 'Last Air Date',
  air_date: 'Air Date',
  runtime: 'RUNTIME',
  total_runtime: 'RUNTIME',
  number_of_pages: 'Number Of Pages',
  start_date: 'Start Date',
  end_date: 'End Date',
  min_age: 'Minimum Age',
};

const DATE_DETAIL_KEYS = new Set(['release_date', 'last_air_date', 'air_date', 'start_date', 'end_date', 'publish_date']);

function humanize(key) {
  if (DETAIL_LABELS[key]) return DETAIL_LABELS[key];
  // The web card title-cases the provider's key.
  return key.replace(/_/g, ' ').replace(/\b\w/g, char => char.toUpperCase());
}

function detailValue(value) {
  if (Array.isArray(value)) {
    const parts = value.map(entry => (typeof entry === 'object' ? '' : String(entry))).filter(Boolean);
    return parts.join(', ');
  }
  if (value && typeof value === 'object') return '';
  return hasValue(value) ? String(value) : '';
}

/**
 * The "Details" card rows. Uses the detail payload's `details` block and falls
 * back to the stored metadata projection when the provider detail is missing.
 */
export function detailRows(detail, fields) {
  const source = { ...(detail?.details || {}) };
  const seasons = Number(source.seasons);
  // These are API serialization helpers; web provider details keep them outside the card.
  delete source.last_episode_season;
  delete source.next_episode_season;
  // The web card prints "runtime" as "2h 16min", prints "total_runtime" as the provider gave it,
  // and keeps one RUNTIME row (the total wins).
  if (typeof source.runtime === 'string') source.runtime = source.runtime.replace(/(\d)m$/, '$1min');
  if (!Object.keys(source).length && fields) {
    if (fields.release_datetime) source.release_date = String(fields.release_datetime).slice(0, 10);
    if (fields.runtime_minutes) source.runtime = runtimeText(fields.runtime_minutes);
    source.format = fields.format;
    source.status = fields.status;
    source.country = fields.country;
    source.languages = fields.languages;
    source.studios = fields.studios;
  }
  if (hasValue(fields?.total_runtime)) source.total_runtime = fields.total_runtime;
  if (hasValue(source.total_runtime)) delete source.runtime;
  if (!hasValue(source.runtime) && !hasValue(source.total_runtime) && fields?.runtime_minutes) {
    source.runtime = runtimeText(fields.runtime_minutes);
  }
  // The web card prints one "AIR DATES" row for a show's first and last air date.
  if (hasValue(source.first_air_date)) {
    const first = formatUserDate(source.first_air_date) || detailValue(source.first_air_date);
    const last = hasValue(source.last_air_date) ? (formatUserDate(source.last_air_date) || '') : '';
    source.first_air_date = last ? `${first} \u2013 ${last}` : first;
  }
  delete source.last_air_date;
  if (detail?.media_type === 'anime' && !hasValue(source.total_runtime)) {
    // The web card multiplies the episode length by the episode count.
    const each = Number(String(source.runtime || '').replace(/[^0-9.]/g, ''));
    const count = Number(source.episodes);
    if (each > 0 && count > 0) {
      source.total_runtime = runtimeText(each * count);
      delete source.runtime;
    }
  }
  if (['tv', 'anime', 'season'].includes(detail?.media_type)) {
    // The web card folds the episode count into the runtime row and has no season row.
    const episodes = Number(source.episodes);
    delete source.seasons;
    delete source.episodes;
    const runtimeKey = hasValue(source.total_runtime) ? 'total_runtime' : 'runtime';
    if (episodes > 0 && (detail.media_type !== 'season' || hasValue(source[runtimeKey]))) {
      const count = `${episodes} episode${episodes === 1 ? '' : 's'}`;
      // A runtime key the provider left empty reads "Unknown"; with no key at all only the count shows.
      const lead = hasValue(source[runtimeKey]) ? source[runtimeKey] : (runtimeKey in source ? 'Unknown' : '');
      source[runtimeKey] = lead ? `${lead} \u00b7 ${count}` : count;
    }
  }
  // The web card lists the provider's keys in the provider's order, and keeps
  // Studios for its own section. Without provider details the known order applies.
  const studiosLinked = Boolean(detail?.studios?.length);
  let keys = Object.keys(source).filter(key => !(studiosLinked && (key === 'studios' || key === 'companies'))
    && (DETAIL_ORDER.includes(key) || !/(_id|_ids|crew|guest_stars|number|type|game_lengths)$/.test(key)));
  const provided = [...new Set(Object.keys(detail?.details || {}).map(key =>
    key === 'runtime' && hasValue(source.total_runtime) ? 'total_runtime' : key))];
  if (provided.length) {
    const known = provided.filter(key => keys.includes(key));
    const added = keys.filter(key => !provided.includes(key));
    const anchor = known.findIndex(key => ['release_date', 'first_air_date', 'status'].includes(key));
    keys = [...known];
    keys.splice(anchor + 1, 0, ...added);
  } else {
    keys = [...DETAIL_ORDER.filter(key => keys.includes(key)), ...keys.filter(key => !DETAIL_ORDER.includes(key))];
  }
  // The web card prints the linked authors last, in capitals.
  keys = [...keys.filter(key => !/^authors?$/.test(key)), ...keys.filter(key => /^authors?$/.test(key))];
  return keys
    .map(key => ({
      label: key === 'total_runtime' && seasons > 0 ? `RUNTIME (${seasons} SEASON${seasons === 1 ? '' : 'S'})`
        : /^authors?$/.test(key) ? 'AUTHOR' : humanize(key),
      // The web card prints "Unknown" for a key the provider returned empty.
      value: source[key] === null ? 'Unknown'
        : (DATE_DETAIL_KEYS.has(key) ? (formatUserDate(source[key]) || detailValue(source[key]))
          : (key === 'isbn' && Array.isArray(source[key]) ? source[key].join('\n') : detailValue(source[key]))),
    }))
    .filter(row => row.value);
}

// The web crew list leads with the director and the writers; the rest keeps the provider's order.
function crewRank(role) {
  if (role === 'Director') return 0;
  return role === 'Writer' ? 1 : 2;
}

function peopleRows(rows) {
  return (Array.isArray(rows) ? rows : [])
    .filter(person => person && person.name)
    .map(person => ({
      id: String(person.person_id || person.id || person.name),
      personId: person.person_id || person.id ? String(person.person_id || person.id) : '',
      name: String(person.name),
      role: String(person.role || person.character || person.job || person.department || ''),
      // Episode credits come straight from TMDB, with a profile path instead of an image URL.
      image: person.image || (person.profile_path ? `https://image.tmdb.org/t/p/w185${person.profile_path}` : ''),
    }));
}

function relatedRow(row, name, source, index) {
  const item = row && typeof row === 'object' && row.item ? row.item : row;
  if (!item || !(item.title || item.season_header_title) || !item.media_id) return null;
  return {
    key: `${name}-${item.source || source}-${item.media_type}-${item.media_id}-${index}`,
    title: String(item.season_header_title || item.title),
    image: item.image || '',
    identity: {
      mediaType: item.media_type,
      source: item.source || source,
      mediaId: String(item.media_id),
    },
  };
}

function recommendationRows(detail, source, extra) {
  const rows = detail?.related?.recommendations?.length ? detail.related.recommendations : extra;
  return (Array.isArray(rows) ? rows : [])
    .map((row, index) => relatedRow(row, 'recommendations', source, index))
    .filter(Boolean);
}

/** Web "Related Media" sections: every related list except seasons and recommendations. */
export function relatedSections(detail, source) {
  const related = detail?.related;
  if (!related || typeof related !== 'object') return [];
  return Object.entries(related)
    .filter(([name, rows]) => name !== 'seasons' && name !== 'episodes' && name !== 'recommendations' && Array.isArray(rows) && rows.length)
    .map(([name, rows]) => ({
      id: name,
      title: name === 'dlcs' ? 'DLCs' : name.replace(/_/g, ' ').replace(/\b\w/g, char => char.toUpperCase()),
      items: rows.map((row, index) => relatedRow(row, name, source, index)).filter(Boolean),
    }))
    .filter(section => section.items.length);
}

function plural_(count, one, many) {
  return Number(count) === 1 ? one : many;
}

function countLabel(count, noun) {
  if (count == null || count === '') return '';
  const formatted = Number(count).toLocaleString('en-US');
  return `${formatted} ${plural_(count, noun, `${noun}s`)}`;
}

const SOURCE_NAMES = { tmdb: 'TMDB', tvdb: 'TVDB', mal: 'MAL', igdb: 'IGDB', mangaupdates: 'MU', openlibrary: 'OL' };

export function selectedDetailField(model, field, fallback) {
  return model?.metadata_active_fields?.includes(field) && model.field_selection?.[field]
    ? (model.field_selection[field].value ?? '') : fallback;
}

export function detailSynopsisFromPayload(payload) {
  const description = payload.field_selection?.description;
  return {
    text: selectedDetailField(payload, 'description', payload.synopsis || ''),
    previewLines: 3,
    intentionallyBlank: payload.metadata_active_fields?.includes('description')
      && description?.origin === 'manual' && description.value === '',
  };
}

export function detailArtworkUri(model, field, fallback, server) {
  const raw = selectedDetailField(model, field, fallback);
  const selected = model.field_selection?.[field];
  const uri = raw && selected?.value === raw && selected.image_url ? selected.image_url : raw;
  return resolveServerUrl(uri, server);
}

export function selectedDetailGallery(payload, gallery) {
  const fields = payload?.metadata_active_fields || [];
  if (!gallery || (!fields.includes('backdrop') && !fields.includes('logo'))) return gallery;
  const artwork = { ...gallery };
  for (const kind of ['hero', 'overview']) {
    if (!gallery[kind]) continue;
    artwork[kind] = { ...gallery[kind] };
    if (fields.includes('backdrop')) artwork[kind].url = '';
    if (fields.includes('logo')) artwork[kind].logo_url = '';
  }
  return artwork;
}

export function needsDetailGallery(payload) {
  const art = payload?.artwork;
  return Boolean(art?.gallery_supported && payload.source_available !== false
    && !payload.metadata_active_fields?.includes('backdrop')
    && !art.backdrop && !art.gallery?.hero?.url && !art.gallery?.overview?.url);
}

export function visibleProviderChips(chips, visibility, source) {
  if (!visibility) return chips;
  return chips.filter(chip => {
    if (chip.kind === 'viewer' || chip.text) return true;
    const label = String(chip.label || '').toLowerCase();
    const provider = chip.provider || (chip.key === 'provider'
      ? (chip.source || METADATA_PROVIDER_ALIASES[label] || source) : chip.key);
    return visibility[provider] !== false;
  });
}

function scoreChips(detail, mediaType) {
  const chips = [];
  // The web chip is gated by a vote count, including zero, rather than a
  // stored rating alone. A provider can return a score without votes.
  if (detail?.score_count != null) {
    chips.push({
      key: 'provider',
      label: SOURCE_NAMES[detail.source] || String(detail.source || 'Provider').toUpperCase(),
      value: hasValue(detail.score) ? Number(detail.score).toFixed(1) : '-',
      count: countLabel(detail.score_count, 'vote'),
      graph: 'provider',
    });
  }
  if (detail?.imdb_rating_count != null && ['movie', 'tv', 'anime', 'season', 'episode'].includes(mediaType)) {
    chips.push({
      key: 'imdb',
      label: 'IMDb',
      value: hasValue(detail.imdb_rating) ? Number(detail.imdb_rating).toFixed(1) : '-',
      count: countLabel(detail.imdb_rating_count, 'rating'),
      graph: 'imdb',
    });
  }
  return chips;
}

/**
 * Merge the server's stored chips (Trakt, IMDb, MAL, OpenCritic) into the
 * chips the detail payload already yields, in the web row's order.
 */
export function mergeScoreChips(base, scores, fallbackProviderLogo = '') {
  const chips = [...(base || [])];
  for (const row of scores?.chips || []) {
    if (row.key === 'provider') {
      if (chips.some(existing => existing.key === 'provider')) continue;
      chips.push({
        key: 'provider',
        provider: row.provider || row.source,
        label: String(row.label || '').toUpperCase(),
        value: row.rating == null ? '-' : Number(row.rating).toFixed(1),
        count: countLabel(row.count, 'vote'),
        graph: 'provider',
        logo: row.logo_src || row.logo || fallbackProviderLogo || '',
      });
      continue;
    }
    const value = row.value ?? (row.rating == null ? '-' : (row.key === 'opencritic' ? String(row.rating) : Number(row.rating).toFixed(1)));
    const chip = {
      key: row.key,
      ...(row.provider ? { provider: row.provider } : {}),
      label: row.label,
      ...(row.provider === 'rottentomatoes' ? { visibleLabel: row.label } : {}),
      value,
      count: row.key === 'opencritic'
        ? (row.percentRecommended != null ? `${row.percentRecommended}% recommend` : (row.tier || ''))
        : row.provider === 'rottentomatoes' ? (row.count || '') : countLabel(row.count, 'rating'),
      url: row.url || '',
      logo: scores?.logos?.[row.key] || '',
      graph: row.key === 'trakt' ? 'trakt' : null,
    };
    const at = chips.findIndex(existing => existing.key === row.key);
    if (at >= 0) chips[at] = { ...chips[at], ...chip, graph: chips[at].graph || chip.graph };
    else chips.push(chip);
  }
  const provider = chips.findIndex(existing => existing.key === 'provider');
  if (provider >= 0 && scores?.logos?.provider) chips[provider] = { ...chips[provider], logo: scores.logos.provider };
  const order = ['provider', 'tmdb', 'tvdb', 'trakt', 'imdb', 'mal', 'backloggd', 'opencritic', 'tomatometer', 'popcornmeter'];
  const ranks = new Map(order.map((key, index) => [key, index]));
  return chips.sort((a, b) => (ranks.get(a.key) ?? order.length) - (ranks.get(b.key) ?? order.length));
}

/** The carousel payload as the native hero, trailer and gallery read it. */
export function artworkFromPayload(payload) {
  if (!payload || !payload.available) return null;
  const photos = (payload.photos || []).filter(photo => photo && photo.url);
  return {
    hero: payload.hero?.url ? { url: payload.hero.url, logoUrl: payload.hero.logo_url || '' } : null,
    logoUrl: payload.overview?.logo_url || payload.hero?.logo_url || '',
    video: payload.video?.key ? { key: String(payload.video.key), url: `https://www.youtube.com/watch?v=${payload.video.key}` } : null,
    photos: photos.map(photo => ({ url: photo.url, thumbUrl: photo.thumb_url || photo.url })),
  };
}

/**
 * Merge the detail, stored-metadata and tracking-state payloads and the tapped
 * card into the model the native detail page renders. Any payload may be
 * missing; the tapped card is what shows while nothing else has arrived.
 */
export function detailModelFromPayloads({ item, metadata, state, detail, identity, recommendations } = {}) {
  const fields = (metadata && metadata.fields) || {};
  const fallbackTitle = item?.title || item?.identity?.title || '';
  const title = detail?.title || fields.title || fallbackTitle;
  const altTitle = fields.original_title && fields.original_title !== fields.title
    ? fields.original_title
    : '';
  const tracking = trackingFromState(state, detail);
  const rows = tracking ? consumptionRows(state, detail) : [];
  const mediaType = identity?.mediaType || detail?.media_type || item?.identity?.mediaType || '';
  const runtime = (detail?.details && detail.details.runtime) || runtimeText(fields.runtime_minutes);
  // An explicitly empty provider synopsis is also empty on the web. Stored
  // metadata is only a fallback when the detail request omitted the field.
  const synopsis = detail?.synopsis ?? fields.synopsis;
  const source = identity?.source || detail?.source || '';
  const image = detail?.image || fields.image || item?.image?.src || item?.image || '';
  const genres = asArray(detail?.genres?.length ? detail.genres : fields.genres);

  return {
    title,
    subtitle: altTitle,
    altTitle,
    publicView: false,
    readOnly: false,
    itemId: detail?.id ?? metadata?.item_id ?? null,
    catalogItemId: metadata?.item_id ?? null,
    tracked: Boolean(tracking),
    tracking,
    score: tracking ? tracking.score : null,
    genres,
    studios: detail?.studios?.length ? detail.studios.map(studio => studio.name) : [],
    studioLinks: (detail?.studios || []).filter(studio => studio.name).map(studio => ({
      id: studio.id == null ? '' : String(studio.id), name: studio.name, source: studio.source || source,
    })),
    watchProviders: watchProviders(metadata),
    artwork: {
      src: typeof image === 'string' ? image : '',
      alt: title,
      aspect: mediaType === 'video' ? 'landscape' : 'poster',
    },
    backdrop: detail?.backdrop || '',
    activityLine: activityLine({
      mediaType,
      runtime,
      plays: rows.filter(row => row.end_date).length,
      progress: rows[0]?.progress,
      maxProgress: detail?.max_progress,
    }),
    // The web season page prints the time with each date; the other types print the date alone.
    activityDates: activityDates(rows, mediaType === 'season' ? formatUserDateTime : dateLabel),
    year: yearOf(fields.release_datetime || detail?.details?.release_date),
    // The phone hero's year and runtime line reads the provider details only.
    metaYear: yearOf(detail?.details?.release_date || detail?.details?.first_air_date || detail?.details?.air_date),
    // Only films and seasons carry their runtime on the web's hero line.
    metaRuntime: ['movie', 'season'].includes(mediaType) && detail?.details?.runtime && detail.details.runtime !== 'Unknown'
      ? String(detail.details.runtime) : '',
    // The episode page prints the air date and "Watched once / N times".
    releaseDate: formatUserDate(fields.release_datetime || detail?.details?.release_date) || '',
    plays: rows.filter(row => row.end_date).length,
    runtime: runtime || '',
    providerScores: scoreChips(detail, mediaType),
    details: detailRows(detail, { ...fields, total_runtime: metadata?.total_runtime }),
    synopsis: synopsis ? { text: synopsis, previewLines: 3 } : null,
    notes: notesFromConsumptions(rows),
    history: historyFromConsumptions(rows, mediaType),
    // Web "Your History": only TV shows and seasons with more than one play, listing the older plays.
    repeats: (mediaType === 'tv' || mediaType === 'season') && rows.length > 1
      ? historyFromConsumptions(rows, mediaType).slice(1) : [],
    cast: peopleRows(detail?.cast?.length ? detail.cast : detail?.details?.guest_stars),
    crew: peopleRows(detail?.crew?.length ? detail.crew : detail?.details?.crew)
      .sort((a, b) => crewRank(a.role) - crewRank(b.role)),
    recommendations: recommendationRows(detail, source, recommendations),
    relatedSections: relatedSections(detail, source),
    sourceUrl: detail?.source_url || metadata?.attribution?.source_url || '',
    sourceName: String(detail?.source || metadata?.attribution?.source || '').toUpperCase(),
    maxProgress: detail?.max_progress ?? null,
    canRequest: mediaType === 'movie' || mediaType === 'tv',
    sourceKind: source,
    mediaId: identity?.mediaId != null ? String(identity.mediaId) : '',
  };
}

/**
 * The tracking half of a detail page from the stored-metadata and state
 * payloads: what the write controls need beside the page payload.
 */
// A state read that failed says nothing about whether the title is tracked.
// A 400 or 404 does answer: the server holds no entry for it.
export function trackingUnknown(result) {
  return result?.status === 'rejected' && ![400, 404].includes(result.reason?.status);
}

export function trackingFromPayloads({ identity, metadata, state } = {}) {
  const tracking = trackingFromState(state, null);
  const rows = tracking ? consumptionRows(state, null) : [];
  return {
    catalogItemId: metadata?.item_id ?? null,
    tracked: Boolean(tracking),
    tracking,
    score: tracking ? tracking.score : null,
    plays: rows.filter(row => row.end_date).length,
    notes: notesFromConsumptions(rows),
    history: historyFromConsumptions(rows, identity?.mediaType),
    sourceUrl: metadata?.attribution?.source_url || '',
    sourceName: String(metadata?.attribution?.source || identity?.source || '').toUpperCase(),
  };
}

export const DETAIL_STATUS_LABELS = STATUS_LABELS;

/** The identity controls' model from a detail response, or null for a record without a Floppy ID. */
export function floppyModel(response, serverUrl) {
  if (!response?.floppy_id) return null;
  const { floppy_id, floppy_kind, canonical_url, identity_actions, editions, relationships, watch_operation_id, source_records, source_records_more } = response;
  const model = {
    floppy_id, floppy_kind, canonical_url, identity_actions, editions, relationships, watch_operation_id, source_records, source_records_more,
    field_selection: response.field_selection && Object.fromEntries(Object.entries(response.field_selection).map(([key, row]) => [
      key, row.image_url ? { ...row, image_url: resolveServerUrl(row.image_url, serverUrl) } : row,
    ])),
    provider_ratings: response.provider_ratings,
    metadata_active_fields: response.metadata_active_fields,
    rating_visibility: response.rating_visibility,
    metadata_field_url_template: response.metadata_field_url_template,
  };
  if (Number.isInteger(response.watch_count)) model.watch_count = response.watch_count;
  if (response.source_available === false) {
    model.metadata_archived = true;
    model.unavailable_title = response.unavailable_title ?? response.title;
    if (Array.isArray(response.watches)) model.watches = response.watches;
  }
  return model;
}

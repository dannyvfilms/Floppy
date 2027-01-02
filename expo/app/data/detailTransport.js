// Detail page server access. Every call goes through the signed-in session
// (cookie or Bearer token) against /api/v1; the pure mapping is in
// detailTransportCore.js.
import { metadataFieldRequest, resolveFloppyActionPath } from '../../../frontend/ui/floppyIdentity.js';
import { getActiveAuthSession } from './authSession';
import { notifyPlaybackChanged } from './playbackTransport';
import { personalMediaRequest, videoGamePath, videoGameRequest } from '../../../frontend/ui/detailSecondaryModel';
import { formatUserDate, loadDatePreferences } from './userDate.js';
import {
  activitySessionQuery,
  childSortFromPayload,
  childSortParams,
  collectionCopySummary,
  detailScopeParams,
  episodeActionPath,
  episodesFromPayload,
  issuesFromPayload,
  hasProgressCard,
  mediaPath,
  rewatchActionPath,
  seasonEpisodesPath,
  trackingFromPayloads,
} from './detailTransportCore';

function call(path, options) {
  const session = getActiveAuthSession();
  if (typeof session?.request !== 'function') {
    return Promise.reject(new Error('Sign in to your Floppy server to load this page.'));
  }
  return session.request(path, options);
}

// Cast cards carry the web page's address for their age label; the app asks the
// token API for the same person and event.
export function loadCreditAge(ageUrl) {
  const match = String(ageUrl).match(/\/person\/([^/]+)\/([^/]+)\/credit-facts\/(\?.*)?$/);
  if (!match) return Promise.resolve(null);
  return call(`/api/v1/people/${match[1]}/${match[2]}/credit-age/${match[3] || ''}`);
}

export function searchVideoGames(query) {
  return call(`/api/v1/library/bulk/video-game/?q=${encodeURIComponent(query)}`);
}

export function changeVideoGame(video, mode, choice) {
  return call(videoGamePath(video), videoGameRequest(mode, choice));
}

export function personalAction(action, source, data) {
  const { path, options } = personalMediaRequest(action, source, data);
  return call(path, options);
}

export function submitFloppyAction(path, payload) {
  const apiPath = resolveFloppyActionPath(path);
  if (!apiPath) return Promise.reject(new Error('Invalid Floppy action.'));
  return call(apiPath, { method: 'POST', body: payload });
}

export function saveMetadataField(template, field, value) {
  const req = metadataFieldRequest(template, field, value, { stripPrefix: true });
  if (!req) return Promise.reject(new Error('Invalid metadata field action.'));
  return call(req.path, req.body === undefined ? { method: req.method } : { method: req.method, body: req.body });
}

export function loadActivitySessions(identity) {
  const query = activitySessionQuery(identity);
  if (!query) return Promise.resolve(null);
  return call('/api/v1/history/sessions/', { query });
}

function resultList(payload) {
  if (Array.isArray(payload)) return payload;
  return payload && Array.isArray(payload.results) ? payload.results : [];
}

function settled(result) {
  return result.status === 'fulfilled' ? result.value : null;
}

/**
 * What the detail page's write controls need and the page payload leaves out:
 * the entry ids (to edit a note or remove a play), the stored item id (cover
 * and edition pickers) and whether the item is tracked. Either read may fail;
 * the controls that depend on it then stay hidden.
 */
export async function loadDetailTracking(identity) {
  const datePreferences = loadDatePreferences(call);
  const path = mediaPath(identity);
  const [metadata, state] = await Promise.allSettled([
    call(`${path}/metadata/`),
    call(`${path}/state/`),
  ]);
  await datePreferences;
  return trackingFromPayloads({ identity, metadata: settled(metadata), state: settled(state) });
}

/** One page of a comic volume's issues (the web "Issues" list). */
export async function loadIssues(identity, offset = 0, limit = 20, { sort, direction } = {}) {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  for (const [key, value] of childSortParams(sort, direction)) query.set(key, value);
  const payload = await call(`${mediaPath(identity)}/issues/?${query}`);
  return { ...issuesFromPayload(payload, identity), ...childSortFromPayload(payload) };
}

export async function loadSeasonEpisodes(identity, seasonNumber, { offset = 0, withPage = false, sort, direction } = {}) {
  const query = new URLSearchParams();
  if (withPage) { query.set('limit', '20'); query.set('offset', String(offset)); }
  for (const [key, value] of childSortParams(sort, direction)) query.set(key, value);
  if (identity.libraryMediaType === 'anime' || identity.mediaType === 'anime') query.set('library_media_type', 'anime');
  const payload = await call(`${seasonEpisodesPath(identity, seasonNumber)}${query.size ? `?${query}` : ''}`);
  const rows = episodesFromPayload(payload, identity, seasonNumber);
  if (!withPage) return rows;
  const total = Number(payload?.pagination?.total) || rows.length;
  const nextOffset = offset + rows.length;
  return { rows, total, ...childSortFromPayload(payload), loadMore: nextOffset < total ? { offset: nextOffset, label: `${Math.min(20, total - nextOffset)} more episodes` } : null };
}

export async function loadAnimeEpisodes(identity, queryString = '', { sort, direction } = {}) {
  const params = new URLSearchParams(queryString || '');
  if (!queryString) for (const [key, value] of childSortParams(sort, direction)) params.set(key, value);
  const suffix = params.size ? `?${params}` : '';
  const payload = await call(`${mediaPath(identity)}/episode-preview/${suffix}`);
  return { rows: episodesFromPayload(payload, identity, null), loadMore: payload.load_more || null, related: payload.related || {}, ...childSortFromPayload(payload) };
}

export function watchEpisode(identity) {
  return call(episodeActionPath(identity, 'watch'), {
    method: 'POST',
    body: { end_date: new Date().toISOString() },
  });
}

export function dropEpisode(identity) {
  return call(episodeActionPath(identity, 'drop'), { method: 'POST', body: {} });
}

export function deleteHistoryEntry(identity, consumptionId) {
  return call(`${mediaPath(identity)}/history/${encodeURIComponent(consumptionId)}/`, {
    method: 'DELETE',
  });
}

export function saveEntryNotes(identity, consumptionId, notes, review) {
  return call(`${mediaPath(identity)}/history/${encodeURIComponent(consumptionId)}/`, {
    method: 'PATCH',
    body: {
      notes,
      ...(review ? {
        review_visibility: review.review_visibility,
        review_contains_spoilers: review.review_contains_spoilers,
      } : {}),
    },
  });
}

// One copy's cover; `path` is its /api/v1/collection/.../cover/ address.
export async function loadCopyCover(path) {
  const payload = await call(path);
  return { current: payload?.current || '', custom: Boolean(payload?.custom), candidates: payload?.candidates || [] };
}

export function saveCopyCover(path, { base64, url }) {
  return call(path, { method: 'POST', body: base64 ? { cover_base64: base64 } : { cover_url: url } });
}

export function removeCopyCover(path) {
  return call(path, { method: 'DELETE' });
}

export function acquireWantedCopy(id) {
  return call(`/api/v1/collection/wanted/${encodeURIComponent(id)}/acquire/`, { method: 'POST', body: {} });
}

export function removeWantedCopy(id) {
  return call(`/api/v1/collection/wanted/${encodeURIComponent(id)}/`, { method: 'DELETE' });
}

export function syncMetadata(identity) {
  return call(`${mediaPath(identity)}/sync/`, { method: 'POST', body: {} });
}

function collectedLine(collected, total) {
  const percent = total > 0 ? ` \u2022 ${Math.floor((collected / total) * 100)}%` : '';
  return `${collected}/${total}${percent}`;
}

/** Owned copies plus, for shows and seasons, the web card's collected counts. */
export async function loadCollectionEntries(identity) {
  const animeChild = identity.libraryMediaType === 'anime' && ['season', 'episode'].includes(identity.mediaType);
  const library = animeChild ? '?library_media_type=anime' : '';
  const payload = await call(`${mediaPath(identity)}/collection/entries/${library}`);
  const stats = payload?.stats;
  const counts = [];
  if (stats && identity.mediaType !== 'season' && identity.mediaType !== 'episode') {
    counts.push({ label: 'Seasons', value: collectedLine(stats.collected_seasons || 0, stats.total_seasons || 0) });
  }
  if (stats) {
    counts.push({ label: 'Episodes', value: collectedLine(stats.collected_episodes || 0, stats.total_episodes || 0) });
  }
  return {
    counts,
    // Present when this title takes a barcode; the value is the searched one.
    barcode: payload?.barcode || null,
    context: { wanted: payload?.wanted || [], stats, copies: payload?.context_copies || [], auditKind: payload?.audit_kind, auditEntries: payload?.audit_entries || [], resolutionCounts: payload?.resolution_counts },
    entries: resultList(payload).map(entry => ({
      id: String(entry.id),
      title: collectionCopySummary(entry) || 'Owned copy',
      date: formatUserDate(entry.collected_at),
      resolution: entry.resolution || '',
    })),
  };
}

/** The "Your Progress" card and breakdown of a tracked show or season; null when not tracked. */
export async function loadProgressCard(identity) {
  if (!hasProgressCard(identity)) return null;
  try {
    return await call(`${mediaPath(identity)}/progress-card/`);
  } catch (error) {
    if (error && error.status === 404) return null;
    throw error;
  }
}

/** Cancel the displayed rewatch run; a stale key rejects with status 409. */
export function cancelRewatch(identity, runKey) {
  return call(rewatchActionPath(identity), {
    method: 'POST',
    body: { action: 'cancel', run_key: runKey },
  });
}

// A season keeps its own media type here (the server acts on its show).
const plexWatchlistPath = identity => `/api/v1/media/${encodeURIComponent(identity.mediaType)}`
  + `/${encodeURIComponent(identity.source)}/${encodeURIComponent(identity.mediaId)}/plex-watchlist/`;

/** Whether the title is on the connected Plex account's watchlist. */
export function loadPlexWatchlist(identity) {
  return call(plexWatchlistPath(identity));
}

export function togglePlexWatchlist(identity) {
  return call(plexWatchlistPath(identity), { method: 'POST', body: {} });
}

/** Seerr state, or null when Seerr is not configured for this account. */
export async function loadSeerr(identity) {
  try {
    return await call(`${mediaPath(identity)}/request/`);
  } catch (error) {
    if (error && error.status === 404) return null;
    throw error;
  }
}

export function requestSeerr(identity, seasons) {
  return call(`${mediaPath(identity)}/request/`, {
    method: 'POST',
    body: seasons && seasons.length ? { seasons } : {},
  });
}

/** The web Check-in split button's actions for the tracked entry, or null when it offers none. */
export async function loadCheckIn(identity) {
  if (!identity || identity.mediaType === 'season' || identity.mediaType === 'episode') return null;
  try {
    return await call(`${mediaPath(identity)}/checkin/`);
  } catch (error) {
    if (error && error.status === 404) return null;
    throw error;
  }
}

/** Run one Check-in action (start, resume, pause, finish, stop, cancel, log_play); returns the new actions. */
export async function runCheckIn(identity, action) {
  const result = await call(`${mediaPath(identity)}/checkin/`, { method: 'POST', body: { action } });
  notifyPlaybackChanged();
  return result;
}

const NO_SCORES = { chips: [], graphs: {}, gameLengths: null };

/** Stored Trakt, IMDb, MAL and OpenCritic chips plus the series graphs. */
export async function loadScores(identity) {
  if (!identity) return NO_SCORES;
  const query = detailScopeParams(identity).toString();
  const suffix = query ? `?${query}` : '';
  if (identity.mediaType === 'episode') {
    // Episodes have no stored chips; the season's response still names the source logos.
    try {
      const season = await call(`${mediaPath({ ...identity, mediaType: 'season', episodeNumber: undefined })}/scores/${suffix}`);
      return { ...NO_SCORES, logos: season?.logos || {} };
    } catch {
      return NO_SCORES;
    }
  }
  try {
    return await call(`${mediaPath(identity)}/scores/${suffix}`);
  } catch {
    return NO_SCORES;
  }
}

/** The web "Activity History" entries, grouped by day; null when the request fails. */
export async function loadActivityTimeline(identity) {
  const seasoned = identity.mediaType === 'season' || identity.mediaType === 'episode';
  const base = mediaPath(identity);
  const payload = await call(`${base}/activity-timeline/`);
  return {
    multipleInstances: Boolean(payload?.multipleInstances),
    days: (payload?.days || []).map(day => ({
      day: day.day,
      label: day.label || day.day,
      entries: (day.entries || []).map(entry => ({
        id: String(entry.id),
        instance: entry.instance,
        date: entry.date,
        time: entry.time,
        changes: entry.changes || [],
      })),
      watches: day.watches || [],
    })),
    seasoned,
  };
}

/** Covers on offer for a tracked item (Open Library by barcode, then provider search). */
export async function loadCoverCandidates(itemId) {
  const payload = await call(`/api/v1/metadata/items/${encodeURIComponent(itemId)}/cover/`);
  return { current: payload?.current || '', candidates: payload?.candidates || [] };
}

/** Store a picked file (base64) or a linked image as the item's cover. */
export function saveCover(itemId, { base64, url }) {
  return call(`/api/v1/metadata/items/${encodeURIComponent(itemId)}/cover/`, {
    method: 'POST',
    body: base64 ? { cover_base64: base64 } : { cover_url: url },
  });
}

/** Hardcover editions of a book, filtered by `query`, and the edition in use. */
export async function loadEditions(itemId, query = '') {
  const payload = await call(`/api/v1/metadata/items/${encodeURIComponent(itemId)}/hardcover-editions/`, {
    query: query ? { q: query } : undefined,
  });
  return {
    selected: payload?.selected ? String(payload.selected) : '',
    rows: (payload?.results || []).map(edition => ({
      id: String(edition.id),
      uri: edition.image || '',
      title: edition.title || '',
      meta: [[edition.language, edition.format].filter(Boolean).join(' · ')].filter(Boolean),
    })),
  };
}

export function saveEdition(itemId, editionId) {
  return call(`/api/v1/metadata/items/${encodeURIComponent(itemId)}/hardcover-editions/`, {
    method: 'POST',
    body: { edition_id: editionId },
  });
}

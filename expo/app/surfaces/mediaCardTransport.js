import { itemTypeKey } from '../../../frontend/ui/tagTypes.js';
import { uses12HourClock } from '../data/userDate.js';
import { libraryTrackingPath } from '../data/libraryTransportCore.js';
import { collectionCopySummary, episodeActionPath, floppyModel, mediaPath } from '../data/detailTransportCore.js';
import { getActiveAuthSession } from '../data/authSession.js';
import { detailEndpoint } from './detailIdentity.mjs';
import { EDITION_REQUIRED_MESSAGE, resolveFloppyActionPath } from '../../../frontend/ui/floppyIdentity.js';
import { valueFromDate } from '../../../frontend/ui/dateTime.js';
import { criteriaBody } from '../../../frontend/ui/ratingScaleModel.js';
import { createWatchTogether } from '../../../frontend/ui/watchTogetherApi.js';

export { mediaPath };

const DEFAULT_CONFIG = {
  baseUrl: (typeof process !== 'undefined' && process.env && process.env.EXPO_PUBLIC_FLOPPY_BASE_URL) || '',
  token: (typeof process !== 'undefined' && process.env && process.env.EXPO_PUBLIC_FLOPPY_TOKEN) || '',
  csrfToken: (typeof process !== 'undefined' && process.env && process.env.EXPO_PUBLIC_FLOPPY_CSRF) || '',
  fetchImpl: null,
  auth: null,
};

let config = { ...DEFAULT_CONFIG };

const STATUS_BY_CODE = { 0: 'Planning', 1: 'In progress', 2: 'Paused', 3: 'Completed', 4: 'Dropped' };
const STATUS_OPTIONS = ['Planning', 'In progress', 'Paused', 'Completed', 'Dropped']
  .map(value => ({ value, label: value }));
const PROGRESS_TYPES = new Set(['video', 'anime', 'manga', 'book', 'comic', 'comicissue', 'game', 'boardgame', 'music']);
const SOURCE_TYPES = new Set(['video', 'movie', 'tv', 'season', 'anime', 'manga', 'book', 'comic', 'comicissue', 'game', 'boardgame']);
const DATE_TYPES = new Set(['video', 'movie', 'anime', 'manga', 'book', 'comic', 'comicissue', 'game', 'boardgame', 'music']);
const EPISODIC_TYPES = new Set(['tv', 'season', 'episode', 'anime']);

export function configureMediaCardTransport(next = {}) {
  episodeRuntimeRequests.clear();
  config = { ...config, ...next };
  if (next.fetchImpl === null) config.fetchImpl = null;
  return { ...config };
}

function activeAuth() {
  return config.auth || getActiveAuthSession();
}

export function resetMediaCardTransport() {
  config = { ...DEFAULT_CONFIG };
  episodeRuntimeRequests.clear();
}

export function hasMediaCardTransport() {
  const auth = activeAuth();
  return Boolean(config.baseUrl || (auth && typeof auth.request === 'function'));
}

export function mediaCardTransportLabel() {
  const auth = activeAuth();
  return config.baseUrl || (auth && auth.serverUrl) || '';
}

function queryString(query = {}) {
  const parts = Object.entries(query)
    .filter(([, value]) => value !== undefined && value !== null && value !== '')
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  return parts.length ? `?${parts.join('&')}` : '';
}

function trackingPath(identity) {
  if (identity.trackerItemId != null) return libraryTrackingPath(identity);
  if (identity.instanceId != null) return `${mediaPath(identity)}/history/${encodeURIComponent(identity.instanceId)}/`;
  return `${mediaPath(identity)}/`;
}

export function mediaCardVariant(identity) {
  if (!identity) return '';
  if (identity.mediaType === 'episode') return 'episode';
  if (identity.mediaType === 'music') return 'song';
  if (identity.mediaType === 'podcast' && identity.episodeNumber != null) return 'song';
  if (identity.episodeNumber != null) return 'episode';
  return '';
}

async function request(path, { method = 'GET', body, query, form } = {}) {
  const auth = activeAuth();
  if (auth && typeof auth.request === 'function') {
    return auth.request(path, { method, body, query, form });
  }
  const fetcher = config.fetchImpl || fetch;
  const headers = { Accept: 'application/json' };
  let payload;
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  if (form !== undefined) {
    headers['Content-Type'] = 'application/x-www-form-urlencoded';
    const params = new URLSearchParams();
    Object.entries(form).forEach(([key, value]) => {
      if (value !== undefined && value !== null) params.append(key, String(value));
    });
    payload = params.toString();
  }
  if (config.token) headers.Authorization = `Bearer ${config.token}`;
  if (config.csrfToken) headers['X-CSRFToken'] = config.csrfToken;
  const response = await fetcher(`${config.baseUrl}${path}${queryString(query)}`, {
    method,
    headers,
    body: payload,
    credentials: config.token ? 'omit' : 'include',
  });
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!response.ok) {
    const detail = data && typeof data === 'object' && data.detail ? data.detail : `Request failed (${response.status})`;
    const error = new Error(detail);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

function resultList(payload) {
  if (Array.isArray(payload)) return payload;
  return payload && Array.isArray(payload.results) ? payload.results : [];
}

// A date, or with `withTime` the viewer's local "YYYY-MM-DDTHH:mm[:ss]" the form's
// date-time input edits. trackDate converts it back to an explicit instant.
function dateText(value, withTime = false) {
  if (!value) return '';
  const text = String(value);
  if (!withTime) return text.slice(0, 10);
  if (text.length <= 10) return `${text}T00:00`;
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text.slice(0, 19);
  return valueFromDate(date, true);
}

function trackDate(value) {
  if (!value) return null;
  // datetime-local has no offset; serialize the same local zone used by dateText.
  // Date-only and already zoned values retain their existing API semantics.
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/.test(value)) return value;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toISOString();
}

function statusLabel(value) {
  if (typeof value === 'number') return STATUS_BY_CODE[value] || '';
  return value || '';
}

function currentConsumption(state) {
  const consumptions = resultList(state && state.consumptions);
  return consumptions[0] || null;
}

function field(name, label, type, value, extra = {}) {
  return { name, label, type, value: value == null ? '' : String(value), ...extra };
}

// The viewer's rating scale: 5 or 10 stars, 0 when ratings are turned off, 10 when it cannot be read or a custom scale is active.
function ratingScaleMax(prefs) {
  // An active custom scale is always scored out of 10, whatever built-in value (even Disabled) is kept beside it.
  if (prefs?.preferences?.custom_rating_scale) return 10;
  const scale = Number(prefs?.preferences?.rating_scale);
  return scale === 0 || scale === 5 || scale === 10 ? scale : 10;
}

// The viewer's custom rating scale for a form: the scale from preferences, with this entry's saved values
// (the API's `criteria` breakdown) and whether its score is a manual override. Null on a built-in scale.
function customRatingScale(prefs, consumption) {
  const id = prefs?.preferences?.custom_rating_scale;
  const scale = id ? (prefs.preferences.rating_scales || []).find(item => item.id === id) : null;
  if (!scale) return null;
  const saved = consumption?.criteria;
  const same = saved && saved.scale && saved.scale.id === scale.id;
  const values = {};
  if (same) saved.criteria.forEach(item => { if (item.value != null) values[item.key] = item.value; });
  return { ...scale, values, computed: same ? saved.computed_score : null, manual: Boolean(same && saved.score_is_manual) };
}

// A runtime as minutes: 135, "135" or "2h 15m"; 0 when it cannot be read.
function runtimeMinutes(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? Math.round(value) : 0;
  const text = String(value || '');
  const hours = /(\d+)\s*h/i.exec(text);
  const minutes = /(\d+)\s*m/i.exec(text);
  if (hours || minutes) return (hours ? Number(hours[1]) * 60 : 0) + (minutes ? Number(minutes[1]) : 0);
  return /^\d+$/.test(text.trim()) ? Number(text) : 0;
}

// The API sends `max_progress: 1` as a placeholder when it does not know a length: always for
// games (IGDB has no playtime), and for books, manga, comics and board games without a known
// count. Used as the field's cap, it failed every stored playtime with "Must be at most 1", so a
// status change (Paused -> Dropped) could not be saved and typing a time replaced the total.
const PLACEHOLDER_MAX_TYPES = new Set(['video', 'book', 'manga', 'comic', 'boardgame']);
export function progressMax(mediaType, detail) {
  if (mediaType === 'game') return null;
  const max = detail && detail.max_progress ? Number(detail.max_progress) : null;
  if (!max) return null;
  if (max <= 1 && PLACEHOLDER_MAX_TYPES.has(mediaType)) return null;
  return max;
}

function trackFields(identity, detail, consumption, withTime = false, scaleMax = 10, ratingScale = null) {
  const mediaType = identity.mediaType;
  const fields = [
    {
      name: 'status',
      label: 'Status',
      type: 'select',
      value: mediaType === 'comicissue' && consumption ? statusLabel(consumption.status) : statusLabel(consumption && consumption.status) || 'Planning',
      required: mediaType !== 'comicissue',
      options: mediaType === 'comicissue' ? [{ value: '', label: 'No Status' }, ...STATUS_OPTIONS] : STATUS_OPTIONS,
    },
    // The value stays on the stored 0-10 scale; `scaleMax` (5 or 10, the viewer's preference) is what the picker offers.
    // A custom rating scale (`ratingScale`) swaps the picker for a button that opens the criteria sheet.
    ...(scaleMax ? [field('score', 'Score', 'number', consumption && consumption.score, { min: 0, max: 10, scaleMax, ...(ratingScale ? { ratingScale } : {}) })] : []),
  ];
  if (PROGRESS_TYPES.has(mediaType)) {
    // A game's progress is stored in minutes; `unit` lets the form show it as hrs and min.
    fields.push(field('progress', 'Progress', 'number', consumption?.progress ?? (mediaType === 'comicissue' ? 0 : ''), {
      min: 0,
      unit: mediaType === 'game' ? 'minutes' : mediaType === 'video' ? 'seconds' : '',
      max: progressMax(mediaType, detail),
      help: mediaType === 'video' ? 'seconds' : detail?.progress_unit || '',
    }));
  }
  // Manga also counts volumes, apart from chapters. Empty saves as null (not tracked), not 0.
  if (mediaType === 'manga') {
    fields.push(field('progress_volumes', 'Volumes', 'number', consumption?.progress_volumes, { min: 0 }));
  }
  if (DATE_TYPES.has(mediaType)) {
    // The release date and runtime feed the Release Date, Start Now and Just Finished presets.
    const meta = { ...(detail && detail.media_metadata), ...(detail && detail.details) };
    const release = typeof meta.release_date === 'string' && /^\d{4}-\d{2}-\d{2}/.test(meta.release_date) ? meta.release_date.slice(0, 10) : '';
    const minutes = runtimeMinutes(meta.runtime ?? (detail && detail.runtime));
    const presetData = { suggestionDate: release, runtimeMinutes: minutes || '' };
    fields.push(field('start_date', 'Start date', 'date', dateText(consumption && consumption.start_date, withTime), presetData));
    fields.push(field('end_date', 'End date', 'date', dateText(consumption && consumption.end_date, withTime), presetData));
  }
  // Every type whose entry the API lets you give a source (where you watched, read or played it).
  if (SOURCE_TYPES.has(mediaType)) fields.push(field('entry_source', 'Source', 'text', consumption?.entry_source ?? consumption?.source));
  return fields;
}

function metadataFields(detail) {
  if (!detail) return [];
  const rows = [
    ['Title', detail.title],
    ['Media type', detail.media_type || (detail.media_metadata && detail.media_metadata.media_type)],
    ['Provider', detail.source || (detail.media_metadata && detail.media_metadata.source)],
    ['Provider id', detail.media_id],
    ['Release', String((detail.details && detail.details.release_date) || (detail.media_metadata && detail.media_metadata.release_date) || '').slice(0, 10)],
    ['Genres', Array.isArray(detail.genres) ? detail.genres.join(', ') : detail.genres],
    ['Provider score', detail.score == null ? '' : String(detail.score)],
  ];
  return rows
    .filter(([, value]) => value !== undefined && value !== null && value !== '')
    .map(([label, value]) => ({ label, value: String(value) }));
}

function collectionRows(entries) {
  return resultList(entries).map(entry => ({
    id: String(entry.id),
    title: (entry.item && entry.item.title) || 'Owned copy',
    detail: collectionCopySummary(entry),
    date: dateText(entry.collected_at),
  }));
}

function playRows(history) {
  return resultList(history).map(entry => {
    const status = statusLabel(entry.status);
    return {
      id: String(entry.consumption_id || entry.id || entry.created || Math.random()),
      title: status || 'Play',
      detail: entry.progress != null ? `Progress ${entry.progress}` : '',
      date: dateText(entry.end_date || entry.progressed_at || entry.created || entry.start_date),
    };
  });
}

function statusChanges(history) {
  return resultList(history)
    .flatMap(entry => (entry.changes || []).map(change => ({ ...change, timestamp: entry.timestamp })))
    .filter(change => change.field === 'status')
    .map((change, index) => ({
      id: String(change.timestamp || index),
      old: statusLabel(change.old_value),
      next: statusLabel(change.new_value) || 'No Status',
      reason: change.reason || change.entry_source || '',
      date: dateText(change.timestamp),
    }));
}

function errorTab(tab, error) {
  return { ...tab, status: 'error', error: (error && error.message) || 'Request failed' };
}

function readyTab(tab, payload) {
  return { ...tab, status: 'ready', error: '', ...payload };
}

async function safeTab(tab, loader) {
  try {
    return readyTab(tab, await loader());
  } catch (error) {
    return errorTab(tab, error);
  }
}

async function loadTagTab(identity) {
  const [all, applied] = await Promise.all([
    request('/api/v1/tags/', { query: { limit: 200 } }),
    request(`${mediaPath(identity)}/tags/`),
  ]);
  const appliedIds = new Set(resultList(applied).map(tag => String(tag.id)));
  return {
    itemType: itemTypeKey(identity.mediaType, identity.libraryMediaType),
    tags: resultList(all).map(tag => ({
      id: String(tag.id),
      name: tag.name,
      displayName: tag.display_name || '',
      mediaTypes: tag.media_types || [],
      hasTag: appliedIds.has(String(tag.id)),
      pending: false,
      error: '',
    })),
  };
}

// Only the detail endpoint reports the Floppy ID and metadata field sources.
function identityDetailPath(identity) {
  const { mediaType, seasonNumber, episodeNumber } = identity;
  const detailType = identity.detailType || (['season', 'episode'].includes(mediaType) ? mediaType
    : episodeNumber != null ? 'episode' : seasonNumber != null ? 'season' : null);
  return detailEndpoint({
    ...identity,
    mediaType: ['season', 'episode'].includes(mediaType) ? 'tv' : mediaType,
    ...(detailType ? { detailType } : {}),
  });
}

async function loadMetadataTab(identity) {
  const [detail, full] = await Promise.all([
    request(`${mediaPath(identity)}/`),
    request(identityDetailPath(identity)).catch(() => null),
  ]);
  const itemId = detail.id || null;
  let editorFields = [];
  let lockable = false;
  if (itemId) {
    try {
      const projection = await request(`/api/v1/metadata/items/${encodeURIComponent(itemId)}/`);
      editorFields = (projection && projection.editor && projection.editor.fields) || [];
      lockable = Boolean(projection && projection.editor && projection.editor.lockable);
    } catch {
      editorFields = [];
    }
  }
  return {
    fields: metadataFields(detail),
    imageUrl: detail.image || '',
    itemId,
    canEditArtwork: Boolean(detail.tracked && detail.id),
    canEditMetadata: Boolean(itemId && editorFields.length),
    editorFields,
    lockable,
    floppy: full ? floppyModel(full, getActiveAuthSession()?.serverUrl) : null,
  };
}

async function loadCollectionTab(identity) {
  const entries = await request(`${mediaPath(identity)}/collection/entries/`);
  return { entries: collectionRows(entries) };
}

async function loadPlaysTab(identity) {
  const history = await request(`${mediaPath(identity)}/history/`, { query: { limit: 50 } });
  return { entries: playRows(history) };
}

async function loadStatusHistoryTab(identity) {
  const history = await request(`${mediaPath(identity)}/changes_history/`, { query: { limit: 50 } });
  return { changes: statusChanges(history) };
}

async function loadDiscoverTab(identity, detail) {
  const hidden = await request('/api/v1/discover/hidden/');
  const itemId = detail && detail.id ? String(detail.id) : '';
  const entry = resultList(hidden).find(item => String(item.item_id) === itemId);
  return { hidden: Boolean(entry), itemId: itemId || null, canToggle: Boolean(itemId) };
}

function variantFields(identity) {
  const podcast = identity.mediaType === 'podcast';
  const episode = mediaCardVariant(identity) === 'episode';
  return [
    ...(episode ? [field('start_date', 'Start date', 'date', '')] : []),
    field(
    'end_date',
    episode ? 'Watch date' : (podcast ? 'Play date' : 'Listen date'),
    'date',
    // Every save here adds a play, so the form opens on Just finished, never on an earlier play's dates.
    '',
    { required: !episode },
  )];
}

const episodeRuntimeRequests = new Map();
export function loadEpisodeRuntime(identity) {
  const path = `${mediaPath(identity)}/runtime/`;
  const libraryType = identity.libraryMediaType || '';
  const key = `${path}|${libraryType}`;
  if (!episodeRuntimeRequests.has(key)) {
    episodeRuntimeRequests.set(key, request(path, {
      method: 'POST', body: { library_media_type: libraryType },
    }).then(data => data?.runtime_minutes || null).catch(() => null)
      .then(minutes => { if (!minutes) episodeRuntimeRequests.delete(key); return minutes; }));
  }
  return episodeRuntimeRequests.get(key);
}

// The server answers with a path; a shared link needs the server's address.
export function reviewLink(path) {
  if (!path) return '';
  const base = config.baseUrl || activeAuth()?.serverUrl || '';
  return `${String(base).replace(/\/$/, '')}${path}`;
}

function variantModel(identity, detail, withTime = false) {
  const variant = mediaCardVariant(identity);
  const podcast = identity.mediaType === 'podcast';
  return {
    mediaType: identity.mediaType,
    variant,
    isNew: true,
    title: (detail && detail.title) || identity.title || '',
    subtitle: identity.subtitle || '',
    action: variant === 'episode' ? episodeActionPath(identity, 'watch') : '',
    deleteAction: variant === 'episode' ? episodeActionPath(identity, 'watch') : '',
    fields: variantFields(identity),
    notes: null,
    submitLabel: variant === 'episode' ? 'Add watch' : (podcast ? 'Add play' : 'Add listen'),
    deleteLabel: variant === 'episode' ? 'Unwatch' : 'Delete',
    trackTime: withTime,
  };
}

function needsVariant(identity) {
  return mediaCardVariant(identity) !== '';
}

// `fresh` opens the form for a new entry ("Add new entry") on an already tracked item.
export async function loadTrack(identity, { trackTime = false, fresh = false } = {}) {
  if (needsVariant(identity)) {
    const prefs = trackTime ? await request('/api/v1/user/preferences/').catch(() => null) : null;
    const use12Hour = uses12HourClock(prefs?.preferences);
    if (mediaCardVariant(identity) === 'episode') {
      const state = await request(`${mediaPath(identity)}/state/`);
      return {
        tracked: Boolean(state.tracked),
        title: (state.media && state.media.title) || identity.title || '',
        model: { ...variantModel(identity, state.media, trackTime), use12Hour, people: await loadPeople(identity) },
        tabs: [],
      };
    }
    return {
      tracked: false,
      title: identity.title || '',
      model: { ...variantModel(identity, null, trackTime), use12Hour },
      tabs: [],
    };
  }
  const state = await request(`${mediaPath(identity)}/state/`);
  let detail = null;
  try { detail = await request(`${mediaPath(identity)}/`); } catch { detail = null; }
  const consumption = fresh ? null : identity.instanceId != null
    ? await request(trackingPath(identity))
    : currentConsumption(state);
  const prefs = await request('/api/v1/user/preferences/').catch(() => null);
  const tracked = Boolean(state.tracked) && !fresh;
  const [loaded, people] = await Promise.all([
    loadTrackTabs(identity, detail),
    loadPeople(identity, tracked ? entryOf(consumption) : null),
  ]);
  const title = (detail && detail.title) || (state.media && state.media.title) || identity.title || '';
  return {
    tracked,
    title,
    model: {
      mediaType: identity.mediaType,
      instanceId: identity.instanceId ?? null,
      isNew: !tracked,
      entry: tracked ? entryOf(consumption) : null,
      people,
      title,
      subtitle: identity.subtitle || '',
      action: `${mediaPath(identity)}/`,
      deleteAction: tracked ? `${mediaPath(identity)}/` : '',
      csrfToken: config.csrfToken,
      fields: trackFields(identity, detail, consumption, trackTime, ratingScaleMax(prefs), customRatingScale(prefs, consumption)),
      notes: { value: (consumption && consumption.notes) || '', label: 'Notes' },
      review: {
        visibility: (consumption && consumption.review_visibility) || 'private',
        spoilers: Boolean(consumption && consumption.review_contains_spoilers),
        url: reviewLink(consumption && consumption.review_url),
      },
      submitLabel: tracked ? 'Update' : 'Add',
      deleteLabel: 'Delete',
      trackTime,
      use12Hour: uses12HourClock(prefs?.preferences),
    },
    tabs: loaded,
  };
}

/** Tags the viewer has, marked with the ones applied to this item. */
export async function loadTags(identity) {
  return (await loadTagTab(identity)).tags;
}

export async function loadTrackTabs(identity, preloadedDetail) {
  const detail = preloadedDetail !== undefined ? preloadedDetail : await request(`${mediaPath(identity)}/`).catch(() => null);
  const tabs = [
    { id: 'tags', label: 'Tags', kind: 'tags', status: 'loading', error: '' },
    { id: 'metadata', label: 'Metadata', kind: 'metadata', status: 'loading', error: '' },
    { id: 'collection', label: 'Collection', kind: 'collection', status: 'loading', error: '' },
    { id: 'plays', label: EPISODIC_TYPES.has(identity.mediaType) ? 'Episode plays' : 'Plays', kind: 'plays', status: 'loading', error: '' },
    { id: 'status-history', label: 'Status history', kind: 'status-history', status: 'loading', error: '' },
    { id: 'discover', label: 'Discover', kind: 'discover', status: 'loading', error: '' },
  ];
  return Promise.all([
    safeTab(tabs[0], () => loadTagTab(identity)),
    safeTab(tabs[1], () => loadMetadataTab(identity)),
    safeTab(tabs[2], () => loadCollectionTab(identity)),
    safeTab(tabs[3], () => loadPlaysTab(identity)),
    safeTab(tabs[4], () => loadStatusHistoryTab(identity)),
    safeTab(tabs[5], () => loadDiscoverTab(identity, detail)),
  ]);
}

export async function loadLists(identity, title) {
  const [all, membership] = await Promise.all([
    request('/api/v1/lists/', { query: { limit: 200 } }),
    request(`${mediaPath(identity)}/lists/`, { query: { limit: 200 } }),
  ]);
  const memberIds = new Set(resultList(membership).map(entry => String(entry.list_id)));
  return {
    itemId: identity.itemId || identity.mediaId,
    title: title || identity.title || '',
    lists: resultList(all).map(list => ({
      id: String(list.id),
      name: list.name,
      hasItem: memberIds.has(String(list.id)),
      tags: [],
    })),
    tags: [],
    selectedTag: '',
    toggleUrl: '',
    csrfToken: config.csrfToken,
  };
}

export async function toggleList(identity, listId, hasItem) {
  await request(`${mediaPath(identity)}/lists/${encodeURIComponent(listId)}/`, {
    method: hasItem ? 'DELETE' : 'PUT',
    body: hasItem ? undefined : {},
  });
  return { hasItem: !hasItem };
}

function canEditList(list) {
  const username = getActiveAuthSession()?.user?.username || '';
  if (!username) return false;
  return list.owner?.username === username
    || (Array.isArray(list.collaborators) && list.collaborators.some(member => member.username === username));
}

// A person's lists use the same popup model as a media item's.
export async function loadPersonLists(identity, name) {
  const base = `/api/v1/people/${encodeURIComponent(identity.source)}/${encodeURIComponent(identity.personId)}/lists/`;
  const [all, membership] = await Promise.all([
    request('/api/v1/lists/', { query: { limit: 200 } }),
    request(base),
  ]);
  const memberIds = new Set(resultList(membership).map(entry => String(entry.list_id)));
  return {
    itemId: identity.personId,
    title: name || '',
    lists: resultList(all)
      // Only lists the viewer can edit: /api/v1/lists/ also returns lists they merely view.
      .filter(list => !list.is_smart && canEditList(list))
      .map(list => ({ id: String(list.id), name: list.name, hasItem: memberIds.has(String(list.id)), tags: [] })),
    tags: [],
    selectedTag: '',
    toggleUrl: '',
    csrfToken: config.csrfToken,
  };
}

export async function togglePersonList(identity, listId, hasItem) {
  await request(
    `/api/v1/people/${encodeURIComponent(identity.source)}/${encodeURIComponent(identity.personId)}/lists/${encodeURIComponent(listId)}/`,
    { method: hasItem ? 'DELETE' : 'PUT', body: hasItem ? undefined : {} },
  );
  return { hasItem: !hasItem };
}

function trackBody(model, values) {
  const body = {};
  for (const fieldDefinition of model.fields || []) {
    if (fieldDefinition.name === 'floppy_edition') continue;
    const value = values[fieldDefinition.name];
    if (fieldDefinition.name === 'score' && fieldDefinition.ratingScale) {
      // The score follows the criteria unless it was typed over (a manual override).
      const { criteria, score_is_manual: manual } = criteriaBody(fieldDefinition.ratingScale, values);
      body.criteria = criteria;
      body.score_is_manual = manual;
      if (manual && value !== '' && value !== undefined) body.score = Number(value);
      continue;
    }
    if (value === undefined) continue;
    if (value === '') {
      body[fieldDefinition.name] = fieldDefinition.name === 'entry_source' ? '' : null;
      continue;
    }
    if (fieldDefinition.type === 'date') body[fieldDefinition.name] = trackDate(value);
    else if (fieldDefinition.type === 'number') body[fieldDefinition.name] = Number(value);
    else body[fieldDefinition.name] = value;
  }
  if (values.notes !== undefined) body.notes = values.notes || '';
  if (model.review) {
    body.review_visibility = String(values.notes || '').trim() ? values.review_visibility : 'private';
    body.review_contains_spoilers = Boolean(values.review_contains_spoilers);
  }
  return body;
}

const together = createWatchTogether(request);
export const searchPeople = together.search;

// The server's own name for the entry a save returned, so a movie and its play are never confused.
function entryOf(saved) {
  if (saved?.play_id) return { type: saved.play_type, id: saved.play_id };
  if (!saved?.consumption_id) return null;
  // Adding an entry answers with the title itself, which has no entry_type.
  const type = saved.entry_type || saved.item?.media_type;
  return type ? { type, id: saved.consumption_id } : null;
}

// The With row: null when nobody else has an account here, or when it cannot be loaded.
async function loadPeople(identity, entry = null) {
  if (['music', 'podcast'].includes(identity.mediaType)) return null;
  try {
    const [others, selected] = await Promise.all([together.search(''), entry ? together.entryPeople(entry) : []]);
    return others.length || selected.length ? { selected } : null;
  } catch { return null; }
}

export async function saveTrack(identity, model, values, tracked) {
  const saved = await saveEntry(identity, model, values, tracked);
  const people = values.watched_with || [];
  const before = tracked ? model?.people?.selected || [] : [];
  if (!model?.people || people.map(person => person.id).join() === before.map(person => person.id).join()) return { tracked: true };
  const entry = entryOf(saved) || (tracked ? model.entry : null);
  // The entry is saved by now, so a failure here must not read as if nothing was.
  try {
    if (!entry) throw new Error('No entry');
    await together.shareEntry(entry, people);
  } catch { throw new Error('Saved, but the people in With could not be added. Open the entry and try again.'); }
  return { tracked: true };
}

async function saveEntry(identity, model, values, tracked) {
  const floppy = model?.floppy;
  const newDatedWatch = !tracked && values.status === 'Completed' && Boolean(values.end_date);
  if (floppy && (model.variant === 'episode' || newDatedWatch)) {
    const path = resolveFloppyActionPath(floppy.identity_actions?.watch, {
      kind: floppy.floppy_kind, id: floppy.floppy_id, action: 'watch',
    });
    if (!path) throw new Error('You cannot record a watch on this record.');
    if (floppy.editions?.length > 1 && !values.floppy_edition) throw new Error(EDITION_REQUIRED_MESSAGE);
    const data = trackBody(model, values);
    const entry = Object.fromEntries(['start_date', 'score', 'criteria', 'score_is_manual', 'notes', 'entry_source', 'progress']
      .filter(key => data[key] != null).map(key => [key, data[key]]));
    return request(path, { method: 'POST', body: {
      ...(data.end_date ? { played_at: data.end_date } : { undated: true }),
      ...(values.floppy_edition ? { edition: values.floppy_edition } : {}),
      ...(model.variant !== 'episode' ? { entry } : {}),
      operation_id: floppy.watch_operation_id,
    } });
  }
  if (model && model.variant === 'episode') {
    return request(episodeActionPath(identity, 'watch'), {
      method: 'POST',
      body: { start_date: values.start_date ? trackDate(values.start_date) : null, end_date: trackDate(values.end_date), undated: !values.end_date, library_media_type: identity.libraryMediaType || '', ...(values.status ? { status: values.status } : {}) },
    });
  }
  if (model && model.variant === 'song') {
    if (identity.mediaType === 'podcast') {
      await request('/api/v1/podcasts/episodes/plays/', {
        method: 'POST',
        body: {
          show_id: identity.showId,
          episode_id: identity.trackId,
          episode_uuid: identity.mediaId,
          end_date: trackDate(values.end_date),
        },
      });
    } else {
      await request('/api/v1/music/songs/plays/', {
        method: 'POST',
        body: {
          album_id: identity.albumId,
          track_id: identity.trackId,
          recording_id: identity.recordingId,
          end_date: trackDate(values.end_date),
        },
      });
    }
    return null;
  }
  const body = trackBody(model, values);
  if (tracked) {
    const path = trackingPath(identity);
    return request(path, { method: 'PATCH', body });
  }
  // A new entry is created first; its criteria are then saved onto it (the create route takes a flat score).
  const { criteria, score_is_manual: manual, ...created } = body;
  const hasCriteria = criteria && (manual || Object.values(criteria).some(value => value !== null));
  if (hasCriteria && manual) created.score = body.score;
  // The create route requires a number; the web form starts at 0.
  if (created.progress === null) created.progress = 0;
  const saved = await request(`/api/v1/media/${encodeURIComponent(identity.mediaType)}/`, {
    method: 'POST',
    body: {
      source: identity.source,
      media_id: identity.mediaId,
      ...(identity.seasonNumber != null ? { season_number: identity.seasonNumber } : {}),
      ...created,
    },
  });
  if (hasCriteria) await request(`${mediaPath(identity)}/`, { method: 'PATCH', body: { criteria, score_is_manual: manual, ...(manual ? { score: body.score } : {}) } });
  return saved;
}

/**
 * Remove the latest recorded watch of an episode. Dropping is a different
 * write (it marks the episode dropped); an unwatch deletes the play itself.
 * The server picks the most recent watch, so the client never guesses from a page.
 */
export async function unwatchEpisode(identity) {
  try {
    await request(episodeActionPath(identity, 'watch'), { method: 'DELETE' });
  } catch (error) {
    // 404: the episode has no watch (or its season is untracked); nothing to remove.
    if (error?.status === 404) return { removed: false };
    throw error;
  }
  return { removed: true };
}

export async function deleteTrack(identity, model) {
  if (model && model.variant === 'episode') {
    await unwatchEpisode(identity);
    return;
  }
  const path = trackingPath(identity);
  await request(path, { method: 'DELETE' });
}

export async function setTags(identity, tagIds) {
  const payload = await request(`${mediaPath(identity)}/tags/`, {
    method: 'PUT',
    body: { tag_ids: tagIds.map(id => Number(id)) },
  });
  return resultList(payload).map(tag => String(tag.id));
}

export async function createTag(name) {
  const tag = await request('/api/v1/tags/', { method: 'POST', body: { name } });
  return { id: String(tag.id), name: tag.name };
}

export async function saveArtwork(identity, imageUrl) {
  await request(`${mediaPath(identity)}/`, { method: 'PATCH', body: { image_url: imageUrl } });
}

export async function saveItemMetadata(itemId, values) {
  await request(`/api/v1/metadata/items/${encodeURIComponent(itemId)}/`, {
    method: 'PATCH', body: values,
  });
}

/** Saves a custom rating scale's criterion values (and manual override) onto an entry. */
export async function saveCriteria(identity, body) {
  await request(`${mediaPath(identity)}/`, { method: 'PATCH', body });
  return body;
}

/** Sets the viewer's favorite state for an item (a reserved tag on the server). */
export async function saveFavorite(itemId, favorited) {
  const payload = await request(`/api/v1/items/${encodeURIComponent(itemId)}/favorite/`, {
    method: 'POST',
    body: { favorited: Boolean(favorited) },
  });
  return { favorited: Boolean(payload?.favorited) };
}

export async function saveScore(identity, score) {
  if (mediaCardVariant(identity) === 'episode') {
    await request(episodeActionPath(identity, 'score'), { method: 'PATCH', body: { score } });
    return { score };
  }
  if (identity.mediaType === 'podcast' && identity.showId != null) {
    await request(`/api/v1/podcasts/shows/${encodeURIComponent(identity.showId)}/`, {
      method: 'PATCH',
      body: { score },
    });
    return { score };
  }
  if (identity.mediaType === 'music' && identity.musicId != null) {
    await request(`/api/v1/music/tracks/${encodeURIComponent(identity.musicId)}/score/`, {
      method: 'PATCH',
      body: { score },
    });
    return { score };
  }
  await request(`${mediaPath(identity)}/`, { method: 'PATCH', body: { score } });
  return { score };
}

export async function setDiscoverHidden(itemId, hidden) {
  await request('/api/v1/discover/hidden/', {
    method: 'POST',
    body: { item_id: Number(itemId), action: hidden ? 'hide' : 'unhide' },
  });
  return { hidden };
}

export async function runDiscoverAction(vals) {
  const { action, ...fields } = vals || {};
  if (action !== 'planning' && action !== 'dismiss') {
    throw new Error('Unsupported Discover action.');
  }
  await request('/discover/action', { method: 'POST', form: { ...fields, action } });
  return { action };
}

export async function reorderListItem(ordering, step) {
  const listId = ordering && (ordering.listId || ordering.list_id);
  const itemId = ordering && ordering.itemId;
  if (!listId || itemId == null) {
    throw new Error('This list item cannot be reordered.');
  }
  await request(`/api/v1/lists/${encodeURIComponent(listId)}/items/reorder/`, {
    method: 'POST',
    body: { item_id: Number(itemId), action: step },
  });
  return { itemId, action: step };
}

export async function reorderListItems(ordering, itemIds) {
  const listId = ordering && (ordering.listId || ordering.list_id);
  if (!listId || !Array.isArray(itemIds) || !itemIds.length) {
    throw new Error('This list cannot be reordered.');
  }
  const ids = itemIds.map(itemId => Number(itemId));
  await request(`/api/v1/lists/${encodeURIComponent(listId)}/items/order/`, {
    method: 'PUT',
    body: { item_ids: ids },
  });
  return { itemIds: ids };
}

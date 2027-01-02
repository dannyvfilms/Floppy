import { clockText } from './clockText.js';
import { mediaPath } from './detailTransportCore.js';

const STATUS_LABELS = {
  0: 'Planning',
  1: 'In progress',
  2: 'Paused',
  3: 'Completed',
  4: 'Dropped',
};

const STATUS_RANK = {
  Planning: 0,
  'In progress': 1,
  Completed: 2,
  Paused: 3,
  Dropped: 4,
};

const MEDIA_LABELS = {
  movie: 'Movie',
  tv: 'Show',
  season: 'Season',
  episode: 'Episode',
  anime: 'Anime',
  book: 'Book',
  comic: 'Comic',
  manga: 'Manga',
  game: 'Game',
  boardgame: 'Board Game',
  music: 'Music',
  podcast: 'Podcast',
  video: 'Video',
};

function numericDate(value) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.getUTCFullYear() * 10000 + (date.getUTCMonth() + 1) * 100 + date.getUTCDate();
}

function dateLabel(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

function yearLabel(value) {
  if (!value) return '';
  const year = new Date(value).getUTCFullYear();
  return Number.isNaN(year) ? '' : String(year);
}

function runtimeLabel(item) {
  if (item.runtime) return String(item.runtime);
  const minutes = Number(item.runtime_minutes);
  if (!Number.isFinite(minutes) || minutes <= 0) return '';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest}min`;
  return rest ? `${hours}h ${rest}min` : `${hours}h`;
}

// A game with several plays reports their sum beside the entry's own progress,
// which stays what the edit controls change.
function progressText(row, unit) {
  const progress = row.total_progress ?? row.progress;
  if (progress == null) return { text: '', maxText: '' };
  if (unit === 'plays') {
    return { text: String(progress), maxText: progress === 1 ? ' play' : ' plays' };
  }
  if (unit === 'minutes') {
    const minutes = Number(progress);
    if (!Number.isFinite(minutes)) return { text: String(progress), maxText: '' };
    const hours = Math.floor(minutes / 60);
    const rest = Math.round(minutes % 60);
    const label = hours ? `${hours}h${rest ? ` ${rest}min` : ''}` : `${rest}min`;
    return { text: label, maxText: ' played' };
  }
  if (unit === 'pages' || unit === 'chapters' || unit === 'issues') {
    return { text: String(progress), maxText: ` ${unit}` };
  }
  // YouTube often reports no position, so a video at zero says nothing here.
  if (unit === 'seconds') return { text: Number(progress) ? clockText(progress) : '', maxText: '' };
  if (unit === 'percent' || unit === 'percentage') {
    return { text: `${progress}%`, maxText: '' };
  }
  const left = row.episodes_left;
  if (left != null) {
    return { text: String(progress), maxText: ` / ${Number(progress) + Number(left)} episodes` };
  }
  const mediaType = row.item?.library_media_type || row.item?.media_type;
  const episodic = unit === 'episodes' || ['tv', 'season', 'anime'].includes(mediaType);
  return { text: String(progress), maxText: episodic ? ' episodes' : '' };
}

const MEDIA_TYPE_PLURALS = {
  movie: 'Movies',
  tv: 'TV Shows',
  season: 'TV Seasons',
  episode: 'Episodes',
  anime: 'Anime',
  book: 'Books',
  comic: 'Comics',
  comicissue: 'Comic Issues',
  manga: 'Manga',
  game: 'Games',
  boardgame: 'Board Games',
  music: 'Music',
  podcast: 'Podcasts',
  video: 'Videos',
};

export function libraryMediaTypeOptions() {
  return Object.keys(MEDIA_TYPE_PLURALS).map(value => ({ value, label: MEDIA_TYPE_PLURALS[value] }));
}

export function mediaRowFromPayload(row) {
  const item = row.item || {};
  const mediaType = item.library_media_type || item.media_type || '';
  const status = STATUS_LABELS[row.status] || (typeof row.status === 'string' ? row.status : '');
  const progress = progressText(row, row.progress_unit);
  const release = item.release_datetime;
  const genres = Array.isArray(item.genres) ? item.genres : [];
  const itemKey = row.item_id || String(row.id || '');
  const id = row.entry_id == null ? itemKey : `${itemKey}:${row.entry_id}`;
  const title = item.title || '';
  return {
    id,
    title,
    identity: {
      mediaType,
      source: item.source,
      mediaId: item.media_id,
      libraryMediaType: item.library_media_type,
      itemId: row.id,
      ...(row.entry_id == null ? {} : {
        instanceId: row.entry_id,
        trackerItemId: row.id,
        mediaType: item.media_type,
      }),
      ...(item.season_number == null ? {} : { seasonNumber: item.season_number }),
      title,
      image: item.image || null,
    },
    sort: {
      score: row.score == null ? null : Number(row.score),
      progress: typeof (row.total_progress ?? row.progress) === 'number' ? row.total_progress ?? row.progress : null,
      status: STATUS_RANK[status] ?? null,
      runtime: item.runtime_minutes ?? null,
      time_watched: null,
      release_date: numericDate(release),
      date_added: numericDate(row.created_at),
      genres: genres.join(', '),
    },
    track: {
      mediaType,
      progressLabel: row.progress_unit === 'minutes' ? 'Minutes played'
        : row.progress_unit === 'pages' ? 'Pages read'
          : row.progress_unit === 'plays' ? 'Times watched'
            : row.progress_unit === 'seconds' ? 'Watched up to'
              : 'Progress',
      progressValue: row.progress == null ? '' : String(row.progress),
      progressMax: row.episodes_left != null && row.progress != null
        ? Number(row.progress) + Number(row.episodes_left)
        : null,
      startDate: row.start_date || '',
      endDate: row.end_date || '',
    },
    cells: {
      image: { kind: 'image', src: item.card_image || item.image || null, alt: title },
      title: { kind: 'title', text: title, href: `#open:${id}` },
      media_type: { kind: 'text', text: MEDIA_LABELS[mediaType] || mediaType, muted: true },
      score: {
        kind: 'score',
        rated: row.score != null,
        text: row.score == null ? '' : String(row.score),
      },
      progress: { kind: 'progress', text: progress.text, maxText: progress.maxText, note: 'Total' },
      status: { kind: 'status', text: status || '—', muted: !status },
      runtime: { kind: 'text', text: runtimeLabel(item) || '—', muted: !runtimeLabel(item) },
      time_watched: { kind: 'text', text: '—', muted: true },
      release_date: { kind: 'text', text: yearLabel(release) || '—', muted: !release },
      date_added: { kind: 'text', text: dateLabel(row.created_at) || '—', muted: !row.created_at },
      genres: { kind: 'genres', items: genres.map(label => ({ label })) },
    },
    media: row,
  };
}

export function mediaRowsFromPayload(payload, { subview } = {}) {
  const results = Array.isArray(payload) ? payload : payload?.results || [];
  if (['artists', 'albums', 'shows'].includes(subview)) {
    return results.map((entry, index) => {
      const artist = subview === 'artists';
      const show = subview === 'shows';
      const tracker = entry.tracker || {};
      const title = artist ? entry.name || '' : entry.title || '';
      const source = show ? entry.source || 'pocketcasts' : 'musicbrainz';
      const mediaId = show ? entry.podcast_uuid || String(entry.id)
        : artist ? entry.musicbrainz_id || String(entry.id) : entry.musicbrainz_release_id || String(entry.id);
      const kind = show ? 'podcast' : 'music';
      const row = {
        id: `${subview}-${entry.id}`,
        item_id: entry.id,
        tracked: true,
        status: tracker.status,
        score: tracker.score,
        created_at: tracker.created_at,
        progress_unit: 'plays',
        progress: null,
        item: {
          media_type: kind, library_media_type: kind, source, media_id: mediaId,
          title, image: entry.image || null, release_datetime: artist ? null : entry.release_date,
          genres: entry.genres || [],
        },
        _entity: { subview, id: entry.id, artistName: entry.artist_name || entry.author || '' },
        _rank: index,
      };
      return { ...mediaRowFromPayload(row), identity: {
        ...mediaRowFromPayload(row).identity,
        entityType: show ? 'show' : artist ? 'artist' : 'album',
        entityId: entry.id,
      }, title, subtitle: row._entity.artistName, media: row };
    });
  }
  return results.map(mediaRowFromPayload);
}

const RANGE_FIELDS = {
  rating: 'rating',
  completedDate: 'completed_date',
  releaseDate: 'release_date',
  dateAdded: 'date_added',
};

export function libraryQuery({
  mediaType,
  limit = 30,
  offset = 0,
  search,
  statuses,
  sort,
  direction,
  fields = {},
  ranges = {},
  modes = {},
  ...filters
} = {}) {
  const query = { limit, offset };
  if (mediaType === 'all') query.media_type = 'all';
  if (search) query.search = search;
  if (Array.isArray(statuses) && statuses.length) query.status = statuses;
  if (sort) query.sort = sort;
  if (direction) query.direction = direction;
  const simpleFilters = [
    'rating', 'rating_min', 'rating_max', 'collection', 'progress', 'genre',
    'genre_mode', 'implied_genre', 'year', 'release', 'source', 'media_status', 'language',
    'country', 'platform', 'platform_mode', 'platforms', 'origin', 'format',
    'video_format',
    'author', 'provider', 'provider_region', 'pinned_providers', 'tags', 'tag_mode',
    'exclude', 'media_type', 'group_by', 'group', 'subview', 'initial',
    'layout', 'separate_entries',
  ];
  simpleFilters.forEach(key => {
    if (filters[key] !== undefined && filters[key] !== '' && filters[key] !== null) {
      query[key] = filters[key];
    }
  });
  Object.entries(RANGE_FIELDS).forEach(([stateKey, queryKey]) => {
    const range = ranges[stateKey];
    if (!range) return;
    if (stateKey === 'rating') {
      if (range.from) query.rating_min = range.from;
      if (range.to) query.rating_max = range.to;
      return;
    }
    ['from', 'to', 'within'].forEach(bound => {
      if (range[bound]) query[`${queryKey}_${bound}`] = range[bound];
    });
    if (range.within && range.unit) query[`${queryKey}_within_unit`] = range.unit;
  });
  Object.entries(fields).forEach(([key, value]) => {
    // The server reads tag names from `tag`.
    const apiKey = key === 'selectedTags' || key === 'tags' ? 'tag' : key;
    if (Array.isArray(value) ? value.length > 0 : value !== '' && value != null) {
      query[apiKey] = value;
    }
  });
  Object.entries(modes).forEach(([key, value]) => {
    if (key === 'tags' && value) query.tag_mode = value;
    if ((key === 'platforms' || key === 'platform') && value) query.platform_mode = value;
    if (key === 'genre' && value && query.genre) query.genre_mode = value;
    if (key === 'title' && query.title && value) query.title_mode = value;
  });
  return query;
}

export function mediaCardModelFromRow(row) {
  const item = row?.item || {};
  const mediaType = item.library_media_type || item.media_type || '';
  const status = STATUS_LABELS[row?.status] || (typeof row?.status === 'string' ? row.status : '');
  const progress = Number(row?.progress);
  const hasProgress = row?.progress != null && Number.isFinite(progress);
  const total = row?.episodes_left == null ? null : progress + Number(row.episodes_left);
  const unit = row?.progress_unit || '';
  const progressLabel = hasProgress
    ? unit === 'minutes' ? progressText(row, unit).text + progressText(row, unit).maxText
      : unit === 'plays' ? progressText(row, unit).text + progressText(row, unit).maxText
        : `${progressText(row, unit).text}${progressText(row, unit).maxText}`
    : '';
  const release = item.release_datetime;
  const year = yearLabel(release);
  // The server picks the provider size a card shows (`card_image`); `image` stays
  // full size for Detail.
  const image = item.card_image || item.image || null;
  const square = ['music', 'podcast'].includes(mediaType);
  // Mirrors the web library card (media_card_model.card_shape): only videos are landscape.
  const shape = square ? 'square' : mediaType === 'video' ? 'landscape' : 'poster';
  const score = row?.score == null ? null : Number(row.score);
  const percent = total > 0 && hasProgress ? Math.min(100, Math.max(0, (progress / total) * 100)) : null;
  const metadata = [year, progressLabel].filter(Boolean);
  return {
    mediaType,
    identity: {
      mediaType,
      source: item.source,
      mediaId: item.media_id,
      itemId: row?.id,
    },
    shape,
    video: mediaType === 'video',
    image: { src: image, fallback: '', source: 'primary' },
    title: item.title || '',
    altTitle: item.alternative_title || null,
    statusChip: status
      ? { kind: 'status', status, hideOnMobile: false }
      : { kind: 'no-status', label: 'No Status', hideOnMobile: false },
    cornerChips: [],
    titleLinks: [],
    progressBar: percent == null ? null : { percent, paused: status === 'Paused' },
    lines: metadata.length ? [{ join: 'plain', parts: metadata.flatMap((text, index) => [
      ...(index ? [{ text: ' · ', muted: true }] : []),
      { text, muted: index > 0 },
    ]) }] : [],
    rating: score == null ? null : { label: String(score), value: score, scaleMax: 10, rateLabel: 'Rate' },
    ratingEditable: Boolean(row?.tracked),
    actions: null,
  };
}

// The quick -/+ changer props for a TV or Season library row, built from the
// row already loaded (no extra request): the episode count and its total,
// the same numbers the card's progress line shows. Other types keep their
// counters in the tracking dialog, as on the web library.
export function libraryProgressFromRow(row) {
  const item = row?.item || {};
  if (!['tv', 'season'].includes(item.media_type)) return null;
  const progress = Number(row?.progress);
  if (row?.progress == null || !Number.isFinite(progress)) return null;
  const max = row.episodes_left == null ? null : progress + Number(row.episodes_left);
  return {
    value: String(progress),
    max: max == null ? null : String(max),
    unit: (max ?? progress) === 1 ? 'Episode' : 'Episodes',
    showMax: max != null,
    canDecrease: progress > 0,
    canIncrease: max == null || progress < max,
    decreaseLabel: 'Decrease progress',
    increaseLabel: 'Increase progress',
  };
}

// The web card's hover actions: tracking, lists and the item's history.
export function cardActionsFor(title, identity) {
  return {
    href: '',
    items: [
      { kind: 'modal', modal: 'track', title: 'Edit tracking', media: identity },
      { kind: 'modal', modal: 'lists', title: 'Add to custom lists', media: identity },
      { kind: 'link', title: 'View your activity history', href: '/history', media: identity },
    ],
    ordering: null,
    modals: { track: 'track', lists: 'lists' },
    csrfToken: '',
    clickable: true,
    title,
    media: identity,
  };
}

const STATIC_SECTIONS = {
  rating: ['Rating', 'Any Rating', [['rated', 'Rated'], ['not_rated', 'Not Rated']]],
  collection: ['Collection', 'Any Collection', [['collected', 'Collected'], ['not_collected', 'Not Collected']]],
  progress: ['Progress', 'Any Progress', [['not_caught_up', 'Not Caught Up'], ['caught_up', 'Caught Up']]],
  release: ['Released', 'All', [['released', 'Released'], ['not_released', 'Not Released']]],
};

function staticSection(key) {
  const [label, any, entries] = STATIC_SECTIONS[key];
  return {
    key,
    label,
    state: key,
    type: 'single',
    clearValue: 'all',
    idleLabel: any,
    options: [{ value: 'all', label: any }, ...entries.map(([value, text]) => ({ value, label: text }))],
  };
}

function optionSection(key, label, entries, extra = {}) {
  const options = (Array.isArray(entries) ? entries : [])
    .map(entry => (typeof entry === 'string'
      ? { value: entry, label: entry }
      : { value: String(entry?.value ?? ''), label: String(entry?.label ?? entry?.value ?? '') }))
    .filter(option => option.value);
  if (!options.length) return null;
  return { key, label, state: key, type: 'single', clearValue: '', searchable: true, options, ...extra };
}

export const FILTER_MODES = [
  { value: 'or', label: 'Any' },
  { value: 'and', label: 'All' },
  { value: 'not', label: 'Not' },
];

// Filter sections in the order of the web filter menu (filter_menu.html). The
// option lists come from GET /api/v1/media/<type>/filter-options/, which uses
// the same builder as the web menu; a section with nothing to choose is left
// out, like the web does. Tags keep their own section, listed from /api/v1/tags/.
export function libraryFilterSections(data) {
  const info = data || {};
  const collection = staticSection('collection');
  collection.options.push(...(info.servers || []));
  const sections = [staticSection('rating'), collection];
  if (info.title_modes?.length) {
    sections.unshift({
      key: 'title', label: 'Title', type: 'text', modeValue: 'contains', modes: info.title_modes,
    });
  }
  if (info.show_progress) sections.push(staticSection('progress'));
  sections.push(
    optionSection('genre', 'Genre', info.genres, {
      type: 'multi', clearValue: [], modes: FILTER_MODES, modeState: 'genre', modeValue: 'or',
    }),
    optionSection('implied_genre', 'Implied Genre', info.implied_genres),
    optionSection('year', 'Date', info.years),
    staticSection('release'),
    optionSection('source', 'Source', info.sources),
    optionSection('media_status', 'Availability', info.media_statuses),
  );
  if (info.show_languages) sections.push(optionSection('language', 'Language', info.languages));
  if (info.show_countries) sections.push(optionSection('country', 'Country', info.countries));
  if (info.show_platforms) {
    sections.push(optionSection('platform', 'Platform', info.platforms, {
      type: 'multi', clearValue: [], modes: FILTER_MODES, modeState: 'platform', modeValue: 'or',
    }));
  }
  if (info.show_formats) sections.push(optionSection('format', 'Format', info.formats));
  if (info.show_video_formats) sections.push(optionSection('video_format', 'Format', info.video_formats));
  if (info.show_authors) {
    sections.push(optionSection('author', info.author_is_channel ? 'Channel' : 'Author', info.authors));
  }
  if (info.show_providers) sections.push(optionSection('provider', 'Streaming Service', info.providers));
  return sections.filter(Boolean);
}

// The query a filter state stands for, without paging: what the option lists,
// the matching ids, a saved view and a shared view all describe.
function filterQuery(params, drop = []) {
  const query = libraryQuery(params);
  ['limit', 'offset', ...drop].forEach(key => { delete query[key]; });
  return query;
}

export function libraryPath(mediaType, subview) {
  if (mediaType === 'music' && ['artists', 'albums'].includes(subview)) {
    return `/api/v1/music/${subview}/`;
  }
  if (mediaType === 'podcast' && subview === 'shows') {
    return '/api/v1/podcasts/shows/';
  }
  if (mediaType === 'comic' && subview === 'issues') {
    return '/api/v1/media/comicissue/';
  }
  return mediaType && mediaType !== 'all'
    ? `/api/v1/media/${encodeURIComponent(mediaType)}/`
    : '/api/v1/media/';
}

export function libraryTrackingPath(identity) {
  const base = `${mediaPath(identity)}/`;
  if (identity.trackerItemId == null) return base;
  const bucket = identity.libraryMediaType ? `&library_media_type=${encodeURIComponent(identity.libraryMediaType)}` : '';
  return `${base}history/${encodeURIComponent(identity.instanceId)}/?tracker_item_id=${encodeURIComponent(identity.trackerItemId)}${bucket}`;
}

// Lists an "Add to list" picker may offer. /api/v1/lists/ also returns lists the
// person can only view, and smart lists, which fill themselves from their rules.
export function addableLists(lists, username) {
  return (lists || []).filter(list => {
    if (list.is_smart) return false;
    if (typeof list.can_edit === 'boolean') return list.can_edit;
    // Older servers do not say. With no username either, offer the list and let
    // the server decide rather than leave the picker empty.
    return !username || list.owner?.username === username
      || (list.collaborators || []).some(member => member.username === username);
  });
}

export function createRemoteLibraryActions(request, currentUsername = () => '') {
  return {
    mode: 'server',
    load(params = {}) {
      const { subview, groupBy, ...queryParams } = params;
      const path = libraryPath(params.mediaType, subview);
      const query = libraryQuery({ ...queryParams, group_by: groupBy, subview });
      if (query.sort === 'end_date' && path.startsWith('/api/v1/media/')) {
        // This screen labels end_date "Last watched", as the web does. The web
        // maps it to the last_watched order (an unfinished title sorts by its
        // last play); the media API keeps end_date as the literal completion
        // date, so ask for last_watched. The music endpoints only know end_date.
        query.sort = 'last_watched';
      }
      return request(path, {
        query,
      });
    },
    loadFilterOptions(params = {}) {
      return request(`/api/v1/media/${encodeURIComponent(params.mediaType)}/filter-options/`, {
        query: filterQuery(params, ['sort', 'direction', 'subview', 'group_by']),
      });
    },
    async loadItemIds(params = {}) {
      const payload = await request(`/api/v1/media/${encodeURIComponent(params.mediaType)}/item-ids/`, {
        query: filterQuery(params, ['subview', 'group_by']),
      });
      return (payload?.item_ids || []).map(Number).filter(Number.isFinite);
    },
    loadPreferences(mediaType) {
      return request(`/api/v1/library/preferences/${encodeURIComponent(mediaType)}/`);
    },
    savePreferences(mediaType, patch) {
      return request(`/api/v1/library/preferences/${encodeURIComponent(mediaType)}/`, { method: 'PATCH', body: patch });
    },
    async shareView({ mediaType, ...params }) {
      const payload = await request('/api/v1/library/share-view/', {
        method: 'POST', body: { mediaType, query: filterQuery({ mediaType, ...params }, ['subview', 'group_by']) },
      });
      return payload?.url || '';
    },
    loadSavedViews({ mediaType }) {
      return request('/api/v1/library/saved-views/', { query: { media_type: mediaType } });
    },
    applySavedView({ id }) {
      return request(`/api/v1/library/saved-views/${encodeURIComponent(id)}/`);
    },
    createSavedView({ mediaType, name, query }) {
      return request('/api/v1/library/saved-views/', {
        method: 'POST', json: { media_type: mediaType, name, query },
      });
    },
    deleteSavedView({ id }) {
      return request(`/api/v1/library/saved-views/${encodeURIComponent(id)}/`, { method: 'DELETE' });
    },
    reorderSavedViews({ mediaType, ids }) {
      return request('/api/v1/library/saved-views/reorder/', {
        method: 'POST', json: { media_type: mediaType, ids },
      });
    },
    startBulkPlays({ rows, options, dryRun }) {
      return request('/api/v1/library/bulk/plays/', {
        method: 'POST', json: { item_ids: [...new Set(rows.map(row => row.identity.itemId))], options, dry_run: dryRun },
      });
    },
    bulkPlaysStatus({ operationId }) {
      return request(`/api/v1/library/bulk/plays/${encodeURIComponent(operationId)}/`);
    },
    findBulkVideoGames(query) {
      return request('/api/v1/library/bulk/video-game/', { query: { q: query } });
    },
    bulkAssignVideoGame({ itemIds, gameId }) {
      return request('/api/v1/library/bulk/video-game/', {
        method: 'POST', json: { item_ids: itemIds, game_id: gameId },
      });
    },
    async loadLists() {
      const payload = await request('/api/v1/lists/', { query: { limit: 200, offset: 0 } });
      return { ...payload, results: addableLists(payload?.results, currentUsername()) };
    },
    loadTags() {
      return request('/api/v1/tags/');
    },
    bulkStatus({ rows, status }) {
      return Promise.all(rows.map(row => this.update({ identity: row.identity, values: { status } })));
    },
    bulkCollection({ rows }) {
      return request('/api/v1/library/bulk/collection/', {
        method: 'POST', json: { item_ids: [...new Set(rows.map(row => row.identity.itemId))] },
      });
    },
    bulkDelete({ rows }) {
      return request('/api/v1/library/bulk/delete/', {
        method: 'POST',
        json: { item_ids: [...new Set(rows.map(row => row.identity.itemId).filter(itemId => itemId != null))] },
      });
    },
    bulkAddToList({ listId, rows }) {
      return request(`/api/v1/lists/${encodeURIComponent(listId)}/items/bulk/`, {
        method: 'POST', json: { item_ids: [...new Set(rows.map(row => row.identity.itemId))] },
      });
    },
    async bulkTag({ rows, tagId, mode }) {
      await Promise.all(rows.map(async row => {
        const path = `${mediaPath(row.identity)}/tags/`;
        const current = await request(path);
        const ids = new Set((current?.results || []).map(tag => tag.id));
        if (mode === 'remove') ids.delete(tagId);
        else ids.add(tagId);
        return request(path, { method: 'PUT', json: { tag_ids: [...ids] } });
      }));
    },
    update({ identity, values = {} } = {}) {
      if (identity?.entityType) {
        const key = identity.entityType === 'artist' ? 'artists' : 'albums';
        return request(`/api/v1/music/${key}/${encodeURIComponent(identity.entityId)}/`, {
          method: 'PATCH', json: values,
        });
      }
      const mediaType = identity?.mediaType;
      const source = identity?.source;
      const mediaId = identity?.mediaId;
      if (!mediaType || !source || !mediaId) {
        return Promise.reject(new Error('This row has no provider identity to update.'));
      }
      const body = {};
      if (values.status !== undefined) body.status = values.status || null;
      if (values.score !== undefined) body.score = values.score === '' ? null : values.score;
      if (values.progress !== undefined) body.progress = values.progress === '' ? null : values.progress;
      if (values.start_date !== undefined) body.start_date = values.start_date || null;
      if (values.end_date !== undefined) body.end_date = values.end_date || null;
      return request(libraryTrackingPath(identity), { method: 'PATCH', body });
    },
    remove({ identity } = {}) {
      const mediaType = identity?.mediaType;
      const source = identity?.source;
      const mediaId = identity?.mediaId;
      if (!mediaType || !source || !mediaId) {
        return Promise.reject(new Error('This row has no provider identity to delete.'));
      }
      return request(libraryTrackingPath(identity), { method: 'DELETE' });
    },
  };
}

export function createLocalLibraryActions(reason) {
  return {
    mode: 'local',
    reason,
    load: async () => ({ local: true, reason }),
    loadFilterOptions: async () => ({ local: true, reason }),
    loadItemIds: async () => [],
    loadPreferences: async () => ({ local: true, reason }),
    savePreferences: async () => ({ local: true, reason }),
    shareView: async () => '',
    loadSavedViews: async () => [],
    applySavedView: async () => ({ local: true, reason }),
    createSavedView: async () => ({ local: true, reason }),
    deleteSavedView: async () => ({ local: true, reason }),
    reorderSavedViews: async () => ({ local: true, reason }),
    startBulkPlays: async () => ({ local: true, reason }),
    bulkPlaysStatus: async () => ({ local: true, reason }),
    findBulkVideoGames: async () => [],
    bulkAssignVideoGame: async () => { throw new Error(reason); },
    loadLists: async () => [],
    loadTags: async () => ({ results: [] }),
    bulkStatus: async () => ({ local: true, reason }),
    bulkCollection: async () => ({ local: true, reason }),
    bulkDelete: async () => ({ local: true, reason }),
    bulkAddToList: async () => ({ local: true, reason }),
    bulkTag: async () => ({ local: true, reason }),
    update: async () => ({ local: true, reason }),
    remove: async () => ({ local: true, reason }),
  };
}

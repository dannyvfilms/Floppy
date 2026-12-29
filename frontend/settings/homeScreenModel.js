import { uiLabels } from '../ui/uiText.js';

// Row rules for the Home screen editor: titles, summaries, filter choices,
// new-row defaults and the save payload. No React, so Node can test it.

const FILTER_KEYS = ['progress', 'rating', 'collection', 'genre', 'year', 'release', 'source', 'language', 'country', 'platform', 'origin', 'format', 'author', 'provider'];
const SUBVIEW_DEFAULTS = { music: 'tracks', podcast: 'shows' };
const FAMILY_DEFAULTS = { tv: 'shows', music: 'tracks', podcast: 'episodes' };
const ASCENDING = ['author', 'popularity', 'runtime', 'start_date', 'title', 'time_left', 'time_to_beat', 'episode_feed', 'upcoming'];

export const format = (template, value) => String(template).replace('%s', value);

export function asList(value) {
  if (Array.isArray(value)) return value;
  return value === null || value === undefined || value === '' ? [] : [value];
}

export const statusValues = row => asList(row.filters?.status).filter(value => value && value !== 'all');
export const tagValues = row => asList(row.filters?.tag).filter(Boolean);
export const mediaTypeValues = row => asList(row.filters?.media_types).filter(Boolean);

const fieldFor = (section, key) => (section.filter_fields || []).find(field => field.key === key) || null;
const same = (left, right) => String(left ?? '') === String(right ?? '');

function optionLabel(section, key, value, copy) {
  const option = fieldFor(section, key)?.options?.find(candidate => same(candidate.value, value));
  return option ? option.label : value || copy.any;
}

function humanize(value) {
  const text = String(value).replace(/_/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function mediaSubviewValue(row, family) {
  return row.filters?.media_subviews?.[family] || FAMILY_DEFAULTS[family];
}

export function mediaSubviewLabel(row, option) {
  const value = row.filters?.media_subviews?.[option.value] || option.default_subview;
  return (option.subviews || []).find(choice => choice.value === value)?.label || '';
}

// A collapsed row may arrive before the full field descriptions are loaded.
// Only humanize and translate known option identifiers. Tags and provider names
// are supplied by the library and must never be treated as translation keys.
const filterNames = uiLabels({
  status: 'Status', progress: 'Progress', subview: 'Subview', rating: 'Rating', collection: 'Collection',
  genre: 'Genre', year: 'Year', release: 'Release', source: 'Source', language: 'Language',
  country: 'Country', platform: 'Platform', origin: 'Origin', format: 'Format', author: 'Author', provider: 'Provider',
});
const builtInChoices = uiLabels({
  status: { 'In progress': 'In progress', Planning: 'Planning', Completed: 'Completed', Paused: 'Paused', Dropped: 'Dropped' },
  progress: { not_caught_up: 'Not caught up', caught_up: 'Caught up' },
  subview: { tracks: 'Tracks', albums: 'Albums', artists: 'Artists', episodes: 'Episodes', shows: 'Shows' },
});
function fallbackOption(key, value) {
  const choices = builtInChoices[key];
  if (!choices) return String(value);
  return Object.hasOwn(choices, value) ? choices[value] : humanize(value);
}

export function filterPills(section, row, copy) {
  if (row.row_type !== 'library_query') return [];
  const pills = [];
  const add = (key, values) => {
    if (!values.length) return;
    const field = fieldFor(section, key);
    pills.push({
      key,
      label: field?.label || filterNames[key] || humanize(key),
      value: values.map(value => (field ? optionLabel(section, key, value, copy) : fallbackOption(key, value))).join(', '),
    });
  };
  if (section.media_type === 'all') {
    const field = fieldFor(section, 'media_types');
    const selected = mediaTypeValues(row);
    if (!selected.length) pills.push({ key: 'media_types', label: field?.label || copy.mediaTypes, value: copy.noMedia });
    else if (selected.length !== (field?.options?.length || 0)) add('media_types', selected);
    (field?.options || []).forEach(option => {
      if (!selected.includes(option.value) || !option.subviews?.length) return;
      pills.push({ key: `media_subview:${option.value}`, label: option.label, value: mediaSubviewLabel(row, option) });
    });
  }
  add('status', statusValues(row));
  if (section.media_type === 'music') add('subview', [row.filters?.subview || 'tracks']);
  FILTER_KEYS.forEach(key => {
    const value = row.filters?.[key];
    if (value && value !== 'all') add(key, [value]);
  });
  const tags = tagValues(row);
  if (tags.length) {
    const mode = row.filters?.tag_mode || 'or';
    pills.push({
      key: 'tag',
      label: mode === 'not' ? copy.notTagged : copy.tags,
      value: tags.join(mode === 'and' ? ' & ' : copy.or),
    });
  }
  return pills;
}

export function hasFilters(section, row, copy) {
  return filterPills(section, row, copy).some(pill => pill.key !== 'subview' && !pill.key.startsWith('media_subview:'));
}

function describeFilters(section, row, copy) {
  const statuses = statusValues(row);
  let first = copy.library;
  if (statuses.length === 1) first = optionLabel(section, 'status', statuses[0], copy);
  else if (statuses.length > 1) first = format(copy.statusCount, statuses.length);
  const parts = [first];
  const fallback = SUBVIEW_DEFAULTS[section.media_type];
  if (fallback) {
    const value = row.filters?.subview || fallback;
    const label = fieldFor(section, 'subview')?.options?.find(option => option.value === value)?.label || value;
    if (!statuses.length) parts[0] = label;
    else parts.push(label);
  }
  const labelFor = (key, value) => fieldFor(section, key)?.options?.find(option => option.value === value)?.label || value;
  FILTER_KEYS.forEach(key => {
    const value = row.filters?.[key];
    if (value && value !== 'all') parts.push(labelFor(key, value));
  });
  const tags = tagValues(row);
  if (tags.length) {
    const mode = row.filters?.tag_mode || 'or';
    parts.push((mode === 'not' ? copy.notTaggedPrefix : '')
      + tags.map(value => labelFor('tag', value)).join(mode === 'and' ? ' & ' : copy.or));
  }
  return parts.slice(0, 4).join(' • ');
}

export function autoTitle(section, row, copy) {
  if (row.row_type === 'up_next') return copy.upNext;
  if (row.row_type === 'custom_list') return row.custom_list_name || copy.listRow;
  if (row.row_type === 'recently_unrated') return copy.recentlyUnrated;
  return describeFilters(section, row, copy);
}

export function rowPlaceholder(section, row, copy) {
  if ((section.filter_fields || []).length) return autoTitle(section, row, copy);
  return row.title || autoTitle(section, row, copy);
}

export function sectionPreview(section, copy) {
  return (section.rows || [])
    .map(row => (row.custom_title || '').trim() || rowPlaceholder(section, row, copy))
    .filter(Boolean).join(', ');
}

export function sortChoices(section, row) {
  if (row.row_type === 'custom_list') return section.sort_choices?.custom_list || [];
  if (row.row_type === 'up_next') return section.sort_choices?.up_next || [];
  return section.sort_choices?.library_query || [];
}

export const defaultDirection = value => (ASCENDING.includes(value) ? 'asc' : 'desc');

// Choosing the current sort again flips its direction.
export function chooseSort(row, value) {
  row.direction = row.sort_by === value ? (row.direction === 'asc' ? 'desc' : 'asc') : defaultDirection(value);
  row.sort_by = value;
}

function defaultSort(section, rowType) {
  if (rowType === 'recently_unrated') return 'recent';
  if (rowType === 'up_next') return 'episode_feed';
  const choices = section.sort_choices?.[rowType === 'custom_list' ? 'custom_list' : 'library_query'] || [];
  if (rowType === 'library_query' && ['tv', 'anime'].includes(section.media_type)) {
    const preferred = choices.find(choice => choice.value === 'next_episode_air_date');
    if (preferred) return preferred.value;
  }
  return choices[0]?.value || 'title';
}

export function defaultFilters(section, rowType) {
  if (rowType !== 'library_query') return {};
  const defaults = {
    status: ['In progress'],
    progress: ['all', 'tv', 'anime'].includes(section.media_type) ? 'not_caught_up' : 'all',
    rating: 'all', collection: 'all', genre: '', year: '', release: 'all', source: '',
    language: '', country: '', platform: '', origin: '', format: '', author: '', tag: [], tag_mode: 'or',
  };
  if (SUBVIEW_DEFAULTS[section.media_type]) defaults.subview = SUBVIEW_DEFAULTS[section.media_type];
  if (section.media_type === 'all') {
    const options = fieldFor(section, 'media_types')?.options;
    defaults.media_types = options ? options.map(option => option.value) : [...(section.available_media_types || [])];
  }
  return defaults;
}

export function newRow(section, requestedType, clientId, copy) {
  const lastWatched = requestedType === 'last_watched';
  const notYetRated = requestedType === 'not_yet_rated';
  const upcoming = requestedType === 'upcoming';
  const preset = lastWatched || notYetRated || upcoming;
  const rowType = preset ? 'library_query' : requestedType;
  const sort = upcoming ? 'upcoming' : preset ? 'end_date' : defaultSort(section, rowType);
  const row = {
    id: null,
    client_id: clientId,
    media_type: section.media_type,
    enabled: true,
    custom_title: '',
    row_type: rowType,
    custom_list_id: null,
    custom_list_name: '',
    sort_by: sort,
    direction: rowType === 'recently_unrated' ? 'desc' : defaultDirection(sort),
    recent_show: 'album',
    hide_caught_up: false,
    filters: defaultFilters(section, rowType),
  };
  if (lastWatched) {
    row.custom_title = copy.lastWatched;
    row.filters.media_types = (section.available_media_types || []).filter(type => ['movie', 'tv'].includes(type));
    row.filters.status = ['In progress', 'Completed', 'Paused', 'Dropped'];
    row.filters.progress = 'all';
    // Each watched episode is its own card; a show-level row would collapse a binge into one.
    if (row.filters.media_types.includes('tv')) row.filters.media_subviews = { tv: 'episodes' };
  }
  if (notYetRated) {
    row.custom_title = copy.notYetRated;
    row.filters.media_types = (section.available_media_types || []).filter(type => ['movie', 'tv'].includes(type));
    row.filters.status = ['Completed'];
    row.filters.rating = 'not_rated';
    row.filters.progress = 'all';
    // Seasons are the rating level to prompt for first; the display-level
    // selector can switch this row to shows or episodes.
    if (row.filters.media_types.includes('tv')) row.filters.media_subviews = { tv: 'seasons' };
  }
  if (upcoming) {
    row.custom_title = copy.upcoming;
    // Music and podcasts have no calendar dates.
    row.filters.media_types = (section.available_media_types || []).filter(type => !['music', 'podcast'].includes(type));
    row.filters.status = ['Planning', 'In progress', 'Completed'];
    row.filters.release = 'upcoming';
    row.filters.progress = 'all';
  }
  return row;
}

// The Filter menu's levels: every server-provided field for this media type
// (Status included, beside Progress as its own field), plus a display level
// per media family. One row per field, so a field cannot be picked twice.
export function filterMenuFields(section) {
  const fields = section.filter_fields || [];
  const families = fields.find(field => field.key === 'media_types')?.options || [];
  return [...fields, ...families.filter(option => option.subviews?.length).map(option => ({
    key: `media_subview:${option.value}`, label: option.label, parent: 'media_types', options: option.subviews,
  }))];
}

export function fieldSelectionLabel(section, row, key, copy) {
  if (key === 'media_types') {
    const types = mediaTypeValues(row);
    if (types.length === 1) return optionLabel(section, key, types[0], copy);
    return types.length ? format(copy.typeCount, types.length) : copy.none;
  }
  if (key === 'status') {
    const statuses = statusValues(row);
    if (statuses.length === 1) return optionLabel(section, key, statuses[0], copy);
    if (statuses.length) return format(copy.statusCount, statuses.length);
    return fieldFor(section, key)?.options?.[0]?.label || copy.all;
  }
  if (key === 'tag') {
    const tags = tagValues(row);
    if (tags.length === 1) return tags[0];
    return tags.length ? format(copy.tagCount, tags.length) : copy.any;
  }
  const value = row.filters?.[key];
  if (!value || value === 'all') return fieldFor(section, key)?.options?.[0]?.label || copy.any;
  return optionLabel(section, key, value, copy);
}

export function isOptionSelected(row, key, value) {
  if (key === 'status') return isStatusSelected(row, value);
  if (key.startsWith('media_subview:')) return mediaSubviewValue(row, key.split(':')[1]) === value;
  if (key === 'tag') return tagValues(row).includes(value);
  if (key === 'media_types') return mediaTypeValues(row).includes(value);
  return same(value, row.filters?.[key]);
}

const toggled = (values, value) => (values.includes(value) ? values.filter(item => item !== value) : [...values, value]);

// Applies a Filter choice to the row, touching only that field. Returns true
// when the choice is complete (a single-value field) and the editor should go
// back to the field list; multi-value levels (status, tags, media types and
// display levels) return false and stay open for more toggles.
export function applyFilter(row, key, value) {
  row.filters = { ...(row.filters || {}) };
  if (key.startsWith('media_subview:')) {
    const family = key.split(':')[1];
    row.filters.media_subviews = { ...(row.filters.media_subviews || {}), [family]: value };
    if (!mediaTypeValues(row).includes(family)) row.filters.media_types = [...mediaTypeValues(row), family];
    return false;
  }
  if (key === 'media_types') row.filters.media_types = toggled(mediaTypeValues(row), value);
  else if (key === 'tag') row.filters.tag = toggled(tagValues(row), value);
  else if (key === 'status') toggleStatus(row, value);
  else {
    row.filters[key] = value;
    return true;
  }
  return false;
}

export function toggleStatus(row, value) {
  const status = value === 'all' || value === 'All' ? [] : toggled(statusValues(row), value);
  row.filters = { ...(row.filters || {}), status };
}

export function isStatusSelected(row, value) {
  if (value === 'all' || value === 'All') return statusValues(row).length === 0;
  return statusValues(row).includes(value);
}

// Clears every condition in the one Filter menu, Status included (an empty
// status list means all statuses). The media selection and its display
// levels are not conditions to clear, so they survive.
export function clearFilters(section, row) {
  const defaults = defaultFilters(section, 'library_query');
  delete defaults.subview;
  delete defaults.media_types;
  row.filters = { ...(row.filters || {}), ...defaults, status: [] };
}

export function nextTagMode(mode = 'or') {
  return mode === 'and' ? 'or' : (mode === 'or' ? 'not' : 'and');
}

// The save payload is the flat, globally ordered row list (#2356): each row
// carries its own media type, and the list order is the Home order.
export function savePayload(rows) {
  return (rows || []).map(row => ({
    id: row.id,
    media_type: row.media_type,
    enabled: true,
    custom_title: row.custom_title || '',
    row_type: row.row_type,
    custom_list_id: row.custom_list_id,
    sort_by: row.sort_by,
    direction: row.direction,
    recent_show: row.recent_show || 'album',
    hide_caught_up: row.row_type === 'up_next' && row.hide_caught_up === true,
    filters: row.filters || {},
  }));
}

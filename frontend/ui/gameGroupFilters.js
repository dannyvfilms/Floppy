// Filter state shared by the game-group catalogue page on web and Expo.
// The server owns the catalogue query; these helpers translate between the
// FilterBar toolbar model (`release`/`title`, direction, library filter) and
// the server's query vocabulary (`release_asc`/`release_desc`/`title`/`title_desc`,
// `library_only`).

export const GAME_GROUP_SORTS = [
  { value: 'release', label: 'Release date' },
  { value: 'title', label: 'Title' },
];

export function defaultGameGroupFilters() {
  return { sort: 'release', direction: 'asc', fields: { library: 'all' } };
}

export function normalizeGameGroupFilters(filters = {}) {
  const sort = filters?.sort === 'title' ? 'title' : 'release';
  const direction = filters?.direction === 'desc' ? 'desc' : 'asc';
  const library = filters?.fields?.library === 'collected' ? 'collected' : 'all';
  return { sort, direction, fields: { library } };
}

// One server sort value and library flag into the controlled FilterBar state.
// `sort` may be a FilterBar value already (`release`, `title`) or a server value.
export function gameGroupFilterState({ sort = 'release_asc', libraryOnly = false } = {}) {
  const title = String(sort || '').startsWith('title');
  const direction = /_desc$/.test(String(sort || '')) ? 'desc' : 'asc';
  return {
    sort: title ? 'title' : 'release',
    direction,
    fields: { library: libraryOnly ? 'collected' : 'all' },
  };
}

// Apply a FilterBar intent (`set`, `field`, `clearField`, `clear`) to the state.
export function applyGameGroupFilterIntent(filters, intent) {
  const current = normalizeGameGroupFilters(filters);
  if (!intent || typeof intent !== 'object') return current;
  if (intent.type === 'clear') return defaultGameGroupFilters();
  if (intent.type === 'set') {
    if (intent.key === 'sort') return { ...current, sort: intent.value === 'title' ? 'title' : 'release' };
    if (intent.key === 'direction') return { ...current, direction: intent.value === 'desc' ? 'desc' : 'asc' };
    return current;
  }
  if (intent.type === 'field' && intent.key === 'library') {
    return { ...current, fields: { ...current.fields, library: intent.value === 'collected' ? 'collected' : 'all' } };
  }
  if (intent.type === 'clearField' && intent.key === 'library') {
    return { ...current, fields: { ...current.fields, library: 'all' } };
  }
  return current;
}

export function gameGroupServerSort(filters = {}) {
  const state = normalizeGameGroupFilters(filters);
  if (state.sort === 'title') return state.direction === 'desc' ? 'title_desc' : 'title';
  return state.direction === 'desc' ? 'release_desc' : 'release_asc';
}

// Only non-default values go on the wire or in the URL; the server owns defaults.
export function gameGroupQuery(filters = {}) {
  const state = normalizeGameGroupFilters(filters);
  const query = {};
  const sort = gameGroupServerSort(state);
  if (sort !== 'release_asc') query.sort = sort;
  if (state.fields.library === 'collected') query.library_only = 'true';
  return query;
}

function encodeQuery(query) {
  return Object.entries(query)
    .filter(([, value]) => value !== undefined && value !== null && value !== '')
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
    .join('&');
}

export function gameGroupHref(baseUrl, filters = {}, { page } = {}) {
  const query = gameGroupQuery(filters);
  if (page && Number(page) > 1) query.page = String(page);
  const search = encodeQuery(query);
  return search ? `${baseUrl}?${search}` : baseUrl;
}

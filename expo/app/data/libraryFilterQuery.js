// The server stores the status filter by status name; the query names them in lower case.
export const STORED_STATUS = { planning: 'Planning', in_progress: 'In progress', paused: 'Paused', completed: 'Completed', dropped: 'Dropped' };
export const QUERY_STATUS = Object.fromEntries(Object.entries(STORED_STATUS).map(([query, stored]) => [stored, query]));

// Parameters that present the list without restricting it. A query with only
// these (the sidebar parent's explicit `status=All`) is a reset: no
// restrictive filter applies, but layout, sort and columns still come from
// the viewer's ordinary preferences (#2294).
const PRESENTATION_PARAMS = new Set([
  'status', 'layout', 'sort', 'direction', 'page', 'saved_view', 'separate_entries', 'subview', 'group_by',
]);

export function isExplicitResetQuery(params) {
  const keys = [...new Set([...params.keys()])];
  const statuses = params.getAll('status');
  return keys.length > 0
    && keys.every(key => PRESENTATION_PARAMS.has(key))
    && statuses.length > 0
    && statuses.every(value => value.toLowerCase() === 'all');
}

function queryStatuses(params) {
  return params.getAll('status')
    .filter(value => value.toLowerCase() !== 'all')
    .map(value => (value === 'No Status' ? 'no_status' : QUERY_STATUS[value] || value));
}

// One query-string-to-filters mapping for saved views and for rows that open
// Library from Home, so both land on the same filters the web media list shows.
export function filtersFromQuery(params, current) {
  return {
    ...current,
    statuses: queryStatuses(params),
    sort: params.get('sort') || 'date_added',
    direction: params.get('direction') || 'desc',
    view: params.get('layout') || current.view,
    separateEntries: params.get('separate_entries') === '1',
    rating: params.get('rating') || 'all',
    collection: params.get('collection') || 'all',
    progress: params.get('progress') || 'all',
    initial: params.get('initial') || '',
    fields: { ...current.fields, genre: params.getAll('genre').filter(Boolean), year: params.get('year') || '',
      rating: params.get('rating') || 'all', collection: params.get('collection') || 'all',
      progress: params.get('progress') || 'all', release: params.get('release') || 'all',
      ...Object.fromEntries(['implied_genre', 'source', 'media_status', 'language', 'country', 'format', 'video_format', 'author', 'provider', 'title']
        .map(key => [key, params.get(key) || ''])),
      platform: params.getAll('platform'),
      tags: [...params.getAll('tag'), ...params.getAll('tags')] },
    modes: { ...current.modes, tags: params.get('tag_mode') || 'or', platform: params.get('platform_mode') || 'or',
      genre: params.get('genre_mode') || 'or',
      title: params.get('title_mode') || 'contains' },
    ranges: {
      ...current.ranges,
      rating: { ...current.ranges.rating, from: params.get('rating_min') || '', to: params.get('rating_max') || '' },
      dateAdded: { ...current.ranges.dateAdded, from: params.get('date_added_from') || '',
        to: params.get('date_added_to') || '', within: params.get('date_added_within') || '',
        unit: params.get('date_added_within_unit') || 'days' },
      releaseDate: { ...current.ranges.releaseDate, from: params.get('release_date_from') || '',
        to: params.get('release_date_to') || '', within: params.get('release_date_within') || '',
        unit: params.get('release_date_within_unit') || 'days' },
      completedDate: { ...current.ranges.completedDate, from: params.get('completed_date_from') || '',
        to: params.get('completed_date_to') || '', within: params.get('completed_date_within') || '',
        unit: params.get('completed_date_within_unit') || 'days' },
    },
  };
}

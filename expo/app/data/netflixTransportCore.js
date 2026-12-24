// The Netflix review's server calls, in the shape the shared NetflixTriage
// component takes. Same rules as the web review: the server owns grouping,
// matching and recording.

const BASE = '/api/v1/imports/netflix';

export function createNetflixActions(request) {
  const post = (path, body) => request(`${BASE}/${path}/`, { method: 'POST', body });
  return {
    load: () => request(`${BASE}/pending/`),
    loadGroup: id => request(`${BASE}/pending/`, { query: { group: id } }),
    preview: body => post('preview', body),
    apply: items => post('apply', { items }),
    dismiss: ids => post('dismiss', { row_ids: ids }),
    restore: ids => post('restore', { row_ids: ids }),
    history: () => request(`${BASE}/history/`),
    rematch: () => post('rematch', {}),
    search: (query, mediaType) => request(`${BASE}/search/`, { query: { q: query, type: mediaType } }),
  };
}

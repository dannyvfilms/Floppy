import { mediaTypeLabel } from '../../../frontend/ui/tagTypes.js';

const TAGS_PATH = '/api/v1/tags/';

// GET /api/v1/tags/ returns id/name/created_at/item_count plus the
// type_breakdown the web Tags page shows ({media_type, count} per type).
function typesFromPayload(breakdown) {
  if (!Array.isArray(breakdown)) return [];
  return breakdown
    .filter(entry => entry && entry.media_type)
    .map(entry => ({
      key: String(entry.media_type),
      label: mediaTypeLabel(entry.media_type),
      count: Number(entry.count) || 0,
    }));
}

export function tagFromPayload(payload) {
  if (!payload || payload.id === undefined || payload.id === null) return null;
  const count = Number(payload.item_count);
  return {
    id: payload.id,
    name: String(payload.name || ''),
    displayName: String(payload.display_name || ''),
    image: String(payload.image || ''),
    mediaTypes: Array.isArray(payload.media_types) ? payload.media_types : [],
    count: Number.isFinite(count) ? count : 0,
    createdAt: payload.created_at || '',
    types: typesFromPayload(payload.type_breakdown),
  };
}

export function tagsFromPayload(payload) {
  const results = Array.isArray(payload) ? payload : payload?.results;
  if (!Array.isArray(results)) return [];
  return results.map(tagFromPayload).filter(Boolean);
}

export { sortTags } from '../../../frontend/ui/tagTypes.js';

export function createRemoteTagsActions(request) {
  return {
    mode: 'server',
    load() {
      return request(TAGS_PATH);
    },
    // The people one tag is on, for the People destination of the tag index.
    loadPeople({ tagId }) {
      return request(`/api/v1/tags/${encodeURIComponent(tagId)}/people/`);
    },
    rename({ tagId, displayName }) {
      return request(`/api/v1/tags/${encodeURIComponent(tagId)}/`, { method: 'PATCH', body: { display_name: displayName } });
    },
    loadCovers({ tagId }) {
      return request(`/api/v1/tags/${encodeURIComponent(tagId)}/cover/`);
    },
    saveCover({ tagId, base64, url }) {
      return request(`/api/v1/tags/${encodeURIComponent(tagId)}/cover/`, {
        method: 'POST', body: base64 ? { cover_base64: base64 } : { cover_url: url },
      });
    },
    removeCover({ tagId }) {
      return request(`/api/v1/tags/${encodeURIComponent(tagId)}/cover/`, { method: 'DELETE' });
    },
    remove({ tagId }) {
      return request(`/api/v1/tags/${encodeURIComponent(tagId)}/`, { method: 'DELETE' });
    },
  };
}

export function createLocalTagsActions(reason) {
  const local = async () => ({ local: true, reason });
  return {
    mode: 'local',
    reason,
    load: local,
    loadPeople: local,
    remove: local,
    rename: local,
    loadCovers: local,
    saveCover: local,
    removeCover: local,
  };
}

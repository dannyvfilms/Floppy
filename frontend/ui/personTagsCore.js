// A person's favorite and tags, on web and native.
//
// The server owns the truth: every write answers with the viewer's full tag
// list and whether the reserved Favorites tag is on the person, and the store
// replaces its state with that answer. The heart and the tag editor are two
// views of the same rows, so neither can drift from the other. Presentation
// stays in the components; this file holds no browser or native API.

const enc = encodeURIComponent;

export function personTagsPath(source, personId) {
  return `/api/v1/people/${enc(source)}/${enc(personId)}`;
}

export function normalizePersonTags(payload) {
  const tags = Array.isArray(payload?.tags) ? payload.tags : [];
  return {
    favorited: Boolean(payload?.favorited),
    tags: tags.map(tag => ({
      id: tag.id,
      name: String(tag.name || ''),
      displayName: String(tag.displayName || ''),
      mediaTypes: Array.isArray(tag.mediaTypes) ? tag.mediaTypes : [],
      hasTag: Boolean(tag.hasTag),
      owned: tag.owned !== false,
      reserved: Boolean(tag.reserved),
    })),
  };
}

// The "Your tags" preview, shaped for the shared TagPreview. Personal tags are
// their own section so they never read as provider facts about the person.
export function personTagPreview(tags, labels = {}) {
  return [{
    title: labels.title || 'Your tags',
    entries: tags.filter(tag => tag.hasTag).map(tag => ({ label: tag.displayName || tag.name, tagId: tag.id })),
    empty_label: labels.empty || 'Add tags',
  }];
}

export function createPersonTagActions(request, { source, personId }) {
  const base = personTagsPath(source, personId);
  const load = () => request(`${base}/tags/`);
  return {
    load,
    setFavorite: favorited => request(`${base}/favorite/`, { method: 'POST', body: { favorited } }),
    setTag: (tagId, applied) => request(`${base}/tags/${enc(tagId)}/`, { method: applied ? 'PUT' : 'DELETE' }),
    async createTag(name) {
      const tag = await request('/api/v1/tags/', { method: 'POST', body: { name } });
      return request(`${base}/tags/${enc(tag.id)}/`, { method: 'PUT' });
    },
    async deleteTag(tagId) {
      await request(`/api/v1/tags/${enc(tagId)}/`, { method: 'DELETE' });
      return load();
    },
  };
}

function messageOf(error, fallback) {
  if (error?.status === 409) return error.detail || 'That tag already exists.';
  return error?.detail || fallback;
}

// One store per person on screen. Writes are serialised: while one is in
// flight a second press is ignored, so a double tap cannot send two requests.
export function createPersonTagStore(initial, actions) {
  let state = { ...normalizePersonTags(initial), busy: false, error: '', open: false };
  const listeners = new Set();
  const set = patch => {
    state = { ...state, ...patch };
    listeners.forEach(listener => listener());
  };

  async function run(call, failure) {
    if (state.busy) return false;
    set({ busy: true, error: '' });
    try {
      set({ ...normalizePersonTags(await call()), busy: false });
      return true;
    } catch (error) {
      set({ busy: false, error: messageOf(error, failure) });
      return false;
    }
  }

  return {
    getState: () => state,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    // A fresh server render (for example the play totals finishing) carries
    // the same rows; take it unless a write is still in flight.
    replaceFromServer(payload) {
      if (!state.busy && payload) set(normalizePersonTags(payload));
    },
    open: () => set({ open: true, error: '' }),
    close: () => set({ open: false, error: '' }),
    setFavorite: favorited => run(() => actions.setFavorite(favorited), 'Could not update the favorite.'),
    setTag: tag => run(() => actions.setTag(tag.id, !tag.hasTag), 'Could not update the tag.'),
    createTag: name => run(() => actions.createTag(name), 'Could not create the tag.'),
    deleteTag: tag => run(() => actions.deleteTag(tag.id), 'Could not delete the tag.'),
  };
}

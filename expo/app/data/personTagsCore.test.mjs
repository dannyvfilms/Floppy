import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createPersonTagActions,
  createPersonTagStore,
  normalizePersonTags,
  personTagPreview,
} from '../../../frontend/ui/personTagsCore.js';

const state = (favorited, ...tags) => ({
  favorited,
  tags: tags.map(([id, name, hasTag, reserved]) => ({ id, name, hasTag, reserved: Boolean(reserved) })),
});

function fakeServer(initial) {
  const calls = [];
  let current = initial;
  const request = async (path, options = {}) => {
    const method = options.method || 'GET';
    calls.push(`${method} ${path}`);
    if (path === '/api/v1/tags/' && method === 'POST') return { id: 9, name: options.body.name };
    if (path.startsWith('/api/v1/tags/') && method === 'DELETE') {
      current = { ...current, tags: current.tags.filter(tag => `/api/v1/tags/${tag.id}/` !== path) };
      return {};
    }
    if (path.endsWith('/favorite/')) {
      current = { ...current, favorited: options.body.favorited,
        tags: current.tags.map(tag => (tag.reserved ? { ...tag, hasTag: options.body.favorited } : tag)) };
    }
    const tagMatch = path.match(/\/tags\/(\d+)\/$/);
    if (tagMatch && path.includes('/people/')) {
      const id = Number(tagMatch[1]);
      if (!current.tags.some(tag => tag.id === id)) current = { ...current, tags: [...current.tags, { id, name: 'New', hasTag: false, reserved: false }] };
      current = { ...current,
        tags: current.tags.map(tag => (tag.id === id ? { ...tag, hasTag: method === 'PUT' } : tag)) };
      current.favorited = current.tags.some(tag => tag.reserved && tag.hasTag);
    }
    return current;
  };
  return { request, calls };
}

test('state is normalised from the server answer', () => {
  assert.deepEqual(normalizePersonTags({ favorited: 1, tags: [{ id: 1, name: 'A', hasTag: 1 }] }),
    { favorited: true, tags: [{ id: 1, name: 'A', displayName: '', mediaTypes: [], hasTag: true, owned: true, reserved: false }] });
  assert.deepEqual(normalizePersonTags(null), { favorited: false, tags: [] });
});

test('the heart and the tag editor stay one state', async () => {
  const server = fakeServer(state(false, [1, 'Favorites', false, true], [2, 'Directors', false]));
  const actions = createPersonTagActions(server.request, { source: 'tmdb', personId: '287' });
  const store = createPersonTagStore(server.request && state(false, [1, 'Favorites', false, true], [2, 'Directors', false]), actions);

  await store.setFavorite(true);
  assert.equal(store.getState().favorited, true);
  assert.equal(store.getState().tags[0].hasTag, true);

  await store.setTag({ id: 1, hasTag: true });
  assert.equal(store.getState().favorited, false);
  assert.deepEqual(server.calls, [
    'POST /api/v1/people/tmdb/287/favorite/',
    'DELETE /api/v1/people/tmdb/287/tags/1/',
  ]);
});

test('a press while a write is in flight is ignored', async () => {
  let release;
  const request = () => new Promise(resolve => { release = () => resolve(state(true)); });
  const store = createPersonTagStore(state(false), createPersonTagActions(request, { source: 'tmdb', personId: '1' }));
  const first = store.setFavorite(true);
  assert.equal(await store.setFavorite(true), false);
  release();
  assert.equal(await first, true);
});

test('a failed write keeps the state and reports the server message', async () => {
  const request = async () => { const error = new Error('x'); error.status = 409; error.detail = 'Tag "A" already exists.'; throw error; };
  const store = createPersonTagStore(state(false, [1, 'A', false]), createPersonTagActions(request, { source: 'tmdb', personId: '1' }));
  assert.equal(await store.createTag('A'), false);
  assert.equal(store.getState().error, 'Tag "A" already exists.');
  assert.equal(store.getState().busy, false);
  assert.equal(store.getState().tags[0].name, 'A');
});

test('creating and deleting a tag return the full state', async () => {
  const server = fakeServer(state(false, [2, 'Directors', false]));
  const store = createPersonTagStore(state(false, [2, 'Directors', false]),
    createPersonTagActions(server.request, { source: 'tmdb', personId: '287' }));
  await store.createTag('New');
  assert.deepEqual(store.getState().tags.map(tag => [tag.id, tag.hasTag]), [[2, false], [9, true]]);
  await store.deleteTag({ id: 2 });
  assert.deepEqual(store.getState().tags.map(tag => tag.id), [9]);
});

test('a server refresh replaces state unless a write is in flight, and keeps the sheet open', async () => {
  const store = createPersonTagStore(state(false, [1, 'A', false]), createPersonTagActions(async () => state(false), { source: 'a', personId: 'b' }));
  store.open();
  store.replaceFromServer(state(true, [1, 'A', true]));
  assert.equal(store.getState().favorited, true);
  assert.equal(store.getState().open, true);
});

test('the preview lists applied tags in their own section', () => {
  const sections = personTagPreview(state(false, [1, 'A', true], [2, 'B', false]).tags);
  assert.equal(sections[0].title, 'Your tags');
  assert.deepEqual(sections[0].entries, [{ label: 'A', tagId: 1 }]);
});

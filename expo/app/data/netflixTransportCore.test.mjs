import assert from 'node:assert/strict';
import test from 'node:test';
import { createNetflixActions } from './netflixTransportCore.js';

function recorder(reply = {}) {
  const calls = [];
  return { calls, request: async (path, options) => { calls.push([path, options]); return reply; } };
}

test('reads and writes use the Netflix review routes', async () => {
  const { calls, request } = recorder();
  const actions = createNetflixActions(request);
  await actions.load();
  await actions.loadGroup('abc');
  await actions.preview({ group: 'abc', tmdb_id: 1 });
  await actions.apply([{ row_id: 1 }]);
  await actions.dismiss([2]);
  assert.deepEqual(calls, [
    ['/api/v1/imports/netflix/pending/', undefined],
    ['/api/v1/imports/netflix/pending/', { query: { group: 'abc' } }],
    ['/api/v1/imports/netflix/preview/', { method: 'POST', body: { group: 'abc', tmdb_id: 1 } }],
    ['/api/v1/imports/netflix/apply/', { method: 'POST', body: { items: [{ row_id: 1 }] } }],
    ['/api/v1/imports/netflix/dismiss/', { method: 'POST', body: { row_ids: [2] } }],
  ]);
});

test('search results take the shape the picker reads', async () => {
  const { request } = recorder({ results: [{ media_id: 5, title: 'Heat', year: 1995 }] });
  assert.deepEqual(await createNetflixActions(request).search('Heat', 'movie'), [
    { id: '5', title: 'Heat', year: 1995, mediaType: 'movie' },
  ]);
});

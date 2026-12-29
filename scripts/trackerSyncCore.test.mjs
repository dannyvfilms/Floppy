import assert from 'node:assert/strict';
import test from 'node:test';
import { episodeChoices, matchValues, syncSelection } from '../frontend/providers/trackerSyncCore.js';

test('only ticked titles are sent, and only ticked titles can be pulled', () => {
  const changes = [{ key: 'a' }, { key: 'b' }, { key: 'c' }];
  assert.deepEqual(syncSelection(changes, new Set(['a', 'c']), new Set(['b', 'c'])),
    { confirmed: 'true', selective: 'true', selected: ['a', 'c'], pull: ['c'] });
});

test('a whole season can only start where its full span fits', () => {
  assert.deepEqual(episodeChoices([1, 2, 3, 4, 5], [2, 4]), [1, 2, 3]);
  assert.deepEqual(episodeChoices([1, 2], [1, 2, 3]), []);
  assert.deepEqual(episodeChoices([1, 2], null), [1, 2]);
});

test('a match posts its scope from what was chosen', () => {
  const season = { season: 2, episodes: [3, 4] };
  assert.deepEqual(matchValues({ entry: { item_id: 9 }, season, episode: null }, { media_id: 77 }, '1'),
    { item_id: 9, season: 2, episode: 3, scope: 'season', mal_id: 77, mal_episode: '1' });
  assert.equal(matchValues({ entry: { item_id: 9 }, season, episode: 4 }, { media_id: 77 }, '1').scope, 'episode');
});

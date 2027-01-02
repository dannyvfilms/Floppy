import { strict as assert } from 'node:assert';
import { test } from 'node:test';
import { episodeTrackingForDetail, loadDetailHeader } from './loadDetailHeader.mjs';

test('a permanent episode uses its full watch count and the original address of each play', () => {
  const physical = { catalogItemId: 123, plays: 2, tracked: true, notes: [], history: [] };
  const identity = { mediaType: 'episode', mediaId: '7', source: 'tvdb', seasonNumber: 1, episodeNumber: 2 };
  const latest = { id: '3', identity, finishedLabel: 'Jan 3', notes: 'Latest', statusLabel: 'Completed', editable: true };
  const model = { floppy: { floppy_kind: 'episode', watch_count: 3 }, trackingEntries: { entries: [latest] } };
  const linked = episodeTrackingForDetail(model, physical);
  assert.equal(linked.plays, 3);
  assert.equal(linked.catalogItemId, 123);
  assert.deepEqual(linked.noteTarget, { id: '3', identity, text: 'Latest' });
  assert.deepEqual(linked.notes[0], { id: '3', identity, text: 'Latest', date: 'Jan 3', editable: true });
  assert.equal(linked.history[0].identity, identity);
  assert.equal(linked.history[0].date, 'Jan 3');

  model.floppy.watch_count = 0;
  model.trackingEntries.entries = [];
  assert.deepEqual(episodeTrackingForDetail(model, physical), { ...physical, plays: 0, noteTarget: null });
  assert.equal(episodeTrackingForDetail({}, physical), physical);
});

test('starts all header reads together and reveals their results together', async () => {
  const pending = new Map();
  const loaders = Object.fromEntries(['tracking', 'progress', 'scores', 'checkin'].map(key =>
    [key, () => new Promise(resolve => pending.set(key, resolve))]));
  const result = loadDetailHeader({ mediaType: 'tv' }, loaders, { tracked: false });
  await Promise.resolve();
  assert.deepEqual([...pending.keys()], ['tracking', 'progress', 'scores', 'checkin']);
  pending.get('tracking')({ tracked: true });
  pending.get('progress')({ card: 'progress' });
  pending.get('scores')({ chips: [] });
  pending.get('checkin')({ actions: [{ key: 'play' }] });
  assert.deepEqual((await result).checkin, [{ key: 'play' }]);
});

test('failed optional reads do not prevent the header from loading', async () => {
  const fail = async () => { throw new Error('unavailable'); };
  const loaders = { tracking: fail, progress: fail, scores: fail, checkin: fail, seerr: fail };
  const result = await loadDetailHeader({}, loaders, { tracked: false });
  assert.equal(result.tracking.tracked, false);
  assert.equal(result.tracking.unavailable, true);
  assert.equal(result.progress, null);
  assert.deepEqual(result.checkin, []);
  assert.deepEqual(result.scores.chips, []);
});

test('a stalled read releases the page without presenting tracking as untracked', async () => {
  const loaders = {
    tracking: () => new Promise(() => {}), progress: async () => null,
    scores: async () => ({ chips: [] }), checkin: async () => null,
  };
  const result = await loadDetailHeader({}, loaders, { tracked: false }, 5);
  assert.equal(result.tracking.unavailable, true);
});

test('a slow score source does not hold back the tracking buttons', async () => {
  const parts = [];
  let finishScores;
  const result = loadDetailHeader({}, {
    tracking: async () => ({ tracked: true }), progress: async () => null,
    scores: () => new Promise(resolve => { finishScores = resolve; }),
    checkin: async () => ({ actions: [{ key: 'play' }] }),
  }, { tracked: false }, 5000, (name, value) => parts.push([name, value]));
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.deepEqual(parts.map(([name]) => name).sort(), ['actions', 'progress']);
  assert.deepEqual(Object.fromEntries(parts).actions.checkin, [{ key: 'play' }]);
  finishScores({ chips: [] });
  await result;
  assert.deepEqual(parts.at(-1)[0], 'scores');
});

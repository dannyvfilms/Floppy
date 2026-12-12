import test from 'node:test';
import assert from 'node:assert/strict';
import { libraryGridLayout, playbackCardWidth } from '../../../frontend/ui/mediaCardSizing.js';

test('mobile playback spans the configured number of regular cards and fits content width', () => {
  assert.equal(playbackCardWidth(390, 'compact'), 358);
  assert.equal(playbackCardWidth(390, 'comfortable'), 348);
  assert.equal(playbackCardWidth(320, 'compact'), 288);
  assert.equal(playbackCardWidth(320, 'comfortable'), 288);
});

test('desktop playback spans two regular cards', () => {
  assert.equal(playbackCardWidth(1200, 'compact'), 380);
});

test('library grid fits three compact columns at phone width', () => {
  const phone = libraryGridLayout(390, 'compact');
  assert.equal(phone.gap, 12);
  assert.ok(phone.width * 3 + phone.gap * 2 <= 390 - 32 + 0.001);
  const narrowPhone = libraryGridLayout(375, 'compact');
  assert.equal(narrowPhone.width, 106);
  const comfortable = libraryGridLayout(390, 'comfortable');
  assert.ok(comfortable.width * 2 + comfortable.gap <= 390 - 32 + 0.001);
  assert.ok(libraryGridLayout(1200).width >= 128);
});

test('browse grids fit whole cards inside measured phone gutters and side rails', () => {
  for (const [layout, columns] of [['compact', 3], ['comfortable', 2]]) {
    for (const viewport of [320, 375, 390, 411.43, 440, 466, 480]) {
      for (const available of [viewport - 32, viewport - 48.25]) {
        const { width, gap } = libraryGridLayout(viewport, layout, available);
        const unused = available - width * columns - gap * (columns - 1);
        assert.ok(Number.isInteger(width));
        assert.ok(unused >= 0 && unused < columns);
      }
    }
  }
  assert.equal(libraryGridLayout(640).width, 108);
  assert.equal(libraryGridLayout(640, 'comfortable').width, 168);
  assert.deepEqual(libraryGridLayout(1024), libraryGridLayout(1024, 'comfortable'));
});

test('a rail, rotation or a narrower pane changes the grid without losing the last card', () => {
  // Window and padded content widths from the shell, including both rail edges.
  for (const [window, available, columns] of [
    [466, 360, 3], [678, 572, 4], [678, 572, 4], [669, 625, 5],
    [951, 845, 4], [951, 357, 3], [466, 360, 3], [393, 349, 3], [852, 728, 4],
  ]) {
    const { width, gap } = libraryGridLayout(window, 'compact', available);
    assert.equal(Math.floor((available + gap) / (width + gap)), columns);
  }
  assert.equal(libraryGridLayout(951, 'comfortable', 360).width, 174);
});

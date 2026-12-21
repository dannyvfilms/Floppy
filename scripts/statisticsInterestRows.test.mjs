import assert from 'node:assert/strict';
import test from 'node:test';
import { interestRows } from '../frontend/ui/statisticsInterestRows.js';

test('rating groups merge complete sums and rank by unrounded weighted averages', () => {
  const groups = {
    game: [{ group: 'shared', title: 'Shared', count: 30, scoreTenths: 2400, rows: ['g'] },
      { group: 'small', title: 'Small', count: 1, scoreTenths: 85, rows: ['s'] },
      { group: 'tie', title: 'Tie', count: 2, scoreTenths: 170, rows: [] }],
    movie: [{ group: 'shared', title: 'Shared', count: 1, scoreTenths: 100, rows: ['m'] }],
  };
  const contributors = { g: { key: 'g', title: 'Game', score: 8 },
    s: { key: 's', title: 'Small', score: 8.5 }, m: { key: 'm', title: 'Movie', score: 10 } };
  const rows = interestRows(groups, ['game', 'movie'], contributors, 'genres', { rating: true, scale: 5 });
  assert.deepEqual(rows.map(row => row.title), ['Tie', 'Small', 'Shared']);
  assert.equal(rows[2].average, 2500 / (31 * 20));
  assert.deepEqual(rows[2].rows.map(row => row.key), ['m', 'g']);
  assert.equal(rows[2].count, 31);
  assert.equal(interestRows(groups, ['movie'], contributors, 'genres', { rating: true })[0].average, 10);
});

function contributor(key, kind, minutes, extra = {}) {
  return { key, kind, title: key, minutes, count: 1, image: '', href: `/${key}`, ...extra };
}

function studio(name, { minutes, count, titleKeys, creditRank, rows }) {
  return {
    kind: rows[0]?.kind || 'game',
    group: name.toLowerCase(),
    title: name,
    minutes,
    count,
    titleKeys,
    creditRank,
    rows,
  };
}

test('three studios with the same title and duration collapse to the best-credited one', () => {
  const title = contributor('gta', 'game', 600);
  const contributors = { gta: title };
  const groups = {
    game: [
      studio('Take-Two Interactive', { minutes: 600, count: 1, titleKeys: ['game:1'], creditRank: 2, rows: ['gta'] }),
      studio('Rockstar North', { minutes: 600, count: 1, titleKeys: ['game:1'], creditRank: 0, rows: ['gta'] }),
      studio('Rockstar Games', { minutes: 600, count: 1, titleKeys: ['game:1'], creditRank: 1, rows: ['gta'] }),
    ],
  };

  const rows = interestRows(groups, ['game'], contributors, 'studios');

  assert.equal(rows.length, 1);
  assert.equal(rows[0].title, 'Rockstar North');
  assert.equal(rows[0].minutes, 600);
  assert.equal(rows[0].count, 1);
  assert.equal(rows[0].studioCount, 3);
  assert.deepEqual(rows[0].studios, ['Rockstar North', 'Rockstar Games', 'Take-Two Interactive']);
  assert.deepEqual(rows[0].rows.map(row => row.key), ['gta']);
});

test('equal duration with a different title stays separate', () => {
  const contributors = { a: contributor('a', 'game', 60), b: contributor('b', 'game', 60) };
  const groups = {
    game: [
      studio('Alpha', { minutes: 60, count: 1, titleKeys: ['game:1'], creditRank: 0, rows: ['a'] }),
      studio('Beta', { minutes: 60, count: 1, titleKeys: ['game:2'], creditRank: 0, rows: ['b'] }),
    ],
  };

  const rows = interestRows(groups, ['game'], contributors, 'studios');

  assert.equal(rows.length, 2);
  assert.ok(rows.every(row => row.studioCount === 1));
});

test('identical titles with different raw durations stay separate even when they round alike', () => {
  const contributors = { a: contributor('a', 'game', 60) };
  const groups = {
    game: [
      studio('Alpha', { minutes: 60, count: 1, titleKeys: ['game:1'], creditRank: 0, rows: ['a'] }),
      studio('Beta', { minutes: 60.4, count: 1, titleKeys: ['game:1'], creditRank: 0, rows: ['a'] }),
    ],
  };

  const rows = interestRows(groups, ['game'], contributors, 'studios');

  assert.equal(rows.length, 2);
});

test('multi-title studios with the same set in a different order consolidate without duplicating titles', () => {
  const contributors = {
    first: contributor('first', 'movie', 90),
    second: contributor('second', 'movie', 30),
  };
  const groups = {
    movie: [
      studio('Alpha', { minutes: 120, count: 2, titleKeys: ['movie:2', 'movie:1'], creditRank: 1, rows: ['second', 'first'] }),
      studio('Beta', { minutes: 120, count: 2, titleKeys: ['movie:1', 'movie:2'], creditRank: 0, rows: ['first', 'second'] }),
    ],
  };

  const rows = interestRows(groups, ['movie'], contributors, 'studios');

  assert.equal(rows.length, 1);
  assert.equal(rows[0].title, 'Beta');
  assert.equal(rows[0].count, 2);
  assert.deepEqual(rows[0].rows.map(row => row.key).sort(), ['first', 'second']);
});

test('consolidation happens before the top-twenty limit', () => {
  const contributors = { shared: contributor('shared', 'game', 100) };
  const groups = { game: [] };
  for (const [name, rank] of [['Studio One', 0], ['Studio Two', 1], ['Studio Three', 2]]) {
    groups.game.push(studio(name, { minutes: 100, count: 1, titleKeys: ['game:1'], creditRank: rank, rows: ['shared'] }));
  }
  for (let index = 0; index < 19; index += 1) {
    const key = `title-${index}`;
    contributors[key] = contributor(key, 'game', 99 - index);
    groups.game.push(studio(`Distinct ${index}`, {
      minutes: 99 - index, count: 1, titleKeys: [`game:${index + 10}`], creditRank: 0, rows: [key],
    }));
  }

  const rows = interestRows(groups, ['game'], contributors, 'studios');

  assert.equal(rows.length, 20);
  assert.ok(rows.some(row => row.title === 'Distinct 18'));
  assert.equal(rows[0].studioCount, 3);
  assert.equal(rows[0].title, 'Studio One');
});

test('grouping is recomputed for the selected media types', () => {
  const contributors = {
    game: contributor('game', 'game', 60),
    movie: contributor('movie', 'movie', 30),
  };
  const groups = {
    game: [
      studio('Alpha', { minutes: 60, count: 1, titleKeys: ['game:1'], creditRank: 0, rows: ['game'] }),
      studio('Beta', { minutes: 60, count: 1, titleKeys: ['game:1'], creditRank: 1, rows: ['game'] }),
    ],
    movie: [
      studio('Alpha', { minutes: 30, count: 1, titleKeys: ['movie:1'], creditRank: 0, rows: ['movie'] }),
      studio('Beta', { minutes: 31, count: 1, titleKeys: ['movie:1'], creditRank: 1, rows: ['movie'] }),
    ],
  };

  const gamesOnly = interestRows(groups, ['game'], contributors, 'studios');
  const allKinds = interestRows(groups, ['game', 'movie'], contributors, 'studios');

  assert.equal(gamesOnly.length, 1);
  assert.equal(gamesOnly[0].studioCount, 2);
  assert.equal(allKinds.length, 2);
});

test('a lone single-title studio stays eligible and other dimensions never consolidate', () => {
  const contributors = { a: contributor('a', 'game', 45) };
  const groups = {
    game: [
      studio('Alpha', { minutes: 45, count: 1, titleKeys: ['game:1'], creditRank: 0, rows: ['a'] }),
    ],
  };
  assert.equal(interestRows(groups, ['game'], contributors, 'studios')[0].title, 'Alpha');

  const genres = {
    game: [
      { kind: 'game', group: 'drama', title: 'Drama', minutes: 45, count: 1, rows: ['a'] },
      { kind: 'game', group: 'comedy', title: 'Comedy', minutes: 45, count: 1, rows: ['a'] },
    ],
  };
  assert.equal(interestRows(genres, ['game'], contributors, 'genres').length, 2);
});

test('snapshots without titleKeys fall back to contributor rows and alphabetical credit order', () => {
  const contributors = { a: contributor('a', 'tv', 120) };
  const groups = {
    tv: [
      studio('Zeta Productions', { minutes: 120, count: 1, rows: ['a'] }),
      studio('Alpha Productions', { minutes: 120, count: 1, rows: ['a'] }),
    ],
  };

  const rows = interestRows(groups, ['tv'], contributors, 'studios');

  assert.equal(rows.length, 1);
  assert.equal(rows[0].title, 'Alpha Productions');
  assert.equal(rows[0].studioCount, 2);
});

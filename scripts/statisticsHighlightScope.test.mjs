import assert from 'node:assert/strict';
import test from 'node:test';
import { statisticsHighlightScope } from '../frontend/ui/statisticsHighlightScope.js';

function card(key, mediaType, rank, options = {}) {
  return { key, mediaType, rank: [rank], label: key, ...options };
}

test('two selected media types compete for shared slots and combine awards for the same title', () => {
  const movie = card('engagement', 'movie', 60, { href: '/movie' });
  const game = card('engagement', 'game', 120, { href: '/game', metric: '2h', subtitle: '1 session' });
  const rated = card('rated', 'game', 10, { href: '/game', metric: '10/10' });
  const book = card('engagement', 'book', 800, { href: '/book' });
  const result = statisticsHighlightScope({
    candidatesByType: { movie: [movie], game: [game, rated], book: [book] },
    mediumByType: {
      movie: card('medium', 'movie', 60),
      game: card('medium', 'game', 120),
    },
    genresByType: {
      movie: [card('genre', 'movie', 60, { genre: 'mystery', image: 'movie.jpg', artworkMinutes: 60 })],
      game: [
        card('genre', 'game', 60, { genre: 'mystery', image: 'game.jpg', artworkMinutes: 60 }),
        card('genre', 'game', 75, { genre: 'action', image: 'action.jpg', artworkMinutes: 75 }),
      ],
    },
    memories: { byType: {
      movie: [card('first_play', 'movie', 0, { momentTime: 20 }), card('last_play', 'movie', 0, { momentTime: 20 })],
      game: [card('first_play', 'game', 0, { momentTime: 10 }), card('last_play', 'game', 0, { momentTime: 30 })],
    } },
  }, ['movie', 'game']);
  assert.deepEqual(result.cards.map(({ key }) => key), ['engagement', 'medium', 'genre']);
  assert.equal(result.cards[0].label, 'engagement · rated');
  assert.equal(result.cards[0].subtitle, '10/10');
  assert.equal(result.cards[1].subtitle, '67%');
  assert.equal(result.cards[2].metric, '2h');
  assert.equal(result.cards[2].image, 'movie.jpg');
  assert.deepEqual(result.memories.map(({ momentTime }) => momentTime), [10, 30]);
});

test('single-type standouts stay scoped to that type', () => {
  const decade = card('decade', 'movie', 60);
  const all = card('medium', 'movie', 120);
  const catalog = { all: [all], byType: { movie: [decade] } };
  assert.deepEqual(statisticsHighlightScope(catalog, []).cards, [all]);
  assert.deepEqual(statisticsHighlightScope(catalog, ['movie']).cards, [decade]);
  assert.deepEqual(statisticsHighlightScope(catalog, ['game']).cards, []);
});

test('aggregate cards keep their winners while picking unused matching covers', () => {
  const played = { image: '/played.jpg', href: '/game/played', minutes: 100 };
  const onlyOtherGenreCover = { image: '/genre.jpg', href: '/game/genre', minutes: 80 };
  const mediumCover = { image: '/medium.jpg', href: '/game/medium', minutes: 60 };
  const { cards, memories } = statisticsHighlightScope({
    candidatesByType: { game: [card('engagement', 'game', 100, played)] },
    mediumByType: {
      game: card('medium', 'game', 240, {
        ...played, title: 'Games', artworkChoices: [played, onlyOtherGenreCover, mediumCover],
      }),
    },
    genresByType: {
      game: [card('genre', 'game', 180, {
        ...played, title: 'Adventure', genre: 'adventure', artworkMinutes: 100,
        artworkChoices: [played, onlyOtherGenreCover],
      })],
    },
    memories: { byType: { game: [card('first_play', 'game', 0, played)] } },
  }, ['game', 'movie']);
  assert.deepEqual(cards.map(({ key, href }) => [key, href]), [
    ['engagement', '/game/played'], ['medium', '/game/medium'], ['genre', '/game/genre'],
  ]);
  assert.equal(cards[2].title, 'Adventure');
  assert.equal(cards[2].metric, '3h');
  assert.equal(memories[0].href, '/game/played');
});

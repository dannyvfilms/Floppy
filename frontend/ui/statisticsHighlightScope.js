import { uiMessage, uiText } from './uiText.js';

const CREDITED_ROLES = new Set(['movie', 'tv', 'anime']);
const STANDOUTS = new Set(['platform', 'album']);
const TITLE_GOALS = new Set(['engagement', 'rated']);

function best(rows, rank) {
  let winner;
  for (const row of rows) {
    if (!winner) {
      winner = row;
      continue;
    }
    const previous = rank(winner);
    const next = rank(row);
    const difference = next.map((value, index) => value - (previous[index] ?? 0)).find(Boolean);
    if (difference > 0) winner = row;
  }
  return winner;
}

function duration(minutes) {
  if (minutes < 1) return uiText('<1m');
  const total = Math.trunc(minutes);
  const hours = Math.trunc(total / 60);
  const remainder = total % 60;
  return [hours && uiMessage('%(value_1)sh', hours), remainder && uiMessage('%(value_1)sm', remainder)]
    .filter(Boolean).join(' ');
}

function genreWinner(genres) {
  const grouped = new Map();
  for (const card of genres) {
    if (!card.rank[0]) continue;
    const { minutes = 0, artwork, choices = [] } = grouped.get(card.genre) || {};
    const candidates = artwork ? [artwork, card] : [card];
    grouped.set(card.genre, {
      minutes: minutes + Number(card.rank[0]),
      artwork: best(candidates, candidate => [Number(Boolean(candidate.image)), candidate.artworkMinutes]),
      choices: [...choices, ...(card.artworkChoices || [])],
    });
  }
  const winner = best(grouped.values(), row => [row.minutes]);
  return winner && {
    ...winner.artwork,
    metric: duration(winner.minutes),
    artworkChoices: winner.choices.sort((left, right) => right.minutes - left.minutes),
  };
}

export function distinctArtwork(cards) {
  const images = new Set();
  const links = new Set();
  function reserve(cover) {
    if (cover.image) images.add(cover.image);
    if (cover.href) links.add(cover.href);
  }
  const unused = cover => !images.has(cover.image) && !(cover.href && links.has(cover.href));
  const aggregates = cards.filter(card => {
    if (card.artworkChoices?.length) return true;
    reserve(card);
    return false;
  });
  // The narrowest groups choose first without changing the visible card order.
  aggregates.sort((left, right) => left.artworkChoices.filter(unused).length - right.artworkChoices.filter(unused).length);
  for (const card of aggregates) {
    const cover = card.artworkChoices.find(unused);
    if (cover) Object.assign(card, { image: cover.image, href: cover.href });
    reserve(card);
  }
  return cards;
}

function combineTitleGoals(cards) {
  const results = [];
  const byTitle = new Map();
  for (const card of cards.filter(Boolean)) {
    const isTitle = TITLE_GOALS.has(card.key) && card.href;
    const previous = isTitle && byTitle.get(card.href);
    if (previous) {
      previous.label = `${previous.label} · ${card.label}`;
      previous.subtitle = card.metric || previous.subtitle;
      continue;
    }
    const entry = { ...card };
    if (isTitle) byTitle.set(card.href, entry);
    results.push(entry);
  }
  return distinctArtwork(results);
}

export function statisticsHighlightScope(catalog, selected) {
  const memories = catalog.memories || {};
  if (!selected.length) return { cards: catalog.all || [], memories: memories.all || [] };
  if (selected.length === 1) {
    return { cards: catalog.byType?.[selected[0]] || [], memories: memories.byType?.[selected[0]] || [] };
  }

  const candidates = selected.flatMap(kind => catalog.candidatesByType?.[kind] || []);
  const winner = (key, eligible = () => true) =>
    best(candidates.filter(card => card.key === key && eligible(card)), card => card.rank);
  const engagement = winner('engagement', card => card.rank[0] > 0);
  const rated = winner('rated');
  const creator = winner('creator', card => !CREDITED_ROLES.has(card.mediaType) && card.rank[0] > 0);
  const mediums = selected.map(kind => catalog.mediumByType?.[kind]).filter(Boolean);
  const medium = best(mediums, card => card.rank);
  const totalMinutes = mediums.reduce((sum, card) => sum + Number(card.rank[0]), 0);
  const topMedium = medium && { ...medium, subtitle: `${Math.round(medium.rank[0] * 100 / totalMinutes)}%` };
  const genre = genreWinner(selected.flatMap(kind => catalog.genresByType?.[kind] || []));
  const represented = new Set([engagement, rated, creator, medium].filter(Boolean).map(card => card.mediaType));
  const standout = best(candidates.filter(card => STANDOUTS.has(card.key)),
    card => [Number(!represented.has(card.mediaType)), ...card.rank]);
  const moments = selected.flatMap(kind => memories.byType?.[kind] || []);
  const momentWinners = [['first_play', -1], ['last_play', 1], ['today_release', 0], ['today_personal', 0]]
    .map(([key, direction]) => best(moments.filter(card => card.key === key), card => [(card.momentTime || 0) * direction]))
    .filter(Boolean);
  return { cards: combineTitleGoals([engagement, rated, topMedium, creator, genre, standout]), memories: momentWinners };
}

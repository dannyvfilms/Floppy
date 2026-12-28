// What the tracker view posts, kept apart from drawing so it can be tested on its own.

/** A confirmed review: every ticked title, and which of those are pulled instead of sent. */
export function syncSelection(changes, ticked, pulled) {
  const selected = changes.map(entry => entry.key).filter(key => ticked.has(key));
  return { confirmed: 'true', selective: 'true', selected, pull: selected.filter(key => pulled.has(key)) };
}

/** The tracker episodes a match may start at. A whole season needs room for its span: gaps keep their numbers. */
export function episodeChoices(available, seasonEpisodes) {
  if (!seasonEpisodes?.length) return available;
  const span = Math.max(...seasonEpisodes) - Math.min(...seasonEpisodes) + 1;
  return available.slice(0, Math.max(0, available.length - span + 1));
}

export function matchValues({ entry, season, episode }, chosen, first) {
  return {
    item_id: entry.item_id, season: season.season, episode: episode ?? season.episodes[0],
    scope: episode === null ? 'season' : 'episode', mal_id: chosen.media_id, mal_episode: first,
  };
}

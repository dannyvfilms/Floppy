import { uiCount, uiLabels } from './uiText.js';
// Pure rules behind the Netflix review: which plays are ready, what each one
// would add, and the page's words. Shared by the web island and the native
// screen. src/integrations/netflix_labels.py holds the same words, translated.

import { formatDisplayText, parseDateValue } from './dateTime.js';

export const DEFAULT_LABELS = uiLabels({
  loading: 'Loading',
  failed: 'Something went wrong. Try again.',
  retry: 'Try again',
  empty: 'All caught up',
  emptyDetail: 'Every Netflix play has a title.',
  more: 'More actions',
  close: 'Close',
  cancel: 'Cancel',
  likely: 'Likely matches',
  needs: 'Needs your pick',
  addAll: 'Add all %(count)s',
  add: 'Add %(count)s',
  addNone: 'Add',
  adding: 'Adding',
  progress: 'Adding %(done)s of %(count)s',
  plays: '%(count)s plays',
  onePlay: '1 play',
  fits: '%(fits)s of %(count)s plays',
  choose: 'Choose title',
  change: 'Change title',
  edit: 'Review plays',
  skip: 'Skip',
  skipPlay: 'Skip this play',
  undo: 'Undo',
  added: 'Added %(plays)s.',
  skipped: 'Skipped %(name)s.',
  someFailed: '%(plays)s could not be added.',
  history: 'History',
  historyNote: 'Your last 100 decisions.',
  historyEmpty: 'Nothing decided yet',
  historySkipped: 'Skipped',
  restore: 'Restore',
  rematch: 'Match again',
  rematchQueued: 'Matching again. This takes a few minutes.',
  match: 'Title',
  movie: 'Movie',
  tv: 'TV show',
  search: 'Search titles',
  noResults: 'No results. Try a shorter title.',
  unavailable: 'TMDB is unavailable. Try again.',
  toFix: 'Needs a look',
  ready: 'Ready',
  showMore: 'Show more',
  date: 'Date',
  season: 'Season',
  chooseEpisode: 'Choose',
  otherEpisodes: 'Other seasons',
  searchEpisodes: 'Search episodes',
  order: 'Number in watch order',
  leftHelp: 'Plays you leave empty stay here.',
  reason_ambiguous: 'Several titles share this name',
  reason_no_match: 'No title found',
  reason_no_episode: 'Episode needed',
  reason_episode_not_found: 'Episode not found',
  reason_provider: 'TMDB was unavailable',
  reason_date: 'Date needed',
  reason_unknown: 'Not matched',
});

export const APPLY_SLICE = 100;
export const SKIP = 'skip';

export function fill(template, values) {
  return template.replace(/%\((\w+)\)s/g, (whole, key) => (key in values ? String(values[key]) : whole));
}

export function playsText(count, labels) {
  // The web catalog supplies all the locale's plural forms. Other hosts pass
  // their own labels, including the singular form with the number built in.
  if (typeof ngettext === 'function') return uiCount('%(count)s play', '%(count)s plays', count);
  return count === 1 ? labels.onePlay : fill(labels.plays, { count });
}

export const formatDay = value => {
  const parts = parseDateValue(value);
  return parts ? formatDisplayText(parts, false, false) : '';
};

/** "Apr 3, 2023" for one day, "Apr 3 – May 2, 2023" for a span; the year repeats only when it changes. */
export function dateSpan({ firstWatched, lastWatched }) {
  if (!firstWatched) return '';
  const [first, last] = [firstWatched, lastWatched].map(formatDay);
  if (first === last) return first;
  const year = `, ${lastWatched.slice(0, 4)}`;
  return `${last.endsWith(year) && first.endsWith(year) ? first.slice(0, -year.length) : first} – ${last}`;
}

export function showTitle(show) {
  return show.year ? `${show.title} (${show.year})` : show.title;
}

/** What Netflix called one play, without the show name the sheet already has. */
export function playName(title, groupName) {
  const prefix = `${groupName}:`.toLowerCase();
  return title.toLowerCase().startsWith(prefix) ? title.slice(prefix.length).trim() || title : title;
}

/** Entries with plays ready to add come first; the others wait for a choice. */
export function splitGroups(groups) {
  return {
    likely: groups.filter(group => group.ready.length),
    needs: groups.filter(group => !group.ready.length),
  };
}

/** What still stops a group. Once it has a title, the title is no longer the question. */
export function openQuestion({ match, reason }) {
  return match && ['ambiguous', 'no_match'].includes(reason) ? 'no_episode' : reason;
}

const episodeKey = (season, episode) => `${season}:${episode}`;

function episodeLabel({ season, episode, name }) {
  const code = `S${season} E${episode}`;
  return { value: episodeKey(season, episode), label: name ? `${code} · ${name}` : code, displayLabel: code };
}

/** The episodes of the play's own season first; every other one behind a search. */
export function episodeChoices(episodes, season, labels) {
  const own = season ?? episodes[0]?.season;
  return {
    options: [
      ...episodes.filter(episode => episode.season === own).map(episodeLabel),
      { value: SKIP, label: labels.skipPlay, displayLabel: labels.skip },
    ],
    customOptions: episodes.filter(episode => episode.season !== own).map(episodeLabel),
  };
}

/**
 * What one play would do right now. `choice` is the title picked for the entry,
 * `result` the server's preview of this play under it, `edit` the person's own
 * `{ episode: 'season:episode' | 'skip', date }`.
 */
export function playState(row, choice, result, edit = {}) {
  if (edit.episode === SKIP) return { ok: false, skip: true, value: SKIP };
  const date = row.watchedAt || edit.date || null;
  if (!choice || !result) return { ok: false, date, value: '' };
  if (choice.mediaType === 'movie') return { ok: Boolean(date), date, value: '' };
  const located = !result.problem || result.problem === 'date';
  const at = located ? result : result.guess;
  const value = edit.episode ?? (at?.episode ? episodeKey(at.season, at.episode) : '');
  if (!value) return { ok: false, date, value };
  const [season, episode] = value.split(':').map(Number);
  return { ok: Boolean(date), date, season, episode, value };
}

export function recordItem(row, choice, state) {
  const item = { row_id: row.id, tmdb_id: Number(choice.id), media_type: choice.mediaType };
  if (choice.mediaType === 'tv') Object.assign(item, { season: state.season, episode: state.episode });
  if (!row.watchedAt) item.date = state.date;
  return item;
}

/** Whether Netflix named no episode at all, so counting is the way in. */
export function countable(results) {
  return results.length > 1 && results.every(result => result.problem === 'no_episode');
}

export function slices(items, size = APPLY_SLICE) {
  const out = [];
  for (let index = 0; index < items.length; index += size) out.push(items.slice(index, index + size));
  return out;
}

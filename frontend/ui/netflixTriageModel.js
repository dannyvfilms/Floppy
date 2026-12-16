// Pure rules behind the Netflix review: what a row would record, whether that
// is clean enough to record without another look, and the words for each
// failure. Shared by the web island and the native screen.

export const DEFAULT_LABELS = {
  title: 'Netflix review',
  intro: 'Rows from your Netflix history that could not be matched on their own, grouped by show. Fix a group once; rows that match cleanly are recorded together.',
  netflixReported: 'Netflix reported',
  moreRows: '+ %(count)s more rows',
  filter: 'Filter by title',
  loading: 'Loading',
  failed: 'Something went wrong. Try again.',
  retryLoad: 'Try again',
  empty: 'Nothing to review.',
  needLook: '%(count)s rows to review',
  groups: '%(count)s groups',
  rows: '%(count)s rows',
  noShow: 'No show chosen',
  unreadableDates: 'Unreadable dates',
  unmatchedTitles: 'Unmatched titles',
  ambiguousTitles: 'Titles with several matches',
  clean: '%(count)s ready',
  look: '%(count)s need a look',
  fits: 'fits %(fits)s of %(count)s',
  matchSummary: '%(fits)s of %(count)s rows match this show. Fix or dismiss the rest.',
  allMatch: 'Every row matches. Record to finish this group.',
  chooseShow: 'Choose show',
  season: 'Season',
  episode: 'Episode',
  auto: 'From the title',
  showRows: 'Show rows',
  hideRows: 'Hide rows',
  recordClean: 'Record %(count)s ready rows',
  dismissGroup: 'Dismiss group',
  confirmDismiss: 'Press again to dismiss %(count)s rows',
  dismissRow: 'Dismiss row',
  searchRow: 'Search TMDB',
  search: 'Search',
  searching: 'Searching',
  noResults: 'No results. Try a shorter title.',
  movie: 'Movie',
  tv: 'TV show',
  selected: '%(count)s selected',
  selectRow: 'Select row',
  selectAll: 'Select all rows',
  numberInOrder: 'Number in watch order',
  fromEpisode: 'from episode',
  dismissSelected: 'Dismiss selected',
  readyRows: '%(count)s rows are ready to record.',
  review: 'Review',
  hide: 'Hide',
  showMore: 'Show more',
  watchedDate: 'Watched date (YYYY-MM-DD)',
  recording: 'Recording %(done)s of %(count)s',
  recorded: 'Recorded %(count)s rows.',
  recordErrors: '%(count)s rows could not be recorded.',
  dismissedRows: 'Dismissed %(count)s rows.',
  history: 'Recorded and dismissed rows',
  rematch: 'Re-run auto-matching',
  reason_ambiguous: 'Several TMDB titles share this name. Pick the one you watched.',
  reason_no_match: 'TMDB search found no title with this name. Search for it, or export your history in English.',
  reason_no_episode: 'Netflix gave no season or episode. Number the rows in the order you watched them.',
  reason_episode_not_found: 'The show was found, but not these episodes.',
  reason_date: 'Netflix wrote a date that could not be read. Set it to record the row.',
  reason_unknown: 'These rows could not be matched automatically.',
  problem_no_show: 'No show chosen',
  problem_no_title: 'No title chosen',
  problem_no_episode: 'Netflix gave no episode',
  problem_episode_not_found: 'Episode name not found',
  problem_no_season: 'Season unknown',
  problem_missing_episode: 'That episode is not in the season',
  problem_date: 'Date needed',
  problem_provider: 'TMDB is unavailable',
};

export const APPLY_SLICE = 100;

export function fill(template, values) {
  return template.replace(/%\((\w+)\)s/g, (whole, key) => (key in values ? String(values[key]) : whole));
}

export const isDate = value => /^\d{4}-\d{2}-\d{2}$/.test(value || '')
  && !Number.isNaN(Date.parse(value));

export const pad = number => String(number).padStart(2, '0');

/**
 * What one row would record right now.
 * `choice` is the group's show, `match` its preview result, `edit` the
 * person's own change to this row.
 */
export function rowState(row, group, choice, match, edit = {}) {
  const date = row.watchedAt || (isDate(edit.date) ? edit.date : null);
  const picked = edit.pick || null;
  const show = picked || (group.kind === 'show' ? choice : null);
  if (!show) return { ok: false, date, problem: group.kind === 'show' ? 'no_show' : 'no_title' };
  const mediaType = show.mediaType || 'tv';
  if (mediaType === 'movie') {
    return { ok: Boolean(date), date, mediaType, show, problem: date ? '' : 'date' };
  }
  const season = edit.season ?? match?.season ?? row.seasonNumber ?? null;
  const manual = edit.episode != null;
  const episode = manual ? edit.episode : match?.episode ?? row.episodeNumber ?? null;
  let problem = '';
  if (episode == null) problem = match?.problem && match.problem !== 'date' ? match.problem : 'no_episode';
  else if (season == null) problem = 'no_season';
  // A typed season or episode replaces the preview's verdict; the server still
  // refuses an episode TMDB does not have.
  else if (!manual && edit.season == null && match && !match.ok && match.problem !== 'date') problem = match.problem;
  if (!problem && !date) problem = 'date';
  return {
    ok: !problem,
    date,
    mediaType,
    show,
    season,
    episode,
    episodeName: manual ? '' : match?.episodeName || '',
    problem,
  };
}

export function recordItem(row, state) {
  const item = { row_id: row.id, tmdb_id: Number(state.show.id), media_type: state.mediaType };
  if (state.mediaType === 'tv') {
    item.season = state.season;
    item.episode = state.episode;
  }
  if (!row.watchedAt) item.date = state.date;
  return item;
}

export function slices(items, size = APPLY_SLICE) {
  const out = [];
  for (let index = 0; index < items.length; index += size) out.push(items.slice(index, index + size));
  return out;
}

export function groupName(group, labels) {
  if (group.kind === 'show') return group.name;
  if (group.kind === 'date') return labels.unreadableDates;
  return group.reason === 'ambiguous' ? labels.ambiguousTitles : labels.unmatchedTitles;
}

export function filterGroups(groups, text, labels) {
  const needle = text.trim().toLowerCase();
  if (!needle) return groups;
  return groups.filter(group => [groupName(group, labels), ...group.samples]
    .some(value => value.toLowerCase().includes(needle)));
}

export function showTitle(show) {
  return show.year ? `${show.title} (${show.year})` : show.title;
}

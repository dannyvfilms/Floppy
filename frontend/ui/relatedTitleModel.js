import { uiLabels, uiText } from './uiText.js';

// Pure Related Titles display-mode logic (#2335), shared by web and native.
// The server tags each section with a stable category; sections without one
// fall back to deriving it from their id so older payloads keep working.

export const RELATED_CATEGORY_ORDER = [
  'series', 'other_editions', 'collections', 'sequels', 'prequels',
  'parent_game', 'expansions', 'standalone_expansions', 'expanded_games', 'dlcs', 'remakes',
  'remasters', 'soundtracks', 'similar', 'related', 'related_anime',
  'related_manga', 'related_games',
];

export const RELATED_CATEGORY_LABELS = uiLabels({
  series: 'Series',
  other_editions: 'Other Editions',
  collections: 'Collections',
  sequels: 'Sequels',
  prequels: 'Prequels',
  parent_game: 'Parent game',
  expansions: 'Expansions',
  standalone_expansions: 'Standalone expansions',
  expanded_games: 'Expanded games',
  dlcs: 'DLCs',
  remakes: 'Remakes',
  remasters: 'Remasters',
  soundtracks: 'Soundtracks',
  similar: 'Similar media',
  related: 'Related media',
  related_anime: 'Related anime',
  related_manga: 'Related manga',
  related_games: 'Related games',
});

const KNOWN = new Set([...RELATED_CATEGORY_ORDER, 'recommendations']);

// Steam DLCs render outside the section list; they are the dlcs category.
export const STEAM_DLCS_CATEGORY = 'dlcs';

export function relatedCategoryForSection(section, mediaType) {
  if (section?.category) return section.category;
  const id = String(section?.id || '');
  if (KNOWN.has(id)) return id;
  // Provider-named sections (a series or collection name) normalize to the
  // matching stable category, mirroring app.detail_related.related_category.
  return mediaType === 'movie' ? 'collections' : 'series';
}

// Modes offered in the picker: All plus every supported or present category,
// in canonical order. A saved mode stays selectable even when this title has
// no section in that category.
export function relatedModeOptions({ sections = [], steamDlcs = [], supportedCategories = [], mediaType } = {}) {
  const present = new Set();
  sections.filter(section => section?.items?.length)
    // Recommendations is an independently configurable section, never a mode.
    .filter(section => relatedCategoryForSection(section, mediaType) !== 'recommendations')
    .forEach(section => present.add(relatedCategoryForSection(section, mediaType)));
  if (steamDlcs?.length) present.add(STEAM_DLCS_CATEGORY);
  const offered = new Set(
    [...supportedCategories, ...present].filter(category => category !== 'recommendations'),
  );
  return ['all', ...RELATED_CATEGORY_ORDER.filter(category => offered.has(category)),
    ...[...offered].filter(category => !RELATED_CATEGORY_ORDER.includes(category)).sort()];
}

export function normalizeRelatedMode(mode, options) {
  return options.includes(mode) ? mode : 'all';
}

// Apply a display mode locally: no fetching, no payload changes. A valid but
// unavailable mode suppresses every section instead of falling back to All.
export function selectRelatedSections(sections = [], mode, mediaType) {
  if (!mode || mode === 'all') return sections;
  return sections.filter(section => {
    const category = relatedCategoryForSection(section, mediaType);
    return category === mode || category === 'recommendations';
  });
}

export function selectSteamDlcs(steamDlcs = [], mode) {
  if (!steamDlcs?.length) return [];
  return !mode || mode === 'all' || mode === STEAM_DLCS_CATEGORY ? steamDlcs : [];
}

export function relatedModeLabel(mode, labels) {
  if (!mode || mode === 'all') return labels?.relatedAll || uiText('All');
  return labels?.relatedCategories?.[mode] || RELATED_CATEGORY_LABELS[mode] || mode;
}

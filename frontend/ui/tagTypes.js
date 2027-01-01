// How a tag reads: its shown name, the media types that use it, and the filter
// both the Tags page and the tag pickers apply. Pure, so web and native share it.

export const ALL_TYPES = 'all';

const TYPE_LABELS = {
  tv: 'TV', movie: 'Movies', anime: 'Anime', manga: 'Manga', game: 'Games', boardgame: 'Board games',
  book: 'Books', comic: 'Comics', music: 'Music', podcast: 'Podcasts', video: 'Videos', youtube: 'YouTube',
  people: 'People',
};

export const mediaTypeLabel = key => TYPE_LABELS[key] || String(key || '').replace(/^./, first => first.toUpperCase());

export const tagLabel = tag => tag?.displayName || tag?.name || '';

export function sortTags(tags, sort = 'name') {
  const byName = (left, right) => tagLabel(left).toLowerCase().localeCompare(tagLabel(right).toLowerCase());
  return [...tags].sort(sort === 'count' ? (left, right) => right.count - left.count || byName(left, right) : byName);
}

// "Music, Movies +2": short enough to sit on one line under the tag's name.
export function typeSummary(types = [], limit = 2) {
  const labels = types.slice(0, limit).map(mediaTypeLabel).join(', ');
  return types.length > limit ? `${labels} +${types.length - limit}` : labels;
}

// The media type a title's tags are filed under: parts count towards the whole.
export function itemTypeKey(mediaType, libraryMediaType) {
  const key = { season: 'tv', episode: 'tv', comic_issue: 'comic' }[mediaType] || mediaType;
  return key === 'tv' && libraryMediaType === 'anime' ? 'anime' : key;
}

export function typeOptions(tags = [], include) {
  const keys = new Set(tags.flatMap(tag => tag.mediaTypes || []));
  if (include && include !== ALL_TYPES) keys.add(include);
  const options = [...keys].map(key => ({ value: key, label: mediaTypeLabel(key) }))
    .sort((left, right) => left.label.localeCompare(right.label));
  return [{ value: ALL_TYPES, label: 'All media types' }, ...options];
}

// A picker starts on the type being tagged, unless no tag uses it yet.
export function startingType(tags = [], itemType) {
  return itemType && tags.some(tag => tag.mediaTypes?.includes(itemType)) ? itemType : ALL_TYPES;
}

export function tagsOfType(tags = [], type = ALL_TYPES, keep) {
  if (!type || type === ALL_TYPES) return tags;
  return tags.filter(tag => tag.mediaTypes?.includes(type) || keep?.has(tag.id));
}

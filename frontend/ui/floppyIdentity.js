// Pure Floppy permanent-identity and metadata-field constants/parsers shared by
// universal components, browser adapters and Expo transports.

export const FLOPPY_KINDS = ['movie', 'show', 'season', 'episode'];
export const FLOPPY_UUID_PATTERN = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';

export const METADATA_FIELDS = {
  title: 'Title',
  description: 'Description',
  poster: 'Poster',
  backdrop: 'Backdrop',
  logo: 'Logo',
  episode_thumbnail: 'Episode thumbnail',
  release_date: 'Release date',
};

export const METADATA_PROVIDERS = {
  tmdb: 'TMDB',
  tvdb: 'TheTVDB',
  imdb: 'IMDb',
  mal: 'MyAnimeList',
  trakt: 'Trakt',
  simkl: 'Simkl',
};

export const METADATA_CATALOGS = ['tmdb', 'tvdb', 'imdb', 'mal'];

export const METADATA_PROVIDER_ALIASES = {
  tmdb: 'tmdb',
  thetvdb: 'tvdb',
  tvdb: 'tvdb',
  imdb: 'imdb',
  myanimelist: 'mal',
  mal: 'mal',
  trakt: 'trakt',
  simkl: 'simkl',
};

export const EDITION_REQUIRED_MESSAGE = 'Choose an edition for this watch.';

const FLOPPY_KIND_GROUP = FLOPPY_KINDS.join('|');
const FLOPPY_REF_RE = new RegExp(`(?:^|/floppy/(?:${FLOPPY_KIND_GROUP})/)(${FLOPPY_UUID_PATTERN})/?(?:[?#].*)?$`, 'i');
const FLOPPY_PATH_RE = new RegExp(`(?:^|/)floppy/(${FLOPPY_KIND_GROUP})/(${FLOPPY_UUID_PATTERN})/?$`, 'i');
const FLOPPY_ACTION_API_RE = new RegExp(`^/(?:[a-z0-9_-]+/)*(api/v1/floppy/(${FLOPPY_KIND_GROUP})/(${FLOPPY_UUID_PATTERN})/(watch|link|unlink)/)$`, 'i');
const METADATA_FIELD_TEMPLATE_RE = new RegExp(`^/(?:[a-z0-9_-]+/)*(api/v1/floppy/(?:${FLOPPY_KIND_GROUP})/${FLOPPY_UUID_PATTERN}/fields/)\\{field\\}/$`, 'i');
const FIELD_NAME_RE = /^[a-z_]+$/;

/** Extract a Floppy UUID from a bare UUID or permanent /floppy/{kind}/{uuid}/ URL. */
export function parseFloppyRef(text) {
  return typeof text === 'string' ? (text.trim().match(FLOPPY_REF_RE)?.[1] ?? null) : null;
}

/** Parse a URL pathname for /floppy/{kind}/{uuid}/ (tolerating deployment base prefixes). */
export function parseFloppyPath(pathname) {
  const match = typeof pathname === 'string' ? pathname.match(FLOPPY_PATH_RE) : null;
  return match ? { floppyKind: match[1].toLowerCase(), floppyId: match[2] } : null;
}

/**
 * Validate a Floppy API action URL (watch/link/unlink), strip any deployment
 * prefix, and optionally confirm it targets the expected kind/id/operation.
 */
export function resolveFloppyActionPath(path, expected) {
  const match = typeof path === 'string' ? path.match(FLOPPY_ACTION_API_RE) : null;
  if (!match) return null;
  const [, apiPath, kind, id, action] = match;
  if (expected) {
    if (expected.kind && kind.toLowerCase() !== String(expected.kind).toLowerCase()) return null;
    if (expected.id && id.toLowerCase() !== String(expected.id).toLowerCase()) return null;
    if (expected.action && action.toLowerCase() !== String(expected.action).toLowerCase()) return null;
  }
  return `/${apiPath}`;
}

/**
 * Build the path, method and body for saving/clearing a private metadata field
 * override. Set `stripPrefix: true` when the session prepends its own base path.
 */
export function metadataFieldRequest(template, field, value, { stripPrefix = false } = {}) {
  const match = typeof template === 'string' ? template.match(METADATA_FIELD_TEMPLATE_RE) : null;
  if (!match || typeof field !== 'string' || !FIELD_NAME_RE.test(field)) return null;
  const path = stripPrefix ? `/${match[1]}${field}/` : template.replace('{field}', encodeURIComponent(field));
  return value === null
    ? { path, method: 'DELETE', body: undefined }
    : { path, method: 'PUT', body: { value } };
}

/** Map a FloppyIdentityControls command + payload to its key in identity_actions. */
export function floppyActionKey(command, payload = {}) {
  if (payload.relationship === 'source') return `source_${command}`;
  if (command === 'link') return payload.scope === 'shared' ? 'shared_link' : 'personal_link';
  return command;
}

/** Format edition choices for both FloppyIdentityControls and TrackForm. */
export function floppyEditionOptions(editions = []) {
  return [
    { value: '', label: 'Choose an edition' },
    ...editions.map(row => ({ value: row.floppy_id, label: `${row.title} (${row.source})` })),
  ];
}

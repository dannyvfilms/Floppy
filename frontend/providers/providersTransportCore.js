import { resolveServerUrl } from '../ui/serverUrl.js';

// The provider endpoints, as one set of actions. The web page and the app each supply `request`, so a tab
// reads and writes the same way on both.

const BASE = '/api/v1/providers/';
const slugPath = (slug, suffix = '') => `${BASE}${encodeURIComponent(slug)}/${suffix}`;

const array = value => (Array.isArray(value) ? value : []);

// The directory endpoint returns the shared directory model (filters, options,
// items). Each item carries its connection status so the list shows health.
export function directoryFromPayload(payload, serverUrl = '') {
  const model = payload && typeof payload === 'object' ? payload : {};
  return {
    ...model,
    filters: { q: '', capability: '', media: '', ...(model.filters || {}) },
    capabilities: array(model.capabilities),
    media: array(model.media),
    items: array(model.items)
      .filter(item => item && item.slug)
      .map(item => (item.logo ? { ...item, logo: resolveServerUrl(item.logo, serverUrl) } : item)),
    canPin: model.canPin !== false,
  };
}

// A choice can carry a logo (the send platforms); the app needs its full address.
function withOptionLogos(forms, serverUrl) {
  if (!forms || typeof forms !== 'object') return {};
  const option = item => (item.logo ? { ...item, logo: resolveServerUrl(item.logo, serverUrl) } : item);
  return Object.fromEntries(Object.entries(forms).map(([key, form]) => [key, form?.fields
    ? { ...form, fields: form.fields.map(field => (field.type === 'multi_select'
      ? { ...option(field), options: field.options.map(option) } : field)) }
    : form]));
}

// The detail endpoint returns the shared provider page model plus the pieces each tab body needs.
export function detailFromPayload(payload, serverUrl = '') {
  const data = payload && typeof payload === 'object' ? payload : {};
  const page = { ...(data.page || {}) };
  if (page.provider?.logo) page.provider = { ...page.provider, logo: resolveServerUrl(page.provider.logo, serverUrl) };
  const connection = data.connection || {};
  return {
    slug: data.slug || '',
    page,
    state: data.state || {},
    pinned: Boolean(data.pinned),
    readOnly: Boolean(data.readOnly),
    connection,
    settingsModel: {
      tab: page.tab,
      labels: page.labels,
      credentials: data.credentials || undefined,
      account: connection.account || undefined,
      setupGuides: array(data.guides),
      guideCopy: data.guideCopy || {},
      guidesSessionRequired: Boolean(data.guidesSessionRequired),
    },
    importPreferences: data.importPreferences || null,
    fileImport: data.fileImport && typeof data.fileImport === 'object' ? data.fileImport : null,
    // One upload per saved connection, for providers that hold several.
    fileImports: array(data.fileImports),
    forms: withOptionLogos(data.forms, serverUrl),
    // Two-way tracker sync (MyAnimeList): its last run, matches and copy.
    trackerSync: data.trackerSync || null,
    // Sync now for an import that uses a saved account, with what it last did.
    accountImport: data.accountImport || null,
    // Where to settle rows an import could not match (Netflix).
    importReview: data.importReview || null,
    // Ask the service whether the saved sign-in still works once the tab is drawn (Plex).
    checkOnOpen: Boolean(data.checkOnOpen),
    // Read-only facts an Activity tab leads with.
    statusGroups: array(data.statusGroups),
  };
}

export function importBody({ username, mode, frequency, time, media_types }) {
  const body = { user: String(username || '').trim() };
  if (mode) body.mode = mode;
  body.frequency = frequency || 'once';
  if (time) body.time = time;
  if (media_types?.length) body.media_types = media_types;
  return body;
}

export function credentialsBody(kind, values) {
  const clean = {};
  for (const [name, value] of Object.entries(values || {})) {
    if (typeof value === 'string' && value.trim() !== '') clean[name] = value.trim();
  }
  return { scope: kind === 'personal' ? 'personal' : 'instance', values: clean };
}

export function createRemoteProvidersActions(request, serverUrl = '') {
  const send = (method, path, body) => request(path, { method, body: body === undefined ? {} : body });
  return {
    mode: 'server',
    serverUrl,
    directory: filters => request(BASE, { query: Object.fromEntries(Object.entries(filters || {}).filter(([, value]) => value)) }),
    detail: (slug, tab) => request(slugPath(slug), { query: tab ? { tab } : undefined }),
    pin: (slug, pinned) => send('POST', `${BASE}pin/`, { provider: slug, pinned: Boolean(pinned) }),
    connect: (slug, values) => send('POST', slugPath(slug, 'connect/'), values || {}),
    disconnect: (slug, body) => send('POST', slugPath(slug, 'disconnect/'), body || {}),
    loadFieldPreferences: () => request('/api/v1/user/metadata-preferences/'),
    saveFieldPreferences: values => send('PATCH', '/api/v1/user/metadata-preferences/', values),
    metadataAction: (slug, body) => send('POST', slugPath(slug, 'metadata/'), body),
    startLink: (slug, body) => send('POST', slugPath(slug, 'connect/start/'), body || {}),
    pollLink: slug => request(slugPath(slug, 'connect/poll/')),
    cancelLink: slug => send('POST', slugPath(slug, 'connect/cancel/')),
    saveCredentials: (slug, kind, values) => send('PUT', slugPath(slug, 'credentials/'), credentialsBody(kind, values)),
    clearCredentials: slug => send('DELETE', slugPath(slug, 'credentials/')),
    // The Import card's own fields: several files, or a choice beside the file.
    importUpload: (slug, files, values) => send('POST', slugPath(slug, 'file-import/'), {
      files: files.map(({ field, name, content, contentBase64 }) => ({ field, name, ...(contentBase64 ? { contentBase64 } : { content }) })), values,
    }),
    importFile: (slug, { name, content, contentBase64, mode, accountId, media_types }) => send('POST', slugPath(slug, 'file-import/'), {
      name, mode, ...(media_types ? { media_types } : {}), ...(accountId ? { accountId } : {}), ...(contentBase64 ? { contentBase64 } : { content }),
    }),
    saveForm: (slug, key, values, tab) => send('POST', slugPath(slug, `forms/${encodeURIComponent(key)}/`), { tab, values }),
    test: (slug, instanceId) => send('POST', slugPath(slug, 'test/'), instanceId ? { instance_id: instanceId } : {}),
    // Targets and status read; preview and send post their values.
    sendStep: (slug, step, values) => (values
      ? send('POST', slugPath(slug, `send/${step}/`), values)
      : request(slugPath(slug, `send/${step}/`))),
    // Read-only: targets reads; playlists and preview post their values.
    playlistTagsStep: (step, values) => (values
      ? send('POST', `/api/v1/providers/plex/playlist-tags/${step}/`, values)
      : request(`/api/v1/providers/plex/playlist-tags/${step}/`)),
    // The tracker view's request: values post, a query reads.
    trackerStep: (slug, step, { values, query } = {}) => (values
      ? send('POST', slugPath(slug, `send/${step}/`), values)
      : request(slugPath(slug, `send/${step}/`), { query })),
    // `preferences` is the schedule on screen; without it the server uses the saved one.
    sync: (slug, instanceId, { mode, frequency, time, media_types } = {}) => send('POST', slugPath(slug, 'sync/'),
      { ...(instanceId ? { instance_id: instanceId } : {}), ...(mode ? { mode } : {}),
        ...(frequency ? { frequency } : {}), ...(time ? { time } : {}), ...(media_types ? { media_types } : {}) }),
    importNow: (slug, form) => send('POST', slugPath(slug, 'import/'), importBody(form)),
    activity: (slug, page = 1) => request('/api/v1/imports/activity/', { query: { provider: slug, page } })
      .then(payload => payload.presentation),
    activityAction: (path, values) => send('POST', '/api/v1/imports/activity/', { path, values: values || {} }),
    loadGrants: () => request('/api/v1/user/catalog-grants/'),
    createGrant: ({ name, allowPlaybackStart }) => send('POST', '/api/v1/user/catalog-grants/', { name, allow_playback_start: Boolean(allowPlaybackStart) }),
    revokeGrant: ({ id }) => send('DELETE', `/api/v1/user/catalog-grants/${encodeURIComponent(id)}/`),
    catalogs: slug => request(slugPath(slug, 'catalogs/')).then(payload => array(payload.rows)),
  };
}

export function createLocalProvidersActions(reason) {
  const local = async () => ({ local: true, reason });
  return {
    mode: 'local',
    reason,
    directory: local,
    detail: local,
    pin: local,
    connect: local,
    disconnect: local,
    metadataAction: local,
    loadFieldPreferences: local,
    saveFieldPreferences: local,
    startLink: local,
    pollLink: local,
    cancelLink: local,
    sendStep: local,
    playlistTagsStep: local,
    trackerStep: local,
    saveCredentials: local,
    clearCredentials: local,
    saveForm: local,
    importFile: local,
    test: local,
    sync: local,
    importNow: local,
    importUpload: local,
    activity: local,
    activityAction: local,
    catalogs: local,
    loadGrants: local,
    createGrant: local,
    revokeGrant: local,
  };
}

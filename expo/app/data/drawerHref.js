import { pages } from '../../../frontend/pages/registry.js';
import { gameGroupFilterState } from '../../../frontend/ui/gameGroupFilters.js';

// Keep in sync with Django's media_type converter (app.models.MediaTypes).
const MEDIA_TYPES = new Set([
  'tv', 'season', 'episode', 'movie', 'anime', 'manga', 'game', 'book',
  'comic', 'comicissue', 'boardgame', 'music', 'podcast', 'video',
]);

// The public destinations use the registry's Django URLs. Users stays
// reachable only through the superuser-filtered Settings navigation.
const settingsPaths = {
  settingsAccount: pages.settingsAccount.webRoute,
  settingsAppearance: pages.settingsAppearance.webRoute,
  settingsPreferences: pages.settingsPreferences.webRoute,
  settingsNotifications: pages.settingsNotifications.webRoute,
  settingsCards: pages.settingsCards.webRoute,
  settingsHome: pages.settingsHome.webRoute,
  settingsSidebar: pages.settingsSidebar.webRoute,
  settingsData: pages.settingsData.webRoute,
  settingsAccess: pages.settingsAccess.webRoute,
  settingsAdvanced: pages.settingsAdvanced.webRoute,
  settingsAbout: pages.settingsAbout.webRoute,
  providerActivity: '/settings/activity',
  settingsRss: '/settings/rss',
  settingsApplications: '/settings/integrations/applications',
};

export function settingsHref(screen, params) {
  if (screen === 'Providers') return '/settings/providers';
  if (screen === 'ProviderDetail') return `/settings/providers/${params.slug}`;
  if (screen !== 'Settings') return '';
  if (params?.page === 'settingsUsers') return pages.settingsUsers.webRoute;
  return settingsPaths[params?.page] || settingsPaths.settingsAccount;
}

// The drawer speaks in web hrefs, the same values the server navigation
// model carries. Map them onto the native surfaces here, once. The server
// may sit behind a base path (FORCE_SCRIPT_NAME deployments, and local
// prefixed dev servers), so strip that prefix before matching routes.
export function openDrawerHref(href, item, { serverUrl, openTab, navigate }) {
  let path = String(href || '');
  let search = '';
  try {
    const parsed = new URL(path, 'http://floppy.local');
    path = parsed.pathname;
    search = parsed.search;
  } catch {
    // Keep the raw string when it is not a URL.
  }
  const base = deploymentPrefix(serverUrl);
  if (base && path === base) path = '/';
  else if (base && path.startsWith(`${base}/`)) path = path.slice(base.length);
  if (path === '/') { openTab('home'); return; }
  if (path === '/discover') { openTab('discover'); return; }
  if (path === '/discover/anime-seasons' || path === '/discover/anime-seasons/') { navigate('AnimeSeasons', { query: Object.fromEntries(new URLSearchParams(search)) }); return; }
  if (path === '/calendar') { openTab('calendar'); return; }
  if (/^\/(settings|appearance)(\/|$)/.test(path)) {
    const route = path.replace(/\/$/, '');
    if (route === '/settings' || route === settingsPaths.settingsAccount) openTab('settings');
    else if (route === '/settings/providers') navigate('Providers');
    else {
      const page = route === '/appearance' || route === '/settings/ui'
        ? 'settingsAppearance' : Object.keys(settingsPaths).find(key => settingsPaths[key] === route);
      if (page) navigate('Settings', { page });
    }
    return;
  }
  if (path === '/create') { navigate('Search', { createEntry: true }); return; }
  const media = path.match(/^\/medialist\/([^/]+)\/?$/);
  if (media) {
    openTab('library', media[1], search.replace(/^\?/, ''));
    return;
  }
  if (path === '/collection' || path.startsWith('/collection/')) {
    const query = new URLSearchParams(search);
    const personal = path.match(/^\/collection(?:\/([^/]+))?\/?$/);
    if (personal && (!personal[1] || MEDIA_TYPES.has(personal[1]))) {
      const type = personal[1] || query.get('type');
      const filters = {};
      if (MEDIA_TYPES.has(type)) filters.type = type;
      if (query.has('q')) filters.query = query.get('q').trim();
      if (search || personal[1]) navigate('Collection', { filters, query: search });
      else navigate('Collection');
      return;
    }
    // load_game_group accepts only numeric IGDB ids. Never dispatch the
    // adjacent copy/season actions or modal endpoints as destinations.
    const group = path.match(/^\/collection\/igdb\/(\d+)\/[\w-]+\/?$/);
    if (group) {
      navigate('People', {
        identity: { kind: 'collection', source: 'igdb', groupId: group[1] },
        ...(search ? {
          query: search,
          gameGroupFilters: gameGroupFilterState({
            sort: query.get('sort'),
            libraryOnly: ['1', 'true', 'yes'].includes(query.get('library_only')),
          }),
        } : {}),
      });
    }
    return;
  }
  if (path.startsWith('/import/netflix')) { navigate('NetflixReview'); return; }
  if (path.startsWith('/history')) { navigate('History', { savedQuery: search }); return; }
  if (/^\/list\/[^/]+\/?$/.test(path) && item?.id) { navigate('ListDetail', { list: { id: item.id } }); return; }
  if (path.startsWith('/lists')) { navigate('Lists'); return; }
  if (path === '/progress' || path === '/progress/') { navigate('Progress'); return; }
  if (path === '/ratings' || path === '/ratings/') { navigate('Ratings', { query: search }); return; }
  if (path.startsWith('/statistics')) { navigate('Statistics'); return; }
  if (path.startsWith('/tags')) { navigate('Tags'); return; }
  // Music artist/album detail pages map onto the Music screen; the album
  // segment preselects the release. Other detail hrefs stay on Detail.
  const musicArtist = path.match(/^\/details\/music\/artist\/(\d+)/);
  if (musicArtist) {
    const musicAlbum = path.match(/\/album\/(\d+)/);
    navigate('Music', {
      artistId: Number(musicArtist[1]),
      ...(musicAlbum ? { albumId: Number(musicAlbum[1]) } : {}),
    });
    return;
  }
  const person = path.match(/^\/person\/([^/]+)\/([^/?#]+)/);
  if (person) { navigate('People', { identity: { kind: 'person', source: person[1], personId: person[2] } }); return; }
  const studio = path.match(/^\/studio\/([^/]+)\/([^/?#]+)/);
  if (studio) { navigate('People', { identity: { kind: 'studio', source: studio[1], studioId: studio[2] } }); return; }
  const franchise = path.match(/^\/franchise\/([^/]+)\/([^/?#]+)/);
  if (franchise) { navigate('People', { identity: { kind: 'franchise', source: franchise[1], groupId: franchise[2] } }); return; }
  if (path.startsWith('/podcast/show/')) { navigate('Detail', { href: path }); return; }
  if (path.includes('/details/')) { navigate('Detail', { href: path }); }
}

function deploymentPrefix(serverUrl) {
  try { return new URL(serverUrl || '', 'http://floppy.local').pathname.replace(/\/+$/, ''); }
  catch { return ''; }
}

// The active route is app-relative. Compare against Django's published hrefs.
export function activeDrawerHref(activeHref, serverUrl) {
  return activeHref ? deploymentPrefix(serverUrl) + activeHref : '';
}

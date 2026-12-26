import NativeStatusBar from './app/components/NativeStatusBar';
import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Animated, BackHandler, Image, SafeAreaView, ScrollView, StyleSheet, View } from 'react-native';
import { getActiveAuthSession, subscribeAuthSession } from './app/data/authSession';
import { restoreAuthSession } from './app/data/authTransport';
import { useNowPlayingSurface } from './app/data/useNowPlayingSurface';
import { playbackDetailItem } from './app/data/playbackTransport';
import { useSafeAreaKeyboardOverlap } from './app/data/useKeyboardOverlap';
import { EXTRA_SCREENS } from './app/extraScreens';
import { installNativeIconRenderer } from './app/iconRenderer';
import { installNativeCardMenu } from './app/surfaces/cardMenuInstall';
import floppyLogo from './assets/floppy-logo.png';
import AnimeSeasonsScreen from './app/screens/AnimeSeasonsScreen';
import AuthScreen from './app/screens/AuthScreen';
import CalendarScreen from './app/screens/CalendarScreen';
import DetailScreen from './app/screens/DetailScreen';
import DiscoverScreen from './app/screens/DiscoverScreen';
import HistoryScreen from './app/screens/HistoryScreen';
import HomeScreen from './app/screens/HomeScreen';
import LibraryScreen from './app/screens/LibraryScreen';
import ListDetailScreen from './app/screens/ListDetailScreen';
import ListsScreen from './app/screens/ListsScreen';
import SearchScreen from './app/screens/SearchScreen';
import SettingsScreen from './app/screens/SettingsScreen';
import ProgressScreen from './app/screens/ProgressScreen';
import RatingsScreen from './app/screens/RatingsScreen';
import StatisticsScreen from './app/screens/StatisticsScreen';
import ShellSlot from './app/surfaces/ShellSlot';
import { runClaimedBack } from './app/surfaces/shellContext';
import NativeRoot from './app/surfaces/NativeRoot';
import SystemToolbarMenu from './app/surfaces/SystemToolbarMenu';
import { SystemMenuContext } from '../frontend/ui/FilterBar';
import { statusBarInset } from './app/status-bar-inset';
import { palette } from './app/theme';

installNativeIconRenderer();
installNativeCardMenu();

const TAB_SCREENS = {
  home: HomeScreen,
  discover: DiscoverScreen,
  library: LibraryScreen,
  calendar: CalendarScreen,
  settings: SettingsScreen,
};

const STACK_SCREENS = {
  Settings: SettingsScreen,
  Detail: DetailScreen,
  Library: LibraryScreen,
  ListDetail: ListDetailScreen,
  Lists: ListsScreen,
  History: HistoryScreen,
  Progress: ProgressScreen,
  AnimeSeasons: AnimeSeasonsScreen,
  Ratings: RatingsScreen,
  Statistics: StatisticsScreen,
  Search: SearchScreen,
  ...EXTRA_SCREENS,
};

function SignedOutEntrance() {
  const { keyboard, paddingBottom } = useSafeAreaKeyboardOverlap();
  const paddingVertical = keyboard.interpolate({
    inputRange: [0, 160], outputRange: [24, 8], extrapolate: 'clamp',
  });
  return <SafeAreaView style={[styles.root, { backgroundColor: palette.background, paddingTop: statusBarInset }]}>
    <NativeStatusBar backgroundColor={palette.background} />
    <Animated.View style={[styles.body, { paddingBottom }]}>
      <ScrollView contentContainerStyle={styles.entranceScroll} keyboardShouldPersistTaps="handled">
        <Animated.View style={[styles.entrance, { paddingVertical }]}>
          <Image source={floppyLogo} accessibilityLabel="Floppy"
            resizeMode="contain" style={styles.entranceLogo} />
          <AuthScreen entranceOnly />
        </Animated.View>
      </ScrollView>
    </Animated.View>
  </SafeAreaView>;
}

export default function App({ playbackSession }) {
  const [session, setSession] = useState(() => getActiveAuthSession());
  const [restoring, setRestoring] = useState(true);
  const [tab, setTab] = useState('home');
  const [libraryType, setLibraryType] = useState('movie');
  const [libraryQuery, setLibraryQuery] = useState('');
  const [libraryNonce, setLibraryNonce] = useState(0);
  const [stack, setStack] = useState([]);
  const [tabHistory, setTabHistory] = useState([]);
  const surface = useNowPlayingSurface(session, restoring);
  const openedSurface = useRef('');
  const navigate = (screen, params) => {
    // Music and podcast library rows are song and episode trackers whose
    // detail surfaces live on the Music screen, which reads the row payload
    // directly. Search results keep the generic detail page because they do
    // not carry the server row the music screen maps.
    const rowMediaType = params?.item?.media
      ? (params?.item?.identity?.mediaType || params?.item?.media?.item?.media_type || '')
      : '';
    if (screen === 'Detail' && (rowMediaType === 'music' || rowMediaType === 'podcast')) {
      setStack(current => [...current, { screen: 'Music', params }]);
      return;
    }
    // Library is a tab, so stack callers such as Tags open the tab instead. A caller that
    // brings filters (a Home row title, a tag) opens that filtered library on top, with a way back.
    if (screen === 'Library' && !params?.query && !params?.tag) { openTab('library', params?.mediaType); return; }
    setStack(current => [...current, { screen, params }]);
  };
  // Keeps a screen's own state (Search's filters) in its history entry, so Back returns to it.
  const replaceParams = changes => setStack(current => current.map((entry, index) => (
    index === current.length - 1 ? { ...entry, params: { ...entry.params, ...changes } } : entry)));
  const openTab = (next, mediaType = libraryType, query = '') => {
    // Every Library entry carries its query (the explicit unfiltered parent
    // query or a saved view's) and a fresh nonce, so re-tapping the current
    // media type remounts the library instead of keeping its filters (#2294).
    if (next === 'library') {
      setLibraryQuery(query);
      setLibraryNonce(current => current + 1);
    }
    if (next === 'home') setTabHistory([]);
    else if (next !== tab || mediaType !== libraryType) {
      setTabHistory(current => [...current, { tab, libraryType, libraryQuery, libraryNonce, stack }]);
    }
    setStack([]);
    setLibraryType(mediaType);
    setTab(next);
  };
  const back = () => {
    if (runClaimedBack()) return;
    if (stack.length) { setStack(current => current.slice(0, -1)); return; }
    const previous = tabHistory[tabHistory.length - 1];
    setTabHistory(current => current.slice(0, -1));
    setStack(previous?.stack || []);
    setTab(previous?.tab || 'home');
    if (previous) {
      setLibraryType(previous.libraryType);
      setLibraryQuery(previous.libraryQuery || '');
      setLibraryNonce(previous.libraryNonce || 0);
    }
  };
  const active = stack[stack.length - 1];
  const canGoBack = Boolean(active) || tab !== 'home' || tabHistory.length > 0;

  // Android's back button and back gesture walk the same in-app history as the
  // header's back arrow; only on Home with nothing behind it does the system
  // take over and leave the app. Open modals (drawer, pickers) close first
  // through their own onRequestClose.
  const backState = useRef({ canGoBack, back });
  backState.current = { canGoBack, back };
  useEffect(() => {
    const subscription = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!backState.current.canGoBack) return false;
      backState.current.back();
      return true;
    });
    return () => subscription.remove();
  }, []);

  useEffect(() => {
    if (playbackSession && surface?.sessionId === playbackSession && openedSurface.current !== playbackSession) {
      openedSurface.current = playbackSession;
      navigate('Detail', { item: playbackDetailItem(surface) });
    }
    if (!playbackSession) openedSurface.current = '';
    // Navigation uses the current stack through a functional update.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playbackSession, surface]);

  // Web requires a session before it renders any app page; native does the
  // same instead of showing a demo library that looks like real data.
  useEffect(() => {
    const unsubscribe = subscribeAuthSession(setSession);
    restoreAuthSession().catch(() => {}).finally(() => setRestoring(false));
    return unsubscribe;
  }, []);

  if (restoring) {
    return <SafeAreaView style={[styles.root, { backgroundColor: palette.background, paddingTop: statusBarInset, alignItems: 'center', justifyContent: 'center' }]}>
      <NativeStatusBar backgroundColor={palette.background} />
      <ActivityIndicator color={palette.accentStrong} />
    </SafeAreaView>;
  }
  if (!session) return <SignedOutEntrance />;

  // The drawer speaks in web hrefs, the same values the server navigation
  // model carries. Map them onto the native surfaces here, once. The server
  // may sit behind a base path (FORCE_SCRIPT_NAME deployments, and local
  // prefixed dev servers), so strip that prefix before matching routes.
  const openHref = (href, item) => {
    let path = String(href || '');
    let search = '';
    try {
      const parsed = new URL(path, 'http://floppy.local');
      path = parsed.pathname;
      search = parsed.search;
    } catch {
      // Keep the raw string when it is not a URL.
    }
    const base = (() => {
      try { return new URL(session.serverUrl || '', 'http://floppy.local').pathname.replace(/\/+$/, ''); }
      catch { return ''; }
    })();
    if (base && base !== '/' && path.startsWith(`${base}/`)) path = path.slice(base.length);
    if (path === '/') { openTab('home'); return; }
    if (path === '/discover') { openTab('discover'); return; }
    if (path === '/discover/anime-seasons' || path === '/discover/anime-seasons/') { navigate('AnimeSeasons', { query: Object.fromEntries(new URLSearchParams(search)) }); return; }
    if (path === '/calendar') { openTab('calendar'); return; }
    if (path.startsWith('/settings') || path === '/appearance') { openTab('settings'); return; }
    if (path === '/create') { navigate('Search', { createEntry: true }); return; }
    const media = path.match(/^\/medialist\/([^/?#]+)/);
    if (media) { openTab('library', media[1], search.replace(/^\?/, '')); return; }
    if (path.startsWith('/collection')) { navigate('Collection'); return; }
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
    const collection = path.match(/^\/collection\/([^/]+)\/([^/?#]+)/);
    if (collection) { navigate('People', { identity: { kind: 'collection', source: collection[1], groupId: collection[2] } }); return; }
    if (path.startsWith('/podcast/show/')) { navigate('Detail', { href: path }); return; }
    if (path.includes('/details/')) { navigate('Detail', { href: path }); }
  };

  const activeHref = active
    ? ''
    : tab === 'home' ? '/'
      : tab === 'discover' ? '/discover'
        : tab === 'calendar' ? '/calendar'
          : tab === 'settings' ? '/settings/account'
            : tab === 'library' ? `/medialist/${libraryType}${libraryQuery ? `?${libraryQuery}` : ''}` : '';
  const ActiveScreen = active ? STACK_SCREENS[active.screen] : TAB_SCREENS[tab];
  const tabParams = tab === 'library'
    ? { mediaType: libraryType, ...(libraryQuery ? { query: libraryQuery } : {}), nonce: libraryNonce }
    : undefined;

  return <AppFrame standalone={active?.screen === 'Onboarding'} overlaySearch={active?.screen === 'Detail'}
      softScrollEdge={active?.screen === 'Statistics'} active={tab} activeHref={activeHref} canGoBack={Boolean(active) || tab !== 'home'} onBack={back} onNavigate={openTab} onOpenHref={openHref}
      onOpenSearch={params => navigate('Search', params)}
      onOpenSuggestion={item => navigate('Detail', { item })}>
    {active
      ? <ActiveScreen params={active.params} navigate={navigate} replaceParams={replaceParams} onBack={back} />
      : <ActiveScreen navigate={navigate} params={tabParams} onOpenTab={openTab} />}
  </AppFrame>;
}

// Review routes use this same boundary so safe areas, search and modal hosts
// respond to the device pose exactly as they do on an authenticated page.
export function AppFrame({ children, ...shell }) {
  return <SystemMenuContext.Provider value={SystemToolbarMenu}>
    <NativeRoot style={[styles.root, { backgroundColor: palette.background, paddingTop: statusBarInset }]}>
      <NativeStatusBar backgroundColor={palette.background} />
      <ShellSlot {...shell}>
        <View style={styles.body}>{children}</View>
      </ShellSlot>
    </NativeRoot>
  </SystemMenuContext.Provider>;
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  body: { flex: 1, minHeight: 0 },
  entranceScroll: { flexGrow: 1 },
  entrance: { flexGrow: 1, justifyContent: 'center', paddingHorizontal: 16 },
  entranceLogo: { width: 211, height: 64, alignSelf: 'center' },
});

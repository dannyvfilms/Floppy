import NativeStatusBar from './app/components/NativeStatusBar';
import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Animated, BackHandler, Image, SafeAreaView, ScrollView, StyleSheet, View } from 'react-native';
import { getActiveAuthSession, subscribeAuthSession } from './app/data/authSession';
import { openDrawerHref, settingsHref } from './app/data/drawerHref';
import { restoreAuthSession } from './app/data/authTransport';
import { loadDatePreferences } from './app/data/userDate';
import { consumePlaybackLink } from './app/data/incomingLinks';
import { useNowPlayingSurface } from './app/data/useNowPlayingSurface';
import { playbackDetailItem } from './app/data/playbackTransport';
import { useSafeAreaKeyboardOverlap } from './app/data/useKeyboardOverlap';
import { EXTRA_SCREENS } from './app/extraScreens';
import { retainedLayers } from './app/navigation/retainedStack.mjs';
import ScreenLayer from './app/navigation/ScreenLayer';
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
  // Each history entry keeps one identity, so its screen stays mounted under the ones above it.
  const entryId = useRef(0);
  const entry = (screen, params) => { entryId.current += 1; return { id: entryId.current, screen, params }; };
  const [tabHistory, setTabHistory] = useState([]);
  const surface = useNowPlayingSurface(session, restoring);
  const playbackLink = useRef({});
  const navigate = (screen, params) => {
    // Music and podcast library rows are song and episode trackers whose
    // detail surfaces live on the Music screen, which reads the row payload
    // directly. Search results keep the generic detail page because they do
    // not carry the server row the music screen maps.
    const rowMediaType = params?.item?.media
      ? (params?.item?.identity?.mediaType || params?.item?.media?.item?.media_type || '')
      : '';
    if (screen === 'Detail' && (rowMediaType === 'music' || rowMediaType === 'podcast')) {
      const next = entry('Music', params);
      setStack(current => [...current, next]);
      return;
    }
    // Library is a tab, so stack callers such as Tags open the tab instead. A caller that
    // brings filters (a Home row title, a tag) opens that filtered library on top, with a way back.
    if (screen === 'Library' && !params?.query && !params?.tag) { openTab('library', params?.mediaType); return; }
    const next = entry(screen, params);
    setStack(current => {
      // Reopening the ordinary Collection entry keeps the current Collection state.
      const top = current[current.length - 1];
      const samePage = screen === 'Collection' && !params?.filters && top?.screen === screen && !top.params?.filters;
      return samePage ? [...current.slice(0, -1), { ...top, params }] : [...current, next];
    });
  };
  // Keeps a screen's own state (Search's filters) in its history entry, so Back returns to it.
  const replaceParams = id => changes => setStack(current => current.map(item => (
    item.id === id ? { ...item, params: { ...item.params, ...changes } } : item)));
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
  const active = stack[stack.length - 1];
  // A saved History view initializes its filters from the drawer query.
  const historyHref = active?.screen === 'History' ? `/history${active.params?.savedQuery || ''}` : '';
  const canGoBack = Boolean(active) || tab !== 'home' || tabHistory.length > 0;

  const back = () => {
    if (runClaimedBack()) return true;
    if (!canGoBack) return false;
    if (stack.length) { setStack(current => current.slice(0, -1)); return true; }
    const previous = tabHistory[tabHistory.length - 1];
    setTabHistory(current => current.slice(0, -1));
    setStack(previous?.stack || []);
    setTab(previous?.tab || 'home');
    if (previous) {
      setLibraryType(previous.libraryType);
      setLibraryQuery(previous.libraryQuery || '');
      setLibraryNonce(previous.libraryNonce || 0);
    }
    return true;
  };

  // Android's back button and back gesture walk the same in-app history as the
  // header's back arrow; only on Home with nothing behind it does the system
  // take over and leave the app. Open modals (drawer, pickers) close first
  // through their own onRequestClose.
  const latestBack = useRef(back);
  latestBack.current = back;
  useEffect(() => {
    const subscription = BackHandler.addEventListener('hardwareBackPress', () => latestBack.current());
    return () => subscription.remove();
  }, []);

  useEffect(() => {
    if (consumePlaybackLink(playbackLink.current, playbackSession, restoring, session, surface)) {
      navigate('Detail', { item: playbackDetailItem(surface) });
    }
    // Navigation uses the current stack through a functional update.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playbackSession, restoring, session, surface]);

  // Web requires a session before it renders any app page; native does the
  // same instead of showing a demo library that looks like real data.
  useEffect(() => {
    const unsubscribe = subscribeAuthSession(setSession);
    restoreAuthSession().catch(() => {}).finally(() => setRestoring(false));
    return unsubscribe;
  }, []);

  // Read once at sign-in, so the first title page does not wait for them.
  useEffect(() => { if (session?.request) loadDatePreferences(session.request); }, [session]);

  if (restoring) {
    return <SafeAreaView style={[styles.root, { backgroundColor: palette.background, paddingTop: statusBarInset, alignItems: 'center', justifyContent: 'center' }]}>
      <NativeStatusBar backgroundColor={palette.background} />
      <ActivityIndicator color={palette.accentStrong} />
    </SafeAreaView>;
  }
  if (!session) return <SignedOutEntrance />;

  const openHref = (href, item) => openDrawerHref(href, item, {
    serverUrl: session.serverUrl, openTab, navigate,
  });

  const tabParams = tab === 'library'
    ? { mediaType: libraryType, ...(libraryQuery ? { query: libraryQuery } : {}), nonce: libraryNonce }
    : tab === 'settings' ? { page: 'settingsAccount' } : undefined;
  const activeHref = active
    ? settingsHref(active.screen, active.params)
    : tab === 'home' ? '/'
      : tab === 'discover' ? '/discover'
        : tab === 'calendar' ? '/calendar'
          : tab === 'settings' ? settingsHref('Settings', tabParams)
            : tab === 'library' ? `/medialist/${libraryType}${libraryQuery ? `?${libraryQuery}` : ''}` : '';
  // The tab's page and the history above it. Screens underneath stay mounted, so Back is immediate.
  const layers = retainedLayers(`tab:${tab}`, stack);

  // The header search shows what the Search page is showing and is empty on every other page, as on web.
  const searchPage = { key: `${tab}:${stack.length}`, query: active?.screen === 'Search' ? active.params?.query || '' : '' };

  return <AppFrame searchPage={searchPage} standalone={active?.screen === 'Onboarding'} overlaySearch={active?.screen === 'Detail'}
      softScrollEdge={active?.screen === 'Statistics'} active={tab} activeHref={activeHref || historyHref} canGoBack={Boolean(active) || tab !== 'home'} onBack={back} onNavigate={openTab} onOpenHref={openHref}
      onOpenSearch={params => navigate('Search', params)}
      onOpenSuggestion={item => navigate('Detail', { item })}>
    {layers.map(({ key, entry: item, focused }) => {
      const Screen = item ? STACK_SCREENS[item.screen] : TAB_SCREENS[tab];
      return <ScreenLayer key={`${session.serverUrl}:${key}`} focused={focused}>
        {item
          ? <Screen params={item.params} navigate={navigate} replaceParams={replaceParams(item.id)} onBack={back} />
          : <Screen navigate={navigate} params={tabParams} onOpenTab={openTab} />}
      </ScreenLayer>;
    })}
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

import { useScreenRevalidate } from '../navigation/ScreenLayer';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { Button } from '../../../frontend/ui/Button';
import { HomeView } from '../../../frontend/pages/HomeView';
import { WatchInvitations } from '../../../frontend/ui/WatchTogether';
import { createWatchTogether } from '../../../frontend/ui/watchTogetherApi';
import { Icon } from '../../../frontend/ui/Icon';
import { MediaCard } from '../../../frontend/ui/MediaCard';
import { shelfCardWidth } from '../../../frontend/ui/HomeShelves';
import WindowedRail from '../surfaces/WindowedRail';
import MediaCardSlot from '../surfaces/MediaCardSlot';
import {
  createHomeTransport,
  homeScreenFromPayload,
  mergeHomeRowPage,
} from '../data/homeTransport';
import { createMeasuredRowWatcher, measureInWindow } from '../data/homeRowWatcherCore';
import { routeCardHref, withActionIdentity } from '../data/serverCardCore';
import { subscribeMediaCardChange } from '../surfaces/mediaCardEvents';
import { getActiveAuthSession, subscribeAuthSession } from '../data/authSession';
import { useMobileGridLayout } from '../data/useMobileGridLayout';
import { palette, radius, spacing } from '../theme';
import { Screen } from '../components/Screen';
import PlaybackSlot from '../surfaces/PlaybackSlot';
import { playbackDetailItem } from '../data/playbackTransport';
import { libraryParamsForRowUrl } from '../data/homeRowDestinationCore';

export const surface = {
  id: 'HOME',
  status: 'ported',
  title: 'Home shelves, deferred groups and cover refresh',
  where: 'Home screen shelves, media-type sections, deferred rows and coalesced artwork polling',
  note: 'The native Home screen composes the Now Playing card and the shared HomeShelves rails. Shelf cards use the shared MediaCard presentation and the reviewed detail navigation. The recovered presentation has no separate per-card host, progress row or floating settings control. Signed-out users never reach this screen (the app shows the sign-in screen), so it carries no sample content. Loading, empty, error with retry, deferred-skeleton, sort, load-more and cover refresh states come from homeTransport. Platform verification is recorded in the UI register.',
};

const PAGE_LIMIT = 14;
// Waiting Home rows take the height loaded rows had earlier in this app session.
const rememberedRowHeights = new Map();
const rowHeightMemory = {
  get: key => rememberedRowHeights.get(key),
  set: (key, height) => rememberedRowHeights.set(key, height),
};

const emptyModel = () => ({
  groups: [],
  deferredGroups: [],
  showMediaTypeHeaders: false,
  readOnly: true,
  labels: {},
});

export default function HomeScreen({ navigate }) {
  const { width, height } = useWindowDimensions();
  // Shelves below the screen load as scrolling brings them within reach.
  const [rowWatcher] = useState(() => createMeasuredRowWatcher({ measure: measureInWindow, viewportHeight: height }));
  useEffect(() => { rowWatcher.setViewportHeight(height); }, [height, rowWatcher]);
  // The same breakpoint helper the web mount uses, so a card is never a
  // different size on one surface.
  const mobileGridLayout = useMobileGridLayout();
  const itemWidth = shelfCardWidth(width, mobileGridLayout);
  const [session, setSession] = useState(() => getActiveAuthSession());
  useEffect(() => subscribeAuthSession(setSession), []);
  const transport = useMemo(
    () => createHomeTransport(session ? { auth: session } : {}),
    [session],
  );
  const serverMode = transport.mode === 'server';
  const together = useMemo(() => session?.request ? createWatchTogether(session.request) : null, [session]);
  const [model, setModel] = useState(emptyModel);
  const [loading, setLoading] = useState(serverMode);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  // A saved episode advances its Up Next card, so those rows are read again.
  // Changes replayed on subscribe happened before this screen and are skipped.
  const [refreshSignal, setRefreshSignal] = useState(0);
  const [revalidation, setRevalidation] = useState(0);
  useEffect(() => {
    let live = false;
    const stop = subscribeMediaCardChange(change => {
      if (live && change?.source === 'track' && change.identity?.mediaType === 'episode') {
        setRefreshSignal(n => n + 1);
      }
    });
    live = true;
    return stop;
  }, []);

  useEffect(() => {
    if (!serverMode) {
      setModel(emptyModel());
      setLoading(false);
      setError('');
      return undefined;
    }
    let cancelled = false;
    setLoading(true);
    setError('');
    transport.load({ limit: PAGE_LIMIT }).then(payload => {
      if (cancelled) return;
      setModel(homeScreenFromPayload(payload));
      setLoading(false);
    }).catch(cause => {
      if (cancelled) return;
      setError(cause?.message || 'Home could not be loaded from the server.');
      setModel(emptyModel());
      setLoading(false);
    });
    return () => { cancelled = true; };
  }, [attempt, serverMode, transport]);

  // Back on Home after a write (or a while away), or after a change made elsewhere:
  // read again in place, keeping what is on screen, its pages and its scroll position.
  const revalidate = useCallback(() => {
    if (!serverMode) return;
    transport.load({ limit: PAGE_LIMIT }).then(payload => {
      setModel(homeScreenFromPayload(payload));
      setError('');
      setRevalidation(n => n + 1);
    }).catch(() => {});
  }, [serverMode, transport]);
  useScreenRevalidate(() => { if (error) setAttempt(current => current + 1); else if (!loading) revalidate(); });

  const loadRow = useCallback((rowId, limit = PAGE_LIMIT) => transport.loadRow({ rowId, limit }), [transport]);

  const loadMore = useCallback(async currentRow => {
    try {
      const page = await transport.loadRow({
        rowId: currentRow.rowId,
        offset: currentRow.loadedCount || 0,
        seed: currentRow.seed,
        limit: PAGE_LIMIT,
      });
      return page ? mergeHomeRowPage(currentRow, page) : null;
    } catch {
      return null;
    }
  }, [transport]);

  const sortRow = useCallback(async currentRow => {
    try {
      return await transport.sortRow({ rowId: currentRow.rowId });
    } catch {
      return null;
    }
  }, [transport]);

  const refreshCovers = useCallback(
    (ids = [], pending = 0) => transport.refreshCovers({ ids, pending }),
    [transport],
  );

  const openCard = useCallback(card => {
    if (!routeCardHref(card?.href, navigate)) navigate?.('Detail', { item: card });
  }, [navigate]);

  const renderCard = useCallback((item, row, handlers) => {
    const card = item.card;
    const identity = card?.quickStatus?.identity;
    if (!identity || model.readOnly) return <MediaCard model={card} palette={palette} width={itemWidth}
      readOnly={model.readOnly} onOpen={() => openCard(card)} onOpenLink={() => openCard(card)}
      onAction={() => openCard(card)} />;
    const enriched = withActionIdentity(card, identity);
    return <MediaCardSlot items={[{ key: item.key || card.cardKey || card.href, model: enriched }]}
      cardWidth={itemWidth} gridGap={0} onOpenDetail={() => openCard(card)}
      onRate={handlers?.rate ? (slotItem, score) => handlers.rate(score) : undefined}
      onOpenLink={href => { if (!routeCardHref(href, navigate)) openCard(card); }} />;
  }, [itemWidth, model.readOnly, navigate, openCard]);

  // Restore the reviewed Expo composition: shared shelf cards own their sizing.
  // Web retains its existing in-place controls; the approved native shelf opens Detail.
  return <Screen chrome={false} onScroll={rowWatcher.check} onContentSizeChange={rowWatcher.check}>
    <HomeView
      notice={serverMode ? <WatchInvitations api={together} palette={palette} itemWidth={itemWidth} RailComponent={WindowedRail}
        renderCard={(card, onAction) => <MediaCard model={card} palette={palette} width={itemWidth} onAction={onAction}
          onOpen={() => openCard(card)} onOpenLink={() => openCard(card)} />}
        onAdded={() => setRefreshSignal(n => n + 1)} /> : <View style={[styles.signedOut, { borderColor: palette.border }]}>
        <Text style={[styles.signedOutText, { color: palette.textSecondary }]}>Sign in to your Floppy server to see Home.</Text>
        <Button label="Connect server" tone="surface"
          onPress={() => navigate?.('Auth')} />
      </View>}
      playback={serverMode ? <PlaybackSlot onOpenDetail={card => navigate?.('Detail', { item: playbackDetailItem(card) })} /> : null}
      groups={model.groups}
      deferredGroups={model.deferredGroups}
      showMediaTypeHeaders={model.showMediaTypeHeaders}
      labels={model.labels}
      palette={palette}
      readOnly={model.readOnly}
      itemWidth={itemWidth}
      renderCard={renderCard}
      railComponent={WindowedRail}
      renderActionIcon={action => action.icon ? <Icon spec={action.icon} color={palette.accentContrast} size={18} /> : null}
      loading={loading}
      error={error}
      onRetry={() => setAttempt(current => current + 1)}
      onOpenCard={item => openCard(item?.card)}
      onOpenLink={(_href, item) => openCard(item?.card)}
      onAction={(_action, item) => openCard(item?.card)}
      canOpenRowTitle={href => !!libraryParamsForRowUrl(href)}
      onOpenRowTitle={(href, _row) => {
        const target = libraryParamsForRowUrl(href);
        if (target) navigate?.('Library', target);
      }}
      onLoadRow={loadRow}
      refreshSignal={refreshSignal}
      revalidateSignal={revalidation}
      watchRow={rowWatcher.watchRow}
      rowHeights={rowHeightMemory}
      onLoadMore={loadMore}
      onSortRow={sortRow}
      onRefreshCovers={refreshCovers}
      onOpenSettings={serverMode ? () => navigate?.('Settings', { page: 'settingsHome' }) : undefined}
    />
  </Screen>;
}

const styles = StyleSheet.create({
  signedOut: {
    borderWidth: 1,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
    gap: spacing.sm,
    alignItems: 'flex-start',
  },
  signedOutText: { fontSize: 13, lineHeight: 18 },
});

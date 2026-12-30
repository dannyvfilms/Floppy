import React, { useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { PlaybackCard } from '../../../frontend/ui/PlaybackCard';
import { getActiveAuthSession, subscribeAuthSession } from '../data/authSession';
import { createPlaybackTransport, playbackFailureIsLasting, subscribePlaybackChanges } from '../data/playbackTransport';
import { palette, playbackPalette, spacing } from '../theme';
import { usePoller } from '../../../frontend/ui/usePoller';
import { playbackCardWidth } from '../../../frontend/ui/mediaCardSizing';
import { createSettingsTransport } from '../data/settingsTransport';

export const surface = {
  id: 'PLAYBACK',
  status: 'ported',
  title: 'Now Playing and check-in',
  where: 'Home playback card',
  note: 'The Home row loads every active card from the session-only /api/v1/playback/home-cards/ endpoint and falls back to the older read-only single-card route. It uses the shared Lists MediaCard at 16:9, spanning three regular cards in compact mobile layout, two in comfortable mobile layout, and two on desktop. Manual check-ins offer Pause/Stop; check-in sessions offer Stop/Cancel.',
};

const labels = {
  nowPlaying: 'Now Playing',
  playing: 'Playing',
  paused: 'Paused',
  saving: 'Saving to your library',
  stale: 'Last updated',
  pauseCheckIn: 'Pause check-in',
  stopCheckIn: 'Stop check-in',
  cancelCheckIn: 'Cancel check-in',
  openDetails: 'Open details',
  checkIn: 'Check-in',
  active: 'Check-in running',
  finishable: 'Ready to finish',
  session: 'Check-in running',
  pausedState: 'Check-in paused',
  elapsed: 'elapsed',
};

const POLL_MS = 30000;

export default function PlaybackSlot({ onOpenDetail }) {
  const { width: viewportWidth } = useWindowDimensions();
  const [session, setSession] = useState(() => getActiveAuthSession());
  const [cards, setCards] = useState([]);
  const [mobileGridLayout, setMobileGridLayout] = useState('compact');
  const [message, setMessage] = useState('');
  const [busyCard, setBusyCard] = useState(null);
  const mounted = useRef(true);
  const failures = useRef(0);
  // The span formula assumes 16 pt screen gutters; Home's gutters are wider, so the card is
  // clamped to the width the row really has (native only: web sizes the card in CSS).
  const [rowWidth, setRowWidth] = useState(0);
  const spanWidth = playbackCardWidth(viewportWidth, mobileGridLayout);
  const cardWidth = rowWidth > 0 ? Math.min(spanWidth, rowWidth) : spanWidth;

  useEffect(() => subscribeAuthSession(setSession), []);

  useEffect(() => {
    if (!session) {
      setMobileGridLayout('compact');
      return undefined;
    }
    let active = true;
    createSettingsTransport({ auth: session }).loadPreferences()
      .then(payload => {
        if (active) setMobileGridLayout(payload?.preferences?.mobile_grid_layout === 'comfortable'
          ? 'comfortable' : 'compact');
      })
      .catch(() => {});
    return () => { active = false; };
  }, [session]);

  useEffect(() => {
    mounted.current = true;
    // Another account's cards must not outlive the switch.
    failures.current = 0;
    setCards([]);
    const transport = createPlaybackTransport({ auth: session });
    if (!transport) {
      return () => { mounted.current = false; };
    }
    const unsubscribe = subscribePlaybackChanges(() => poller.current?.checkNow());
    return () => {
      mounted.current = false;
      unsubscribe();
    };
  }, [session]);

  const poller = usePoller(async ({ isCurrent }) => {
    const transport = createPlaybackTransport({ auth: session });
    if (!transport) return false;
    try {
      const next = await transport.load();
      if (!isCurrent()) return false;
      failures.current = 0;
      setCards(next);
      setMessage('');
    } catch (cause) {
      if (isCurrent()) {
        failures.current += 1;
        if (playbackFailureIsLasting(failures.current)) {
          setCards([]);
          setMessage(cause?.message || 'Now Playing could not be loaded from the server.');
        }
      }
      throw cause;
    }
    return true;
  }, { enabled: !!session, restartKey: session, intervalMs: POLL_MS, firstDelayMs: 0 });

  if (!cards.length) {
    return message ? <Text style={styles.copy}>{message}</Text> : null;
  }

  async function act(card, action) {
    const transport = createPlaybackTransport({ auth: session });
    if (!transport) return;
    setBusyCard(`${card.id}:${action}`);
    setMessage('');
    try {
      await transport.act(card, action);
      const next = await transport.load();
      if (mounted.current) setCards(next);
    } catch (cause) {
      if (mounted.current) setMessage(cause?.message || 'The check-in could not be updated.');
    } finally {
      if (mounted.current) setBusyCard(null);
    }
  }

  return <View style={styles.root} onLayout={event => setRowWidth(event.nativeEvent.layout.width)}>
    <ScrollView horizontal showsHorizontalScrollIndicator={false}
      contentContainerStyle={styles.row}>
      {cards.map(card => {
        const actions = Array.isArray(card.actions) ? card.actions : [];
        return <View key={card.id} style={[styles.card, { width: cardWidth }]}>
          <PlaybackCard model={card} labels={labels} palette={playbackPalette}
            width={cardWidth}
            onOpenDetails={() => onOpenDetail?.(card)}
            onPause={actions.includes('pause') ? () => act(card, 'pause') : undefined}
            onStop={actions.includes('finish') ? () => act(card, 'finish')
              : actions.includes('stop') ? () => act(card, 'stop') : undefined}
            onCancel={actions.includes('cancel') ? () => act(card, 'cancel') : undefined}
            busyAction={busyCard === `${card.id}:pause` ? 'pause'
              : busyCard === `${card.id}:finish` || busyCard === `${card.id}:stop` ? 'stop'
                : busyCard === `${card.id}:cancel` ? 'cancel' : null} />
        </View>;
      })}
    </ScrollView>
    {message ? <Text style={styles.copy}>{message}</Text> : null}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: spacing.sm },
  row: { gap: spacing.md, paddingRight: spacing.lg },
  card: { flexShrink: 0 },
  copy: { color: palette.textMuted, fontSize: 12, lineHeight: 17 },
});

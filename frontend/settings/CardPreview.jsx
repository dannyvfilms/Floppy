import React, { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { MediaCard } from '../ui/MediaCard';

/** The real card the server draws for a draft layout. `loadCard(type, profile, signal)` resolves to a card model. */
export function CardPreview({ type, saved, loadCard, cardProps, palette, labels }) {
  const [state, setState] = useState({ card: null, failed: false });
  const draft = JSON.stringify(saved?.[type] || {});
  useEffect(() => {
    const request = new AbortController();
    const show = next => { if (!request.signal.aborted) setState(next); };
    const timer = setTimeout(() => {
      loadCard(type, JSON.parse(draft), request.signal)
        .then(card => show({ card, failed: !card }))
        .catch(() => show({ card: null, failed: true }));
    }, 200);
    return () => { clearTimeout(timer); request.abort(); };
  }, [type, draft]);
  if (state.failed) return <Text accessibilityRole="alert" style={[styles.error, { color: palette.textMuted }]}>{labels.previewFailed}</Text>;
  // The empty box keeps the rows still while the first card loads.
  if (!state.card) return <View aria-busy style={styles.loading} />;
  return <MediaCard model={state.card} readOnly {...cardProps} />;
}

const styles = StyleSheet.create({
  error: { fontSize: 13, lineHeight: 18 },
  loading: { width: '100%', aspectRatio: 2 / 3 },
});

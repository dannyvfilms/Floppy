import { uiLabels } from './uiText';
import React, { useState } from 'react';
import { StyleSheet, View, useWindowDimensions } from 'react-native';
import { MediaCard } from './MediaCard';
import { musicRelationCardModel } from './cardModels';
import { themePalette } from './themePalette';

const PALETTE = themePalette(['card', 'text', 'textSecondary', 'textMuted', 'border', 'link', 'star', 'placeholder'], {
  chipBackground: 'rgba(24, 24, 27, 0.92)',
  chipText: '#ffffff',
  statusColors: {
    Completed: '#10b981',
    'In progress': '#6366f1',
    Paused: '#f59e0b',
    Planning: '#38bdf8',
    Dropped: '#ef4444',
  },
  rating: themePalette(['unlit', 'muted'], { lit: '#f59e0b', focusStyle: {} }),
});

const DEFAULT_LABELS = uiLabels({
  former: 'Former',
  rate: 'Rate',
  close: 'Close',
});

function mergePalette(palette) {
  return {
    ...PALETTE,
    ...(palette || {}),
    statusColors: { ...PALETTE.statusColors, ...(palette?.statusColors || {}) },
    rating: { ...PALETTE.rating, ...(palette?.rating || {}) },
  };
}

export function MusicRelationCard({ relation, width, labels, palette, onOpen }) {
  const copy = { ...DEFAULT_LABELS, ...(labels || {}) };
  // `variant` is the browser card's grid layout; the native card ignores it.
  return <MediaCard
    variant="grid"
    model={musicRelationCardModel(relation, copy)}
    labels={{ rate: copy.rate, close: copy.close }}
    palette={mergePalette(palette)}
    width={width}
    onOpen={onOpen ? () => onOpen(relation) : undefined} />;
}

export function MusicRelationGrid({ relations, labels, palette, onOpen, minWidth = 120, maxWidth = 190 }) {
  const { width } = useWindowDimensions();
  const [availableWidth, setAvailableWidth] = useState(0);
  const columns = width >= 1024 ? 6 : width >= 768 ? 4 : width >= 640 ? 3 : 2;
  const gridWidth = availableWidth || width - 32;
  const cardWidth = Math.floor(Math.min(maxWidth,
    Math.max(0, (gridWidth - (columns - 1) * 16) / columns)));
  return <View style={styles.grid} onLayout={event => setAvailableWidth(event.nativeEvent.layout.width)}>
    {relations.map(relation => <View key={relation.id} style={{ width: cardWidth }}>
      <MusicRelationCard relation={relation} width={cardWidth} labels={labels} palette={palette} onOpen={onOpen} />
    </View>)}
  </View>;
}

const styles = StyleSheet.create({
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 16 },
});

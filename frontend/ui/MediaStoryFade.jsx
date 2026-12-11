import React from 'react';
import { View } from 'react-native';

// Portable fallback: stacked translucent views (the Navigation EdgeFade
// pattern) where no CSS or SVG gradient renderer is available.
const STEPS = 48;

function opacityAt(t, direction) {
  if (direction === 'top') return 0.9 * Math.pow(1 - t, 1.5);
  const fromEdge = direction === 'right' ? 1 - t : t;
  return fromEdge < 0.62
    ? 0.97 - 0.19 * (fromEdge / 0.62)
    : 0.78 * Math.pow(1 - (fromEdge - 0.62) / 0.38, 1.4);
}

export function MediaStoryFade({ direction = 'left', color, style, strength = 1 }) {
  return <View pointerEvents="none" accessible={false}
    style={[style, { flexDirection: direction === 'top' ? 'column' : 'row' }]}>
    {Array.from({ length: STEPS }, (_, index) => (
      <View key={index} accessible={false}
        style={{ flex: 1, backgroundColor: color, opacity: opacityAt(index / (STEPS - 1), direction) * strength }} />
    ))}
  </View>;
}

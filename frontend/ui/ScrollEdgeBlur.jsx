import React from 'react';
import { View } from 'react-native';

const BAND_COUNT = 24;
// Tint opacity at 0, 25, 50, 75 and 100 percent of the height.
const STOPS = [0.68, 0.62, 0.5, 0.25, 0];

function opacityAt(position) {
  const scaled = position * (STOPS.length - 1);
  const index = Math.min(STOPS.length - 2, Math.floor(scaled));
  return STOPS[index] + (STOPS[index + 1] - STOPS[index]) * (scaled - index);
}

// The soft edge under a floating search bar, as plain tinted bands. Platforms
// replace it with a real gradient (and a blur where they can).
export function ScrollEdgeBlur({ style, color }) {
  return <View pointerEvents="none" style={style}>
    {Array.from({ length: BAND_COUNT }, (_, index) => <View key={index} style={{
      flex: 1,
      backgroundColor: color,
      opacity: opacityAt(index / (BAND_COUNT - 1)),
    }} />)}
  </View>;
}

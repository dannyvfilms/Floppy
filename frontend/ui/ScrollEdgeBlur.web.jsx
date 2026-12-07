import React from 'react';
import { StyleSheet, View } from 'react-native';

const MASK = 'linear-gradient(to bottom, black 55%, transparent)';
const OPACITY = [0.4, 0.28, 0.18, 0.08, 0];

// Browser form of the soft edge: a masked backdrop blur under a tint gradient.
// A browser without backdrop-filter keeps the tint.
export function ScrollEdgeBlur({ style, color }) {
  const stops = OPACITY.map((opacity, index) =>
    `color-mix(in srgb, ${color} ${Math.round(opacity * 100)}%, transparent) ${(index * 100) / (OPACITY.length - 1)}%`);
  return <View pointerEvents="none" aria-hidden style={style}>
    <View style={[StyleSheet.absoluteFill, {
      backdropFilter: 'blur(4px)', WebkitBackdropFilter: 'blur(4px)',
      maskImage: MASK, WebkitMaskImage: MASK,
    }]} />
    <View style={[StyleSheet.absoluteFill, { backgroundImage: `linear-gradient(to bottom, ${stops.join(', ')})` }]} />
  </View>;
}

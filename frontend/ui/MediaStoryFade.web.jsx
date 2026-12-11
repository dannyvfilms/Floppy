import React from 'react';
import { View } from 'react-native';

// True CSS gradient fade (the ScrollEdgeBlur.web pattern): page colour
// dissolving the story backdrop toward the headline / section top.
// color-mix accepts whatever form the theme token takes (hex, rgb, var());
// parsing it into rgba silently dropped the whole gradient on themes whose
// --color-page-bg uses space-separated rgb().
function rgba(color, alpha) {
  return `color-mix(in srgb, ${color} ${Math.round(alpha * 100)}%, transparent)`;
}

const LEFT_STOPS = [[0, 0.97], [0.5, 0.82], [0.68, 0.62], [0.85, 0.28], [1, 0]];
const TOP_STOPS = [[0, 0.9], [0.55, 0.45], [1, 0]];

export function MediaStoryFade({ direction = 'left', color, style, strength = 1 }) {
  const stops = direction === 'top' ? TOP_STOPS : LEFT_STOPS;
  const gradient = stops.map(([offset, alpha]) => `${rgba(color, alpha * strength)} ${offset * 100}%`).join(', ');
  const image = direction === 'top'
    ? `linear-gradient(to bottom, ${gradient})`
    : direction === 'right'
      ? `linear-gradient(to left, ${gradient})`
      : `linear-gradient(to right, ${gradient})`;
  return <View pointerEvents="none" accessible={false} style={[style, { backgroundImage: image }]} />;
}

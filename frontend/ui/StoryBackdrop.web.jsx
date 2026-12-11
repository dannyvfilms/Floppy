import React, { useState } from 'react';
import { Image, StyleSheet, View } from 'react-native';

// Media Story backdrop (web): one blurred full-bleed layer under a sharp
// layer, both dissolved by alpha masks — never page-colour overlays. The
// sharp layer fades left into its own blurred copy and downward into it,
// so no rectangular edge of the artwork survives at any side. The frame
// bleeds past the section on the top/sides; the container mask takes the
// artwork to fully transparent before those bleed edges.
const CONTAINER_V = [[0, 0], [0.09, 1], [0.64, 1], [0.97, 0]];
const CONTAINER_H = [[0, 0], [0.05, 1], [0.93, 1], [1, 0]];
const SHARP_V = [[0, 1], [0.42, 1], [0.97, 0]];
const SHARP_H_WIDE = [[0, 0], [0.26, 1], [1, 1]];
const SHARP_H_NARROW = [[0, 0.92], [0.1, 1], [1, 1]];

function maskOf(stopsV, stopsH) {
  const gradient = (direction, stops) => `linear-gradient(to ${direction}, ${
    stops.map(([offset, alpha]) => `rgba(0,0,0,${alpha}) ${offset * 100}%`).join(', ')
  })`;
  const image = `${gradient('bottom', stopsV)}, ${gradient('right', stopsH)}`;
  return {
    maskImage: image,
    WebkitMaskImage: image,
    maskComposite: 'intersect',
    WebkitMaskComposite: 'source-in',
  };
}

export function StoryBackdrop({ source, style, width, height, sharpHeight, sharpRight, sharpWidth }) {
  const [aspect, setAspect] = useState(16 / 9);
  const resolvedSharpWidth = sharpWidth
    ?? (sharpRight ? Math.min(width, Math.round(sharpHeight * aspect)) : width);
  const sharpBoxHeight = sharpRight
    ? sharpHeight
    : Math.min(sharpHeight, Math.round(width / aspect));
  return <View pointerEvents="none" accessible={false}
    style={[style, maskOf(CONTAINER_V, CONTAINER_H)]}>
    <Image source={{ uri: source }} blurRadius={56} resizeMode="cover" accessible={false}
      onLoad={event => {
        const size = event.nativeEvent?.source;
        if (size?.width && size?.height) setAspect(size.width / size.height);
      }}
      style={[StyleSheet.absoluteFill, { transform: [{ scale: 1.18 }] }]} />
    <View style={{
      position: 'absolute', top: 0,
      ...(sharpRight ? { right: 0 } : { left: 0 }),
      width: resolvedSharpWidth, height: sharpBoxHeight,
      backgroundImage: `url(${JSON.stringify(source)})`,
      backgroundSize: 'cover',
      backgroundPosition: sharpRight ? 'right top' : 'center top',
      backgroundRepeat: 'no-repeat',
      ...maskOf(SHARP_V, sharpRight ? SHARP_H_WIDE : SHARP_H_NARROW),
    }} />
  </View>;
}

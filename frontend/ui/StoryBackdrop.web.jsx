import React from 'react';
import { Image, StyleSheet, View } from 'react-native';
import { ART_FALL, ART_FEATHER, frameFall } from './storyBackdropStops';

// Media Story backdrop (web), layered like Media Details: a blurred copy fills
// the frame and the sharp artwork sits in its own box on top. Both dissolve by
// alpha masks, never page-colour overlays, so no edge of the artwork survives.
function gradient(direction, stops) {
  return `linear-gradient(to ${direction}, ${stops
    .map(([offset, alpha]) => `rgba(0,0,0,${alpha}) ${offset * 100}%`).join(', ')})`;
}

function mask(image) {
  return { maskImage: image, WebkitMaskImage: image };
}

export function StoryBackdrop({ source, style, height, art, feather, topFade }) {
  const sharp = [gradient('bottom', ART_FALL), ...(feather ? [gradient('right', ART_FEATHER)] : [])];
  return <View pointerEvents="none" accessible={false}
    style={[style, mask(gradient('bottom', frameFall(topFade / height)))]}>
    <Image source={{ uri: source }} blurRadius={56} resizeMode="cover" accessible={false}
      style={[StyleSheet.absoluteFill, { opacity: 0.6, transform: [{ scale: 1.15 }] }]} />
    <View style={{
      position: 'absolute', top: 0, right: 0, width: art.width, height: art.height,
      backgroundImage: `url(${JSON.stringify(source)})`,
      backgroundSize: 'cover',
      backgroundPosition: 'center 20%',
      backgroundRepeat: 'no-repeat',
      ...mask(sharp.join(', ')),
      maskComposite: 'intersect',
      WebkitMaskComposite: 'source-in',
    }} />
  </View>;
}

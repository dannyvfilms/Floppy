import React, { useEffect, useState } from 'react';
import { Image, StyleSheet, View } from 'react-native';
import { detailArtworkCrop } from './detailHeroLayout';
import { ART_FALL, ART_FEATHER, frameFall } from './storyBackdropStops';

export function DetailBackdrop({ source, layout, background, onSharpEnd, initialAspect }) {
  const [aspect, setAspect] = useState(initialAspect || 16 / 9);
  const crop = detailArtworkCrop(layout, aspect);
  const sharpEnd = Math.min(layout.sharpHeight, crop.height);
  useEffect(() => { onSharpEnd?.(sharpEnd); }, [onSharpEnd, sharpEnd]);
  return <View pointerEvents="none" style={{ position: 'absolute', top: -layout.topBleed,
    left: -layout.sideBleed, width: layout.width, height: layout.height }}>
    <Image source={{ uri: source }} blurRadius={56} resizeMode="cover" accessible={false}
      onLoad={event => { const size = event.nativeEvent?.source; if (size?.width && size?.height) setAspect(size.width / size.height); }}
      style={[StyleSheet.absoluteFill, { height: layout.blurHeight, transform: [{ scale: 1.15 }] }]} />
    <View style={{ position: 'absolute', left: 0, top: 0, width: layout.width, height: sharpEnd,
      backgroundImage: `url(${JSON.stringify(source)})`, backgroundSize: `${crop.width}px ${crop.height}px`, backgroundPosition: `${crop.x}px ${crop.y}px`, backgroundRepeat: 'no-repeat',
      maskImage: 'linear-gradient(to bottom, black 0%, black 38%, rgba(0,0,0,.85) 50%, rgba(0,0,0,.6) 62%, rgba(0,0,0,.35) 74%, rgba(0,0,0,.15) 87%, transparent)',
    }} />
    <View style={[StyleSheet.absoluteFill, { backgroundColor: 'rgba(0,0,0,.1)' }]} />
    <View style={[StyleSheet.absoluteFill, { backgroundImage:
      `linear-gradient(to bottom, transparent 45%, ${background})` }]} />
  </View>;
}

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

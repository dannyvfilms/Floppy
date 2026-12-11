import React from 'react';
import { Image, StyleSheet, View } from 'react-native';
import { MediaStoryFade } from './MediaStoryFade';

// Portable fallback used only where neither the CSS nor the masked-SVG
// renderer applies: a cover image dissolving at the bottom. The frame
// bleeds past the section so its edges land outside the content.
export function StoryBackdrop({ source, style, background, width }) {
  return <View pointerEvents="none" accessible={false} style={style}>
    <Image source={{ uri: source }} blurRadius={24} resizeMode="cover" accessible={false}
      style={[StyleSheet.absoluteFill, { transform: [{ scale: 1.15 }] }]} />
    <MediaStoryFade direction="top" color={background}
      style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: '45%' }} />
    <MediaStoryFade direction="left" color={background}
      style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: width ? '18%' : '30%' }} />
  </View>;
}

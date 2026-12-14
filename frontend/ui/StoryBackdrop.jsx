import React from 'react';
import { Image, StyleSheet, View } from 'react-native';

// Portable fallback where neither masked renderer applies: the artwork in its
// box, dimmed, with no page-colour overlays to leave hard edges behind.
export function StoryBackdrop({ source, style, art }) {
  return <View pointerEvents="none" accessible={false} style={style}>
    <Image source={{ uri: source }} resizeMode="cover" accessible={false}
      style={{ position: 'absolute', top: 0, right: 0, width: art.width, height: art.height, opacity: 0.45 }} />
  </View>;
}

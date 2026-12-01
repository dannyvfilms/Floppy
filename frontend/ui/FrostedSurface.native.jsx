import React from 'react';
import { Platform, View } from 'react-native';
import { BlurView } from 'expo-blur';

// iOS only: Android's blur must be told which view tree to sample.
export function FrostedSurface({ style }) {
  return <View pointerEvents="none" style={style}>
    {Platform.OS === 'ios' ? <BlurView intensity={35} tint="systemUltraThinMaterial" style={{ flex: 1 }} /> : null}
  </View>;
}

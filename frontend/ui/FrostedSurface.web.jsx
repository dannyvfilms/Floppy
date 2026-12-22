import React from 'react';
import { View } from 'react-native';

export function FrostedSurface({ style }) {
  return <View pointerEvents="none" style={[style, {
    backdropFilter: 'blur(14px) saturate(1.3)', WebkitBackdropFilter: 'blur(14px) saturate(1.3)',
  }]} />;
}

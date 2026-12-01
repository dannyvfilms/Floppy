import React from 'react';
import { View } from 'react-native';

// The frosted layer behind a floating control: what passes underneath is
// strongly blurred. Without a blur this draws nothing and the control's own
// translucent colour is all there is.
export function FrostedSurface({ style }) {
  return <View pointerEvents="none" style={style} />;
}

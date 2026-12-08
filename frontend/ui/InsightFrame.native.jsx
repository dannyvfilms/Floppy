import React from 'react';
import { View } from 'react-native';

// Native has no pointer hover, so there is no outline to draw here; the card's
// own arrow marks it as openable.
export function InsightFrame({ children }) {
  return <View style={{ flexGrow: 1 }}>{children}</View>;
}

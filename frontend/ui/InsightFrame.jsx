import React from 'react';
import { View } from 'react-native';

// Shared shape of the frame. Web swaps in InsightFrame.web.jsx for its hover
// outline; iOS and Android resolve InsightFrame.native.jsx.
export function InsightFrame({ children }) {
  return <View style={{ flexGrow: 1 }}>{children}</View>;
}

// Stand-in for react-native in the Modal.web test: a Modal appends to a shared
// log when it first renders, as react-native-web appends its body portal then.
import React from 'react';
export const portalLog = [];
export function Modal({ children, label }) {
  React.useState(() => { portalLog.push(label); });
  return React.createElement('div', null, children);
}
export const Pressable = 'button';
export const View = 'div';
export const StyleSheet = { create: styles => styles, absoluteFill: {} };

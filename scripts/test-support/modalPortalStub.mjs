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
// Modal.web now imports the read-only sheet card, which reads these. The test never renders it.
export const Text = 'span';
export const ScrollView = 'div';
export const useWindowDimensions = () => ({ width: 1024, height: 768, fontScale: 1 });
export const AccessibilityInfo = { isReduceMotionEnabled: () => Promise.resolve(false), addEventListener: () => ({ remove() {} }) };
export const Easing = { out: f => f, in: f => f, cubic: t => t, bezier: () => t => t, ease: t => t };
export const Animated = { Value: class { setValue() {} }, timing: () => ({ start() {} }), View: 'div' };

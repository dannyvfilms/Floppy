import React from 'react';
import { theme } from './theme';

// Web turns the ring with CSS: React Native Web runs a native-driver loop once and stops, and a CSS
// ring costs nothing while its host is hidden. Native keeps the Animated ring in Spinner.jsx, whose
// loop repeats. `.ui-spinner` (controls.css) is also the server fallback and slows for reduced motion.
// Decorative: the caller owns any status announcement and supplies a theme color.
export function Spinner({ size = 16, color = theme.accent }) {
  return <span aria-hidden="true" className={size <= 12 ? 'ui-spinner ui-spinner-thin' : 'ui-spinner'}
    style={{ width: size, height: size, borderBottomColor: color }} />;
}

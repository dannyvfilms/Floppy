import { uiText } from './uiText';
import React, { createContext, useContext, useEffect, useRef } from 'react';
import { View } from 'react-native';
import { Button } from './Button';
import { IconButton } from './IconButton';
import { actionIcons } from './actionIcons';

// What the surrounding app shell already does about Back. `shown` is true while its rail or bar draws
// a Back button; `claim(handler)` hands it the next Back and returns a release. Browsers have neither.
export const ShellBackContext = createContext(null);

/**
 * Back out of a step inside a page (L-NAV.2). It draws nothing where the shell already shows Back
 * (the iPhone Duo's rail), and every system Back, including Android's and the edge swipe, runs `onPress`.
 * `compact` is the chevron alone, to lead a row of tabs without taking a row of its own.
 */
export function PageBack({ label = uiText('Back'), onPress, palette, size = 'lg', compact = false, claimOnly = false }) {
  const shell = useContext(ShellBackContext);
  const latest = useRef(onPress);
  latest.current = onPress;
  const claim = shell?.claim;
  useEffect(() => claim?.(() => latest.current?.()), [claim]);
  // A page with an existing inline Back control can keep that control while claiming system Back.
  if (shell?.shown || claimOnly) return null;
  if (compact) {
    return <View style={{ paddingRight: 16 }}>
      <IconButton icon={actionIcons.chevronLeft} label={label} size={36} iconSize={18} palette={palette} onPress={onPress} />
    </View>;
  }
  return <View style={{ alignItems: 'flex-start' }}>
    <Button label={label} icon={actionIcons.chevronLeft} tone="surface" size={size} onPress={onPress} />
  </View>;
}

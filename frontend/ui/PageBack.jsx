import React, { createContext, useContext, useEffect, useRef } from 'react';
import { View } from 'react-native';
import { Button } from './Button';
import { actionIcons } from './actionIcons';

// What the surrounding app shell already does about Back. `shown` is true while its rail or bar draws
// a Back button; `claim(handler)` hands it the next Back and returns a release. Browsers have neither.
export const ShellBackContext = createContext(null);

/**
 * Back out of a step inside a page (L-NAV.2). It draws nothing where the shell already shows Back
 * (the iPhone Duo's rail), and every system Back, including Android's and the edge swipe, runs `onPress`.
 */
export function PageBack({ label = 'Back', onPress, palette, size = 'lg' }) {
  const shell = useContext(ShellBackContext);
  const latest = useRef(onPress);
  latest.current = onPress;
  const claim = shell?.claim;
  useEffect(() => claim?.(() => latest.current?.()), [claim]);
  if (shell?.shown) return null;
  return <View style={{ alignItems: 'flex-start' }}>
    <Button label={label} icon={actionIcons.chevronLeft} tone="surface" size={size} palette={palette} onPress={onPress} />
  </View>;
}

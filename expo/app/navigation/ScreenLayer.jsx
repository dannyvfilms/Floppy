import React, { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Keyboard, Platform, StyleSheet, View } from 'react-native';
import { ShellBackContext } from '../../../frontend/ui/PageBack';
import { ScreenFocusContext } from '../../../frontend/ui/screenFocus';
import { getWriteVersion } from '../data/writeVersion.mjs';
import { ShellLayoutContext } from '../surfaces/shellContext';
import { returnAction } from './retainedStack.mjs';

const RevalidateContext = createContext(null);
const noClaim = () => () => {};

/** Lets a retained screen refresh what it shows, in place, when it is back in view. */
export function useScreenRevalidate(revalidate) {
  const register = useContext(RevalidateContext);
  const latest = useRef(revalidate);
  latest.current = revalidate;
  useEffect(() => register?.(() => latest.current?.()), [register]);
}

/**
 * One screen of the retained history. A hidden one keeps its state and scroll
 * position but takes no touches, Back presses, accessibility focus or shell
 * chrome, and its pollers stop (ScreenFocusContext).
 */
export default function ScreenLayer({ focused, children }) {
  const [generation, setGeneration] = useState(0);
  const revalidators = useRef(new Set());
  const register = useCallback(revalidate => {
    revalidators.current.add(revalidate);
    return () => revalidators.current.delete(revalidate);
  }, []);

  const hidden = useRef(null);
  useLayoutEffect(() => {
    if (!focused) {
      if (!hidden.current) {
        hidden.current = { at: Date.now(), writes: getWriteVersion() };
        Keyboard.dismiss();
      }
      return;
    }
    if (!hidden.current) return;
    const action = returnAction({ hidden: hidden.current, now: Date.now(), writes: getWriteVersion(),
      canRevalidate: revalidators.current.size > 0 });
    hidden.current = null;
    if (action === 'revalidate') revalidators.current.forEach(revalidate => revalidate());
    if (action === 'rebuild') setGeneration(value => value + 1);
  }, [focused]);

  const shellBack = useContext(ShellBackContext);
  const claim = shellBack?.claim;
  const layerBack = useMemo(() => (shellBack
    ? { shown: shellBack.shown, claim: focused ? claim : noClaim } : shellBack),
  [shellBack, claim, focused]);

  // The shell's soft scroll edge follows the screen in view, at its own offset.
  const layout = useContext(ShellLayoutContext);
  const report = layout?.onScrollOffset;
  const offset = useRef(0);
  const focusedRef = useRef(focused);
  focusedRef.current = focused;
  const layerReport = useCallback(value => {
    offset.current = value;
    if (focusedRef.current) report?.(value);
  }, [report]);
  useEffect(() => { if (focused) report?.(offset.current); }, [focused, report]);
  const layerLayout = useMemo(() => (report ? { ...layout, onScrollOffset: layerReport } : layout),
    [layout, report, layerReport]);

  return <View style={[StyleSheet.absoluteFill, focused ? null : hiddenStyle]}
    pointerEvents={focused ? 'auto' : 'none'} accessibilityElementsHidden={!focused}
    importantForAccessibility={focused ? 'auto' : 'no-hide-descendants'} aria-hidden={!focused || undefined}>
    <ScreenFocusContext.Provider value={focused}>
      <RevalidateContext.Provider value={register}>
        <ShellBackContext.Provider value={layerBack}>
          <ShellLayoutContext.Provider value={layerLayout}>
            <React.Fragment key={generation}>{children}</React.Fragment>
          </ShellLayoutContext.Provider>
        </ShellBackContext.Provider>
      </RevalidateContext.Provider>
    </ScreenFocusContext.Provider>
  </View>;
}

// Carve-out: a browser keeps a hidden box's scroll position and drops it from
// focus and accessibility with `visibility`, which native views do not have.
const hiddenStyle = Platform.OS === 'web' ? { visibility: 'hidden' } : { opacity: 0 };

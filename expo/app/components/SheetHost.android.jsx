import React, { createContext, useContext, useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';
import { NavigableSheetScrollView } from '../../../frontend/ui/SheetCard';
import { Column, Host, ModalBottomSheet } from '@expo/ui/jetpack-compose';
import { RNHostView } from '@expo/ui';
import { fillMaxHeight, padding, testID as testIDModifier } from '@expo/ui/jetpack-compose/modifiers';

// Android sheet host. The universal @expo/ui BottomSheet does not forward
// sheetGesturesEnabled, so a guarded editor (dirty or pending) could still be
// swiped away silently. This container mirrors the universal Android
// behaviour (mount/hide lifecycle, partial/full states, content padding) and
// additionally gates swipe, Back and scrim dismissal while `dismissGuarded`
// is set, so every dismissal route goes through the editor's own guarded
// close request. `askOnBack` still lets Back through: Android closes the sheet
// before it reports Back, so the editor asks and the sheet comes back up with
// its draft. The context flag prevents nesting a second Host inside the
// sheet's own RNHostView, mirroring the universal host detection.
const InsideNativeTreeContext = createContext(false);

function shouldSkipPartiallyExpanded(snapPoints) {
  if (!snapPoints || snapPoints.length === 0) return false;
  return !snapPoints.some(sp => sp === 'half' || (typeof sp === 'object' && 'fraction' in sp && sp.fraction < 1) || (typeof sp === 'object' && 'height' in sp));
}

function shouldFillMaxHeight(snapPoints) {
  if (!snapPoints || snapPoints.length === 0) return false;
  return snapPoints.some(sp => sp === 'full' || (typeof sp === 'object' && 'fraction' in sp && sp.fraction >= 1));
}

function resolvePadding(contentPadding, showDragIndicator) {
  const fallback = { top: showDragIndicator ? 0 : 16, bottom: 0, left: 16, right: 16 };
  if (typeof contentPadding === 'number') return { top: contentPadding, bottom: contentPadding, left: contentPadding, right: contentPadding };
  if (contentPadding && typeof contentPadding === 'object') {
    return {
      top: contentPadding.top ?? fallback.top,
      bottom: contentPadding.bottom ?? fallback.bottom,
      left: contentPadding.left ?? fallback.left,
      right: contentPadding.right ?? fallback.right,
    };
  }
  return fallback;
}

export function SheetContainer({ children, isPresented, onDismiss, showDragIndicator = true, snapPoints, testID, modifiers, dismissGuarded = false, askOnBack = false, preventInteractiveDismiss = false, stableDismissGuard, shouldDismissOnBackPress, shouldDismissOnClickOutside, scrimColor, contentPadding, containerColor, contentColor, ...props }) {
  const insideNativeTree = useContext(InsideNativeTreeContext);
  const sheetRef = useRef(null);
  const [mount, setMount] = useState(isPresented);
  useEffect(() => {
    if (isPresented) {
      setMount(true);
      return;
    }
    let cancelled = false;
    sheetRef.current?.hide().then(() => {
      if (!cancelled) setMount(false);
    });
    return () => { cancelled = true; };
  }, [isPresented]);
  if (!mount) return null;
  const { top, bottom, left, right } = resolvePadding(contentPadding, showDragIndicator);
  const contentModifiers = [padding(left, top, right, bottom)];
  if (shouldFillMaxHeight(snapPoints)) contentModifiers.push(fillMaxHeight());
  if (testID) contentModifiers.push(testIDModifier(testID));
  const sheet = <ModalBottomSheet
    ref={sheetRef}
    onDismissRequest={askOnBack ? () => { onDismiss?.(); sheetRef.current?.expand(); } : onDismiss}
    showDragHandle={showDragIndicator}
    skipPartiallyExpanded={shouldSkipPartiallyExpanded(snapPoints)}
    sheetGesturesEnabled={!dismissGuarded}
    properties={{
      shouldDismissOnBackPress: shouldDismissOnBackPress ?? (askOnBack || !dismissGuarded),
      shouldDismissOnClickOutside: shouldDismissOnClickOutside ?? !dismissGuarded,
    }}
    scrimColor={scrimColor}
    containerColor={containerColor}
    contentColor={contentColor}
    modifiers={modifiers}
    {...props}>
    <Column modifiers={contentModifiers}>{children}</Column>
  </ModalBottomSheet>;
  if (insideNativeTree) return sheet;
  return <Host style={StyleSheet.absoluteFill} pointerEvents="none">{sheet}</Host>;
}

export function SheetBodyScrollView({ navigation, back, ...props }) {
  if (navigation) return <NavigableSheetScrollView back={back} style={{ flex: 1 }} nestedScrollEnabled {...props} />;
  return <ScrollView style={{ flex: 1 }} nestedScrollEnabled {...props} />;
}

export function useNativeSheetClose() { return false; }

// Only iOS has the system rail; its rail items have nowhere to go here.
export function SheetHost({ nativeClose, onClose, railItems, railValue, onRailChange, railButtons, children, ...props }) {
  return <InsideNativeTreeContext.Provider value={true}>
    <RNHostView {...props}>{children}</RNHostView>
  </InsideNativeTreeContext.Provider>;
}

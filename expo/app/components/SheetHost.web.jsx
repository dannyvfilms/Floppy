import React from 'react';
import { ScrollView } from 'react-native';
import { BottomSheet } from '@expo/ui/community/bottom-sheet';
import { RNHostView } from '@expo/ui';

// Web sheet host. The universal @expo/ui BottomSheet does not forward its
// dialog's `dismissible` flag, so a guarded editor (dirty or pending) could
// still be drag-, backdrop- or Escape-dismissed silently. The community web
// BottomSheet exposes the same flag as `enablePanDownToClose` and renders the
// same dialog, so this adapter translates the universal props Adaptive
// passes and gates every dismissal route while `dismissGuarded` is set.
// Escape then falls through to the editor's own guarded close request.
function snapPoint(point) {
  if (point === 'half') return '50%';
  if (point === 'full') return '100%';
  if (point && typeof point === 'object') {
    if ('fraction' in point) return `${Math.round(point.fraction * 100)}%`;
    if ('height' in point) return point.height;
  }
  return point;
}

export function SheetContainer({ children, isPresented, onDismiss, showDragIndicator = true, snapPoints, testID, dismissGuarded = false, preventInteractiveDismiss = false, stableDismissGuard, containerColor, contentPadding, ...props }) {
  const paddingValue = typeof contentPadding === 'number' ? contentPadding : 0;
  return <BottomSheet
    index={isPresented ? 0 : -1}
    snapPoints={snapPoints?.length ? snapPoints.map(snapPoint) : undefined}
    onDismiss={onDismiss}
    enablePanDownToClose={!dismissGuarded}
    handleComponent={showDragIndicator ? undefined : null}
    backgroundStyle={{
      ...(containerColor ? { backgroundColor: containerColor } : {}),
      paddingHorizontal: paddingValue,
      paddingTop: paddingValue,
      paddingBottom: paddingValue,
      borderTopLeftRadius: 16,
      borderTopRightRadius: 16,
    }}
    testID={testID}
    {...props}>
    {children}
  </BottomSheet>;
}

export function SheetBodyScrollView(props) {
  return <ScrollView style={{ flex: 1 }} nestedScrollEnabled {...props} />;
}

export function useNativeSheetClose() { return false; }

// Only iOS has the system rail; its rail items have nowhere to go here.
export function SheetHost({ nativeClose, onClose, railItems, railValue, onRailChange, railButtons, children, ...props }) {
  return <RNHostView {...props}>{children}</RNHostView>;
}

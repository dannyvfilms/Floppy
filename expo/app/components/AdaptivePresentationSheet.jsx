import React, { useEffect, useRef } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { SheetCloseButton } from './SheetCloseButton';
import { palette } from '../theme';
import { SheetBodyScrollView, SheetContainer, SheetHost, useNativeSheetClose } from './SheetHost';
import { useSheetInsets } from './useSheetInsets';
import { Title } from '../../../frontend/ui/Title';
import { Button } from '../../../frontend/ui/Button';
import { RailModalHost, RailModalProvider } from '../../../frontend/ui/Modal';

// The system places the rail's close button at the sheet's top inset, this far above the centre of the 80pt header row.
const NATIVE_CLOSE_LIFT = 16;

function SheetDismissal({ onDismissed }) {
  const callback = useRef(onDismissed);
  callback.current = onDismissed;
  // The native hosts remove their presented children after dismissal,
  // including when isPresented changes from true to false.
  useEffect(() => () => callback.current(), []);
  return null;
}

const ghostToolbarPalette = palette => ({ ...palette, ghost: {
  background: 'transparent', pressed: palette.surfaceStrong, hovered: palette.surfaceStrong,
  text: palette.textSecondary || palette.text, border: 'transparent',
} });

// Android's native sheet offers half and full states rather than arbitrary detents.
// children may be a function of { rail }: true when railItems sit in the system rail, so the
// body can drop its own control for them.
//
// Editor toolbar contract: with `cancelLabel` and/or `primaryAction`
// ({ label, pendingLabel, busy, disabled, onPress }) the header becomes the
// single-view editor toolbar — Cancel at the leading edge, the title in the
// middle, the one primary action at the trailing edge — always reachable
// above the scrolling body. On the Duo rail the system close (routed through
// `onRequestClose`, so an exposed rail close runs the same guarded path) and
// the primary action move into the rail, with no redundant header buttons.
// `dismissGuarded` disables native swipe/Back/backdrop dismissal while the
// editor is dirty or pending; every remaining dismissal route (Cancel, the
// rail/button close, Escape where the host routes it) calls `onRequestClose`.
// On iOS the editor toolbar instead disables interactive dismissal for the
// whole presentation (`preventInteractiveDismiss`): toggling SwiftUI sheet
// modifiers mid-presentation rebuilds the host view and kills touch
// handling in the body, which is worse than requiring the explicit Cancel.
export function AdaptivePresentationSheet({ children, title, subtitle, onClose, onRequestClose, titleColor = '#fff',
  subtitleColor = titleColor, snapPoints = ['half', 'full'],
  railItems, railValue, onRailChange, onDismissed, hostNestedOverlays = true,
  cancelLabel, primaryAction, dismissGuarded = false, onDismiss: navigationDismiss, ...props }) {
  const insets = useSheetInsets();
  const railEdge = useNativeSheetClose(insets);
  const nativeClose = Boolean(railEdge && title && onClose);
  const rail = nativeClose && Boolean(railItems?.length);
  const requestClose = onRequestClose || onClose;
  const toolbar = Boolean(cancelLabel || primaryAction);
  const railPrimary = toolbar && nativeClose && primaryAction ? [{
    key: 'primary', label: primaryAction.label, systemImage: 'checkmark',
    onPress: primaryAction.onPress, disabled: Boolean(primaryAction.disabled || primaryAction.busy),
  }] : [];
  const body = typeof children === 'function' ? children({ rail }) : children;
  const headerTitle = <View style={toolbar ? { flex: 1, alignItems: 'center', marginRight: nativeClose ? 52 : 0, transform: [{ translateY: nativeClose ? -NATIVE_CLOSE_LIFT : 0 }] } : { marginRight: 52, gap: 3, transform: [{ translateY: nativeClose ? -NATIVE_CLOSE_LIFT : 0 }] }}>
    <Title size="sheet" level={1} numberOfLines={1} color={titleColor} style={toolbar ? { textAlign: 'center' } : undefined}>{title}</Title>
    {subtitle ? <Text numberOfLines={2} style={{ color: subtitleColor, fontSize: 13, lineHeight: 18 }}>{subtitle}</Text> : null}
  </View>;
  return <SheetContainer snapPoints={snapPoints} showDragIndicator contentPadding={0} dismissGuarded={dismissGuarded} preventInteractiveDismiss={toolbar}
    onDismiss={dismissGuarded ? requestClose : (navigationDismiss || onClose)} {...props}>
    <SheetHost nativeClose={nativeClose} onClose={requestClose}
      railItems={rail ? railItems : null} railButtons={railPrimary} railValue={railValue} onRailChange={onRailChange}><RailModalProvider enabled={hostNestedOverlays}><View style={{ flex: 1 }}>
      {title ? toolbar ? <View style={{ height: 80, flexDirection: 'row', alignItems: 'center', gap: 8, paddingLeft: nativeClose ? 16 : 16 + insets.left, paddingRight: nativeClose ? 16 : 16 + insets.right }}>
        {!nativeClose && cancelLabel ? <Button label={cancelLabel} tone="ghost" size="sm"
          disabled={Boolean(primaryAction?.busy)} onPress={requestClose} palette={ghostToolbarPalette(palette)} /> : null}
        {headerTitle}
        {!nativeClose && primaryAction ? <Button label={primaryAction.label} pendingLabel={primaryAction.pendingLabel}
          size="sm" busy={primaryAction.busy} disabled={primaryAction.disabled} onPress={primaryAction.onPress} palette={palette} />
          : !nativeClose && !cancelLabel && onClose ? <SheetCloseButton onPress={requestClose} color={titleColor} /> : null}
      </View> : <View style={{ height: 80, paddingLeft: 16 + (nativeClose ? 0 : insets.left), paddingRight: 16, justifyContent: 'center', alignItems: 'flex-start' }}>
        <View style={{ marginRight: 52, gap: 3, transform: [{ translateY: nativeClose ? -NATIVE_CLOSE_LIFT : 0 }] }}>
          <Title size="sheet" level={1} numberOfLines={1} color={titleColor}>{title}</Title>
          {subtitle ? <Text numberOfLines={2} style={{ color: subtitleColor, fontSize: 13, lineHeight: 18 }}>{subtitle}</Text> : null}
        </View>
        {onClose && !nativeClose ? <View style={{ position: 'absolute', right: 16 }}><SheetCloseButton onPress={onClose} color={titleColor} /></View> : null}
      </View> : null}
      <View style={{ flex: 1, paddingLeft: nativeClose ? 0 : insets.left, paddingRight: nativeClose ? 0 : insets.right,
        // The native rail reserves its full width; the sheet body previously extended 16pt into it.
        marginLeft: nativeClose && railEdge === 'left' ? -16 : 0,
        marginRight: nativeClose && railEdge === 'right' ? -16 : 0 }}>{body}</View>
      {/* Nested selectors must appear above the sheet, not behind its native controller. */}
      <RailModalHost />
      {onDismissed ? <SheetDismissal onDismissed={onDismissed} /> : null}
    </View></RailModalProvider></SheetHost>
  </SheetContainer>;
}

// Read-only panels share system scrolling. Editors own the keyboard-aware
// scroll view and need the full detent when a field takes focus; they pass
// cancelLabel/primaryAction for the toolbar contract and dismissGuarded
// while a dirty or pending draft must not be lost to a gesture.
export function renderBrowseSheet({ open, title, onClose, onRequestClose, cancelLabel, primaryAction, dismissGuarded = false, children, editor = false }) {
  return <AdaptivePresentationSheet isPresented={open} title={title} titleColor={palette.text}
    containerColor={palette.sidebar} onClose={onClose} onRequestClose={onRequestClose}
    cancelLabel={cancelLabel} primaryAction={primaryAction} dismissGuarded={dismissGuarded}
    snapPoints={editor ? ['full'] : ['half', 'full']}>
    {editor ? children : <SheetBodyScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 16, gap: 12 }}>
      {children}
    </SheetBodyScrollView>}
  </AdaptivePresentationSheet>;
}

// Rating editors can also open from the Tracking sheet. Use a separate
// native presentation so the nested close action belongs to this editor.
function RatingPresentation({ open, title, subtitle, onClose, children, actions }) {
  const presented = useRef(open);
  useEffect(() => { presented.current = open; }, [open]);
  const cancel = () => {
    // A dismissal after Done must not restore the previous rating.
    if (!presented.current || !open) return;
    presented.current = false;
    onClose();
  };
  return <AdaptivePresentationSheet isPresented={open} title={title} subtitle={subtitle}
    titleColor={palette.text} subtitleColor={palette.textMuted} containerColor={palette.sidebar}
    onDismiss={cancel} onClose={cancel} snapPoints={['full']}>
    {/* Keep the editor bounded above its footer even with many weight tiers. */}
    <View style={StyleSheet.absoluteFill}>
      <ScrollView style={{ flex: 1 }} contentContainerStyle={{ padding: 16, gap: 16 }}
        automaticallyAdjustKeyboardInsets nestedScrollEnabled keyboardShouldPersistTaps="handled">
        {children}
      </ScrollView>
      {actions}
    </View>
  </AdaptivePresentationSheet>;
}

export function renderRatingSheet(props) {
  return <RatingPresentation {...props} />;
}

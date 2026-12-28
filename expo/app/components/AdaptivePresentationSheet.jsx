import React, { useEffect, useRef } from 'react';
import { Platform, StyleSheet, Text, View } from 'react-native';
import { SheetCloseButton } from './SheetCloseButton';
import { palette } from '../theme';
import { SheetBodyScrollView, SheetContainer, SheetHost, useNativeSheetClose } from './SheetHost';
import { useSheetInsets } from './useSheetInsets';
import { Title } from '../../../frontend/ui/Title';
import { Button } from '../../../frontend/ui/Button';
import { SheetBackButton } from '../../../frontend/ui/SheetBackButton';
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

const TOOLBAR_LINE = 44;
const toolbarSlot = { height: TOOLBAR_LINE, justifyContent: 'center' };

// Android's native sheet offers half and full states rather than arbitrary detents. A half-height
// Material sheet cut forms such as Tracking off mid-row, so Android opens expanded (below the
// status bar, rounded top corners, swipe down to close), as Material 3 does for task sheets.
const DEFAULT_SNAP_POINTS = Platform.OS === 'android' ? ['full'] : ['half', 'full'];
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
  subtitleColor = titleColor, snapPoints = DEFAULT_SNAP_POINTS,
  railItems, railValue, onRailChange, onDismissed, hostNestedOverlays = true,
  cancelLabel, primaryAction, actions, dismissGuarded = false, busy = false, back, onDismiss: navigationDismiss, ...props }) {
  const insets = useSheetInsets();
  const railEdge = useNativeSheetClose(insets);
  const nativeClose = Boolean(railEdge && title && onClose);
  const rail = nativeClose && Boolean(railItems?.length);
  const requestClose = onRequestClose || onClose;
  // Android only: iOS has no Back button. A save in progress ignores Back.
  const askOnBack = Platform.OS === 'android' && dismissGuarded && !busy && !primaryAction?.busy;
  // An editor toolbar (Cancel / primary) also holds the sheet open against swipes; `back` (C-SHEET-NAV)
  // uses the same three-slot header but is read-only, so interactive dismissal stays on.
  const editorToolbar = Boolean(cancelLabel || primaryAction);
  const toolbar = editorToolbar || Boolean(back);
  // Android (M3, C-ACTION.5 / A-EDITOR): the title sits left under the handle and Cancel / confirm are text buttons
  // in a footer, confirm rightmost. iOS keeps the top bar and the Duo rail; a read-only `back` header stays as is.
  const androidEditor = Platform.OS === 'android' && editorToolbar && !nativeClose;
  const railPrimary = toolbar && nativeClose && primaryAction ? [{
    key: 'primary', label: primaryAction.label, systemImage: 'checkmark',
    onPress: primaryAction.onPress, disabled: Boolean(primaryAction.disabled || primaryAction.busy),
  }] : [];
  // Read-only actions (`actions`: { key, label, systemImage, onPress, disabled }) sit in the Duo rail with the
  // close button, and in a bar at the bottom of the sheet everywhere else.
  const railActions = nativeClose ? [...(actions || [])].reverse().map(action => ({ ...action, placement: 'bottomBar' })) : [];
  const actionBar = !nativeClose && actions?.length ? <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 8,
    padding: 12, paddingLeft: 16 + insets.left, paddingRight: 16 + insets.right, borderTopWidth: 1, borderColor: palette.border }}>
    {actions.map(action => <Button key={action.key} label={action.label} disabled={action.disabled} onPress={action.onPress} />)}
  </View> : null;
  const body = typeof children === 'function' ? children({ rail }) : children;
  // Toolbar header (Apple HIG sheet toolbar): Cancel, title and the primary action share one 44pt line set
  // below the grabber, and a subtitle hangs under the title. Centring the row on a title-plus-subtitle block
  // pushed the buttons against the sheet's top edge.
  const headerTitle = toolbar ? <View style={{ flex: 1, alignItems: 'center', marginRight: nativeClose ? 52 : 0, transform: [{ translateY: nativeClose ? -NATIVE_CLOSE_LIFT : 0 }] }}>
    <View style={{ height: nativeClose ? undefined : TOOLBAR_LINE, justifyContent: 'center' }}>
      <Title size="sheet" level={1} numberOfLines={1} color={titleColor} style={{ textAlign: 'center' }}>{title}</Title>
    </View>
    {subtitle ? <Text numberOfLines={2} style={{ color: subtitleColor, fontSize: 13, lineHeight: 18, textAlign: 'center' }}>{subtitle}</Text> : null}
  </View> : <View style={{ marginRight: 52, gap: 3, transform: [{ translateY: nativeClose ? -NATIVE_CLOSE_LIFT : 0 }] }}>
    <Title size="sheet" level={1} numberOfLines={1} color={titleColor}>{title}</Title>
    {subtitle ? <Text numberOfLines={2} style={{ color: subtitleColor, fontSize: 13, lineHeight: 18 }}>{subtitle}</Text> : null}
  </View>;
  return <SheetContainer snapPoints={snapPoints} showDragIndicator contentPadding={0} dismissGuarded={dismissGuarded} preventInteractiveDismiss={editorToolbar}
    {...(askOnBack ? { askOnBack } : null)}
    onDismiss={dismissGuarded ? requestClose : (navigationDismiss || onClose)} {...props}>
    <SheetHost nativeClose={nativeClose} onClose={requestClose}
      railItems={rail ? railItems : null} railButtons={[...railPrimary, ...railActions]} railValue={railValue} onRailChange={onRailChange}><RailModalProvider enabled={hostNestedOverlays}><View style={{ flex: 1 }}>
      {title ? androidEditor ? <View style={{ paddingTop: 8, paddingBottom: 12, paddingHorizontal: 24 }}>
        <View style={{ height: TOOLBAR_LINE, justifyContent: 'center' }}>
          <Title size="sheet" level={1} numberOfLines={1} color={titleColor}>{title}</Title>
        </View>
        {subtitle ? <Text numberOfLines={2} style={{ color: subtitleColor, fontSize: 13, lineHeight: 18 }}>{subtitle}</Text> : null}
      </View> : toolbar ? <View style={{ minHeight: 80, paddingTop: nativeClose ? 0 : 20, paddingBottom: 8, flexDirection: 'row', alignItems: nativeClose ? 'center' : 'flex-start', gap: 8, paddingLeft: nativeClose ? 16 : 16 + insets.left, paddingRight: nativeClose ? 16 : 16 + insets.right }}>
        {back ? <View style={toolbarSlot}><SheetBackButton label={back.label} onPress={back.onPress} color={titleColor} Control={SheetCloseButton} /></View> : null}
        {!nativeClose && cancelLabel ? <View style={toolbarSlot}><Button label={cancelLabel} tone="text-quiet"
          disabled={Boolean(primaryAction?.busy)} onPress={requestClose} /></View> : null}
        {headerTitle}
        {!nativeClose && primaryAction ? <View style={toolbarSlot}><Button label={primaryAction.label} pendingLabel={primaryAction.pendingLabel}
          busy={primaryAction.busy} disabled={primaryAction.disabled} onPress={primaryAction.onPress} /></View>
          : !nativeClose && !cancelLabel && onClose ? <View style={toolbarSlot}><SheetCloseButton onPress={requestClose} color={titleColor} /></View> : null}
      </View> : <View style={{ minHeight: 80, paddingBottom: 8, paddingLeft: 16 + (nativeClose ? 0 : insets.left), paddingRight: 16, justifyContent: subtitle ? 'flex-start' : 'center', paddingTop: subtitle && !nativeClose ? 16 : 0, alignItems: 'flex-start' }}>
        {/* The title line sits on the close button's centre line whether or not a subtitle follows it;
            a subtitle hangs below instead of pushing the title up (a centred block put the title above the X). */}
        <View style={{ marginRight: 52, alignSelf: 'stretch', alignItems: 'flex-start', ...(subtitle ? null : { transform: [{ translateY: nativeClose ? -NATIVE_CLOSE_LIFT : 0 }] }) }}>
          <View style={{ height: 40, justifyContent: 'center' }}>
            <Title size="sheet" level={1} numberOfLines={1} color={titleColor}>{title}</Title>
          </View>
          {subtitle ? <Text numberOfLines={2} style={{ color: subtitleColor, fontSize: 13, lineHeight: 18 }}>{subtitle}</Text> : null}
        </View>
        {onClose && !nativeClose ? <View style={{ position: 'absolute', right: 16, ...(subtitle ? { top: 16, height: 40, justifyContent: 'center' } : null) }}><SheetCloseButton onPress={requestClose} color={titleColor} /></View> : null}
      </View> : null}
      <View style={{ flex: 1, paddingLeft: nativeClose ? 0 : insets.left, paddingRight: nativeClose ? 0 : insets.right,
        // The native rail reserves its full width; the sheet body previously extended 16pt into it.
        marginLeft: nativeClose && railEdge === 'left' ? -16 : 0,
        marginRight: nativeClose && railEdge === 'right' ? -16 : 0 }}>{Platform.OS === 'ios'
        // iOS only: in the SwiftUI host a tall body in flow is measured as the sheet's own height, so its
        // scroll view grows past the screen and nothing scrolls. Android's Compose host keeps the sheet's height.
        ? <View style={{ flex: 1 }}><View style={StyleSheet.absoluteFill}>{body}</View></View> : body}</View>
      {actionBar}
      {androidEditor ? <View style={{ flexDirection: 'row', justifyContent: 'flex-end', alignItems: 'center', gap: 8, paddingHorizontal: 16, paddingTop: 8, paddingBottom: 16 }}>
        {cancelLabel ? <Button label={cancelLabel} tone="text-quiet" disabled={Boolean(primaryAction?.busy)}
          onPress={requestClose} />
          : back ? <Button label={back.label} tone="text-quiet" disabled={Boolean(primaryAction?.busy)} onPress={back.onPress} /> : null}
        {primaryAction ? <Button label={primaryAction.label} pendingLabel={primaryAction.pendingLabel} tone="text"
          busy={primaryAction.busy} disabled={primaryAction.disabled} onPress={primaryAction.onPress} /> : null}
      </View> : null}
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
export function renderBrowseSheet({ open, title, subtitle, subtitleColor, onClose, onRequestClose, cancelLabel, primaryAction, dismissGuarded = false, back, children, editor = false, preventInteractiveDismiss }) {
  return <AdaptivePresentationSheet isPresented={open} title={title} subtitle={subtitle} subtitleColor={subtitleColor} titleColor={palette.text}
    containerColor={palette.sidebar} onClose={onClose} onRequestClose={onRequestClose}
    cancelLabel={cancelLabel} primaryAction={primaryAction} dismissGuarded={dismissGuarded} back={back}
    {...(preventInteractiveDismiss ? { preventInteractiveDismiss } : null)} snapPoints={editor ? ['full'] : ['half', 'full']}>
    {editor ? children : <SheetBodyScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 16, gap: 12 }}>
      {children}
    </SheetBodyScrollView>}
  </AdaptivePresentationSheet>;
}

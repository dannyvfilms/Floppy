import React, { useEffect, useRef } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { SheetCloseButton } from './SheetCloseButton';
import { palette } from '../theme';
import { SheetBodyScrollView, SheetContainer, SheetHost, useNativeSheetClose } from './SheetHost';
import { useSheetInsets } from './useSheetInsets';
import { Title } from '../../../frontend/ui/Title';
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

// Android's native sheet offers half and full states rather than arbitrary detents.
// children may be a function of { rail }: true when railItems sit in the system rail, so the
// body can drop its own control for them.
export function AdaptivePresentationSheet({ children, title, subtitle, onClose, titleColor = '#fff',
  subtitleColor = titleColor, snapPoints = ['half', 'full'],
  railItems, railValue, onRailChange, onDismissed, hostNestedOverlays = true, ...props }) {
  const insets = useSheetInsets();
  const railEdge = useNativeSheetClose(insets);
  const nativeClose = Boolean(railEdge && title && onClose);
  const rail = nativeClose && Boolean(railItems?.length);
  const body = typeof children === 'function' ? children({ rail }) : children;
  return <SheetContainer snapPoints={snapPoints} showDragIndicator contentPadding={0} {...props}>
    <SheetHost nativeClose={nativeClose} onClose={onClose}
      railItems={rail ? railItems : null} railValue={railValue} onRailChange={onRailChange}><RailModalProvider enabled={hostNestedOverlays}><View style={{ flex: 1 }}>
      {title ? <View style={{ height: 80, paddingLeft: 16 + (nativeClose ? 0 : insets.left), paddingRight: 16, justifyContent: 'center', alignItems: 'flex-start' }}>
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
// scroll view and footer and need the full detent when a field takes focus.
export function renderBrowseSheet({ open, title, onClose, children, editor = false }) {
  return <AdaptivePresentationSheet isPresented={open} title={title} titleColor={palette.text}
    containerColor={palette.sidebar} onDismiss={onClose} onClose={onClose}
    snapPoints={editor ? ['full'] : ['half', 'full']}>
    {editor ? children : <SheetBodyScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 16, gap: 12 }}>
      {children}
    </SheetBodyScrollView>}
  </AdaptivePresentationSheet>;
}

// Editors can also open from the Tracking sheet. Use a separate
// native presentation so the nested close action belongs to this editor.
export function AdaptiveEditorSheet({ open, title, subtitle, onClose, children, actions, scroll = true }) {
  const presented = useRef(open);
  useEffect(() => { presented.current = open; }, [open]);
  const cancel = () => {
    // A dismissal after a save must not restore the previous draft.
    if (!presented.current || !open) return;
    presented.current = false;
    onClose();
  };
  return <AdaptivePresentationSheet isPresented={open} title={title} subtitle={subtitle}
    titleColor={palette.text} subtitleColor={palette.textMuted} containerColor={palette.sidebar}
    onDismiss={cancel} onClose={cancel} snapPoints={['full']}>
    {/* Keep the editor bounded above its footer even for a long form. */}
    <View style={StyleSheet.absoluteFill}>
      {scroll ? <ScrollView style={{ flex: 1 }} contentContainerStyle={{ padding: 16, gap: 16 }}
        automaticallyAdjustKeyboardInsets nestedScrollEnabled keyboardShouldPersistTaps="handled">
        {children}
      </ScrollView> : <View style={{ flex: 1, paddingHorizontal: 16, paddingTop: 16 }}>{children}</View>}
      {actions}
    </View>
  </AdaptivePresentationSheet>;
}

export function renderRatingSheet(props) {
  return <AdaptiveEditorSheet {...props} />;
}

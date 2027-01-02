import { useScreenFocused } from './screenFocus';
import React, { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { SheetCard } from './SheetCard';
import { Modal as NativeModal, Pressable, StyleSheet, View, useWindowDimensions } from 'react-native';

const RailModalContext = createContext(null);
const RailModalActiveContext = createContext(null);
const RailModalMetaContext = createContext(null);

// The Duo rail belongs to the screen controller. Keep dialogs in its canvas
// rather than presenting a second controller that takes ownership of the rail.
export function RailModalProvider({ enabled, children }) {
  const [entries, setEntries] = useState([]);
  const register = useCallback((id, entry) => setEntries(current => {
    const index = current.findIndex(item => item.id === id);
    if (index < 0) return [...current, { id, ...entry }];
    return current.map((item, position) => position === index ? { id, ...entry } : item);
  }), []);
  const unregister = useCallback(id => setEntries(current => current.filter(item => item.id !== id)), []);
  const active = enabled ? entries[entries.length - 1] : null;
  const value = useMemo(() => ({ enabled, register, unregister }), [enabled, register, unregister]);
  // The shell toolbar needs only who is open and how to close it. Keeping that apart from the
  // dialog's content stops every content render from re-rendering the shell, which re-registers
  // the toolbar and re-renders the page again (a "Maximum update depth" loop).
  const meta = useMemo(() => active ? { id: active.id, onRequestClose: active.onRequestClose } : null,
    [active?.id, active?.onRequestClose]);
  return <RailModalContext.Provider value={value}>
    <RailModalMetaContext.Provider value={meta}>
      <RailModalActiveContext.Provider value={active}>{children}</RailModalActiveContext.Provider>
    </RailModalMetaContext.Provider>
  </RailModalContext.Provider>;
}

export function useRailModal() {
  const rail = useContext(RailModalContext);
  const active = useContext(RailModalMetaContext);
  return rail ? { ...rail, active } : null;
}

export function Modal({ visible: wanted = true, children, onRequestClose, onShow, ...props }) {
  // A modal draws outside its screen, so a screen kept under another one hides it.
  const visible = useScreenFocused() && wanted;
  const rail = useContext(RailModalContext);
  const id = useId();
  const enabled = rail?.enabled;
  const register = rail?.register;
  const unregister = rail?.unregister;
  // A stable close, so a new inline callback on every render does not look like a change.
  const closeRef = useRef(onRequestClose);
  closeRef.current = onRequestClose;
  const stableClose = useCallback(() => closeRef.current?.(), []);
  useLayoutEffect(() => {
    if (!enabled || !visible) return undefined;
    register(id, { children, onRequestClose: stableClose });
  }, [enabled, visible, children, stableClose, id, register]);
  useLayoutEffect(() => () => { if (enabled && visible) unregister(id); }, [enabled, visible, id, unregister]);
  useEffect(() => { if (enabled && visible) onShow?.(); }, [enabled, visible, onShow]);
  return enabled ? null : <NativeModal {...props} visible={visible} onRequestClose={onRequestClose} onShow={onShow}>{children}</NativeModal>;
}

// Navigation must start below Android's status bar.
export function NavigationModal(props) { return <Modal {...props} statusBarTranslucent={false} />; }

export function ModalCloseButton(props) {
  const rail = useContext(RailModalContext);
  return rail?.enabled ? null : <Pressable {...props} />;
}

// The anchored bubble presentation: the caller places the children; an outside press or Escape closes.
export function ModalPopover({ open, onClose, overlayColor = 'transparent', children }) {
  return <Modal visible={Boolean(open)} transparent animationType="fade" onRequestClose={onClose}>
    <View style={{ flex: 1 }} pointerEvents="box-none" accessibilityViewIsModal>
      <Pressable accessible={false} style={[StyleSheet.absoluteFill, { backgroundColor: overlayColor }]} onPress={onClose} />
      {children}
    </View>
  </Modal>;
}
// The read-only sheet presentation (A-EDITOR, C-SHEET-NAV): the shared card, hosted in this platform's Modal.
export function ModalSheet({ open, onClose, ...card }) {
  return <Modal visible={Boolean(open)} transparent animationType="fade" onRequestClose={onClose}>
    <SheetCard open={open} onClose={onClose} CloseButton={ModalCloseButton} {...card} />
  </Modal>;
}

// `fill` is for a host that covers a whole page rather than a sheet: it takes the full window height, so a
// menu opened there sees the room below its trigger.
export function RailModalHost({ fill = false }) {
  const active = useContext(RailModalActiveContext);
  const { height } = useWindowDimensions();
  // In a sheet, the host overlay is sized from the sheet's top edge. On iOS the sheet
  // measures its content, so an absolute-fill overlay would centre dialogs in
  // the full content height (below the fold), and a whole window height is
  // still too tall for a half-height sheet: the dialog and its buttons land
  // off screen. The sheet reports no offset of its own, so the overlay covers
  // the space its smallest detent always shows (just over half the window) and
  // the dialog centres there at any detent. Anchored menus measure this host
  // themselves, so their window-coordinate placement is unaffected.
  return active ? <View key={active.id} accessibilityViewIsModal role="dialog"
    style={[styles.overlay, { height: fill ? height : Math.round(height * 0.55) }]}>
    {active.children}
  </View> : null;
}

const styles = StyleSheet.create({ overlay: { position: 'absolute', top: 0, left: 0, right: 0, zIndex: 100, elevation: 100 } });

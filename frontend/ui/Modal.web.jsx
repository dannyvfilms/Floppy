// Web keyboard adapter; native platforms retain the platform Modal.
//
// Inside a rail/sheet host (AdaptivePresentationSheet), a nested Modal
// registers with the host instead of portal-ing to the document root: the
// sheet's own portal paints over a root-level React Native Web Modal, while
// the host overlay renders inside the sheet canvas — the same contract
// Modal.native.jsx implements for iOS and Android. Outside a host the
// behaviour is the plain React Native Web Modal, as before.
import React, { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { SheetCard } from './SheetCard';
import { Modal as NativeModal, Pressable, StyleSheet, View } from 'react-native';
import { DialogHost as SharedDialogHost } from './Modal.jsx';

const RailModalContext = createContext(null);
const RailModalActiveContext = createContext(null);

export function RailModalProvider({ enabled = true, children }) {
  const [entries, setEntries] = useState([]);
  const register = useCallback((id, entry) => setEntries(current => {
    const index = current.findIndex(item => item.id === id);
    if (index < 0) return [...current, { id, ...entry }];
    return current.map((item, position) => position === index ? { id, ...entry } : item);
  }), []);
  const unregister = useCallback(id => setEntries(current => current.filter(item => item.id !== id)), []);
  const active = enabled ? entries[entries.length - 1] : null;
  const value = useMemo(() => ({ enabled, register, unregister }), [enabled, register, unregister]);
  return <RailModalContext.Provider value={value}>
    <RailModalActiveContext.Provider value={active}>{children}</RailModalActiveContext.Provider>
  </RailModalContext.Provider>;
}

export function useRailModal() {
  const rail = useContext(RailModalContext);
  const active = useContext(RailModalActiveContext);
  return rail ? { ...rail, active } : null;
}

export function Modal({ visible, onRequestClose, singleEscape = false, children, onShow, ...props }) {
  const rail = useContext(RailModalContext);
  const id = useId();
  const enabled = rail?.enabled;
  const register = rail?.register;
  const unregister = rail?.unregister;
  const closeRef = useRef(onRequestClose);
  closeRef.current = onRequestClose;
  const everVisible = useRef(false);
  if (visible) everVisible.current = true;
  const stableClose = useCallback(() => closeRef.current?.(), []);
  useEffect(() => {
    if (!visible || typeof onRequestClose !== 'function') return undefined;
    const handler = event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      onRequestClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [visible, onRequestClose]);
  useLayoutEffect(() => {
    if (!enabled || !visible) return undefined;
    register(id, { children, onRequestClose: stableClose });
  }, [enabled, visible, children, stableClose, id, register]);
  useLayoutEffect(() => () => { if (enabled && visible) unregister(id); }, [enabled, visible, id, unregister]);
  useEffect(() => { if (enabled && visible) onShow?.(); }, [enabled, visible, onShow]);
  // React Native Web also closes on Escape's keyup. A caller that steps back one
  // level per press asks for the keydown handler above to be the only one.
  if (enabled) return null;
  // React Native Web appends a fixed, z-index 9999 portal to document.body when a Modal first renders, even
  // hidden, so sibling modals stack by mount order. Create the portal on first open so a modal opened from
  // inside another (a select in the Track dialog) is always appended after, and paints over, its opener.
  if (!visible && !everVisible.current) return null;
  return <NativeModal visible={visible} onRequestClose={singleEscape ? undefined : onRequestClose} onShow={onShow} {...props}>{children}</NativeModal>;
}
export function DialogHost(props) {
  return <SharedDialogHost {...props} presentation={Modal} singleEscape />;
}

export function ModalCloseButton(props) {
  const rail = useContext(RailModalContext);
  return rail?.enabled ? null : <Pressable {...props} />;
}

// The read-only sheet presentation (A-EDITOR, C-SHEET-NAV): the shared card, hosted in this platform's Modal.
export function ModalSheet({ open, onClose, ...card }) {
  return <Modal visible={Boolean(open)} transparent animationType="fade" onRequestClose={onClose}>
    <SheetCard open={open} onClose={onClose} CloseButton={ModalCloseButton} {...card} />
  </Modal>;
}
export function RailModalHost() {
  const active = useContext(RailModalActiveContext);
  return active ? <View key={active.id} accessibilityViewIsModal role="dialog" style={styles.overlay}>
    {active.children}
  </View> : null;
}

const styles = StyleSheet.create({ overlay: { ...StyleSheet.absoluteFill, zIndex: 100 } });

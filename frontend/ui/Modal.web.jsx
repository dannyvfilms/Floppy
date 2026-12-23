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

// Open modals, last on top. Only the top one answers Escape, so closing a menu never closes the form behind it.
const openModals = [];
// The Escape press in progress: the modal that was on top when it began, and whether it was used.
let press = null;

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
  const closable = typeof onRequestClose === 'function';
  useEffect(() => {
    if (!visible) return undefined;
    openModals.push(id);
    const onTop = event => event.key === 'Escape' && closable && openModals[openModals.length - 1] === id;
    const begin = event => { if (onTop(event)) press = { id, event, used: false }; };
    const handler = event => {
      if (!onTop(event) || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      if (press) press.used = true;
      stableClose();
    };
    // React Native Web text fields keep Escape's keydown to themselves, so its release closes the modal they
    // are in. A caller whose field uses Escape itself (a submenu's search) asks for keydown only.
    const release = event => {
      if (!onTop(event) || singleEscape || press?.id !== id || press.used || press.event.defaultPrevented) return;
      press = null;
      stableClose();
    };
    document.addEventListener('keydown', begin, true);
    document.addEventListener('keydown', handler);
    document.addEventListener('keyup', release);
    return () => {
      document.removeEventListener('keydown', begin, true);
      document.removeEventListener('keydown', handler);
      document.removeEventListener('keyup', release);
      openModals.splice(openModals.indexOf(id), 1);
    };
  }, [visible, closable, singleEscape, id, stableClose]);
  useLayoutEffect(() => {
    if (!enabled || !visible) return undefined;
    register(id, { children, onRequestClose: stableClose });
  }, [enabled, visible, children, stableClose, id, register]);
  useLayoutEffect(() => () => { if (enabled && visible) unregister(id); }, [enabled, visible, id, unregister]);
  useEffect(() => { if (enabled && visible) onShow?.(); }, [enabled, visible, onShow]);
  // React Native Web closes every modal on Escape's keyup, the one below included. The handlers above decide
  // instead, so onRequestClose is not passed on.
  if (enabled) return null;
  // React Native Web appends a fixed, z-index 9999 portal to document.body when a Modal first renders, even
  // hidden, so sibling modals stack by mount order. Create the portal on first open so a modal opened from
  // inside another (a select in the Track dialog) is always appended after, and paints over, its opener.
  if (!visible && !everVisible.current) return null;
  return <NativeModal visible={visible} onShow={onShow} {...props}>{children}</NativeModal>;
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

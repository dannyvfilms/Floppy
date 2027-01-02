import { useScreenFocused } from './screenFocus';
import React from 'react';
import { Modal as NativeModal, Pressable, StyleSheet, View } from 'react-native';
import { SheetCard } from './SheetCard';

// A modal draws outside its screen, so a screen kept under another one hides it.
export function Modal({ visible = true, ...props }) {
  return <NativeModal {...props} visible={useScreenFocused() && visible} />;
}
// Navigation must start below Android's status bar.
export function NavigationModal(props) { return <Modal {...props} statusBarTranslucent={false} />; }
export function ModalCloseButton(props) { return <Pressable {...props} />; }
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
export function RailModalProvider({ children }) { return <React.Fragment>{children}</React.Fragment>; }
export function RailModalHost() { return <React.Fragment />; }
export function useRailModal() { return null; }

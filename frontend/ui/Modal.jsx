import React from 'react';
import { Modal as NativeModal, Pressable } from 'react-native';
import { SheetCard } from './SheetCard';

export function Modal(props) { return <NativeModal {...props} />; }
export function ModalCloseButton(props) { return <Pressable {...props} />; }
// The read-only sheet presentation (A-EDITOR, C-SHEET-NAV): the shared card, hosted in this platform's Modal.
export function ModalSheet({ open, onClose, ...card }) {
  return <Modal visible={Boolean(open)} transparent animationType="fade" onRequestClose={onClose}>
    <SheetCard open={open} onClose={onClose} CloseButton={ModalCloseButton} {...card} />
  </Modal>;
}
export function RailModalProvider({ children }) { return <React.Fragment>{children}</React.Fragment>; }
export function RailModalHost() { return <React.Fragment />; }
export function useRailModal() { return null; }

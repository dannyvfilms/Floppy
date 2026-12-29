import React, { useCallback } from 'react';
import { Modal as NativeModal, Pressable } from 'react-native';
import { SheetCard } from './SheetCard';

export function Modal(props) { return <NativeModal {...props} />; }

// The platform supplies its rail-aware Modal. Back, Escape, the backdrop and
// the close control share one pending guard, including in full-screen dialogs.
export function DialogHost({ open, busy, onClose, children, presentation: Presentation = Modal, singleEscape }) {
  const requestClose = useCallback(() => {
    if (!busy) onClose?.();
  }, [busy, onClose]);
  return <Presentation visible={Boolean(open)} transparent animationType="fade"
    accessibilityViewIsModal onRequestClose={requestClose} {...(singleEscape ? { singleEscape } : {})}>
    {children(requestClose)}
  </Presentation>;
}

// Navigation must start below Android's status bar.
export function NavigationModal(props) { return <Modal {...props} statusBarTranslucent={false} />; }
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

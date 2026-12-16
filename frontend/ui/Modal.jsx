import React, { useCallback } from 'react';
import { Modal as NativeModal, Pressable } from 'react-native';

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

export function ModalCloseButton(props) { return <Pressable {...props} />; }
export function RailModalProvider({ children }) { return <React.Fragment>{children}</React.Fragment>; }
export function RailModalHost() { return <React.Fragment />; }
export function useRailModal() { return null; }

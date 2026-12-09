// Web keyboard adapter; native platforms retain the platform Modal.
import React, { useEffect } from 'react';
import { Modal as NativeModal, Pressable } from 'react-native';
export function Modal({ visible, onRequestClose, singleEscape = false, ...props }) {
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
  // React Native Web also closes on Escape's keyup. A caller that steps back one
  // level per press asks for the keydown handler above to be the only one.
  return <NativeModal visible={visible} onRequestClose={singleEscape ? undefined : onRequestClose} {...props} />;
}
export function ModalCloseButton(props) { return <Pressable {...props} />; }
export function RailModalProvider({ children }) { return <React.Fragment>{children}</React.Fragment>; }
export function RailModalHost() { return <React.Fragment />; }
export function useRailModal() { return null; }

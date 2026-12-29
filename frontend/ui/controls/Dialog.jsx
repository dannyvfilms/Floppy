import { DialogHost, ModalCloseButton } from '../Modal';
import { Title } from '../Title';
import { uiText } from '../uiText';
import React, { useEffect, useRef } from 'react';
import {
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
  useWindowDimensions,
} from 'react-native';
import { themePalette } from '../themePalette';

// The legacy small dialog: a centred card on a 50% black backdrop, 32rem wide,
// 1.25rem of padding, an 18px title beside a secondary close button, and 1rem
// between body blocks. These fallbacks mirror the semantic colour tokens used by
// the web controls so the same card reads correctly on a bare native surface.
const fallbackPalette = themePalette([
  'surface', 'surfaceStrong', 'surfaceBorder', 'surfaceHover', 'border', 'text', 'textMuted', 'link',
], {
  backdrop: 'rgba(0, 0, 0, 0.5)',
  radius: 8,
  focusStyle: {},
});

/**
 * Universal modal dialog.
 *
 * Presentation only: the caller owns the form, loading state and submit
 * handlers. `actions` is an optional footer slot (usually shared Button
 * elements); when it is an array each entry is rendered in the same row.
 * Full-screen content owns its close control and scrolling. In that case
 * the title names the dialog for assistive technology only.
 *
 * Platform behaviour: `onRequestClose` covers Escape on web and the Android
 * back button on native. React Native Web's Modal already traps focus and
 * restores it to the element that opened the dialog on unmount; native focus
 * return is owned by the platform. A confirmation can request initial focus
 * on its safe action. Other dialogs start on the close button.
 */
export function Dialog({
  open,
  title,
  closeLabel = uiText('Close'),
  initialFocusRef,
  onClose,
  busy = false,
  fullScreen = false,
  maxWidth = 512,
  children,
  palette,
  actions,
}) {
  const closeRef = useRef(null);
  const { height } = useWindowDimensions();
  const colors = { ...fallbackPalette, ...palette };
  const background = palette?.surfaceStrong || palette?.surface || fallbackPalette.surfaceStrong;
  const borderColor = palette?.surfaceBorder || palette?.border || fallbackPalette.surfaceBorder;
  const backdrop = palette?.overlay || palette?.backdrop || fallbackPalette.backdrop;
  const radius = colors.radius ?? fallbackPalette.radius;

  useEffect(() => {
    if (!open) return;
    // Optional call: native host refs are not focusable.
    (initialFocusRef?.current ?? closeRef.current)?.focus?.();
  }, [open, initialFocusRef]);

  return <DialogHost open={open} busy={busy} onClose={onClose}>
    {close => fullScreen ? <View accessibilityViewIsModal role="dialog" accessibilityLabel={title} style={styles.fullScreen}>
      {children}
    </View> : <View style={styles.root}>
      <Pressable
        accessible={false}
        disabled={busy}
        accessibilityElementsHidden
        importantForAccessibility="no-hide-descendants"
        onPress={close}
        style={[StyleSheet.absoluteFill, { backgroundColor: backdrop }]} />
      <View
        accessibilityViewIsModal
        role="dialog"
        accessibilityLabel={title}
        style={[
          styles.dialog,
          {
            maxWidth,
            maxHeight: Math.max(240, height - 32),
            backgroundColor: background,
            borderColor,
            borderRadius: radius,
          },
        ]}>
        <View style={styles.header}>
          <Title color={colors.text} style={styles.title}>{title}</Title>
          <ModalCloseButton
            ref={closeRef}
            accessibilityRole="button"
            accessibilityLabel={closeLabel}
            accessibilityState={{ disabled: busy }}
            disabled={busy}
            onPress={close}
            style={({ pressed, hovered, focused }) => [
              styles.close,
              {
                backgroundColor: pressed || hovered ? colors.surfaceHover : colors.surface,
                borderColor,
                borderRadius: Math.max(0, radius - 2),
              },
              focused && colors.focusStyle,
            ]}>
            <Text style={[styles.closeText, { color: colors.link || colors.text }]}>×</Text>
          </ModalCloseButton>
        </View>
        {children ? <ScrollView
          keyboardShouldPersistTaps="handled"
          style={styles.bodyWrap}
          contentContainerStyle={styles.body}>
          {children}
        </ScrollView> : null}
        {actions ? <View style={styles.actions}>{actions}</View> : null}
      </View>
    </View>}
  </DialogHost>;
}

const styles = StyleSheet.create({
  fullScreen: { flex: 1 },
  root: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 16 },
  dialog: {
    width: '100%',
    flexShrink: 1,
    padding: 20,
    borderWidth: 1,
    overflow: 'hidden',
  },
  header: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: 12,
  },
  title: { flex: 1, minWidth: 0 },
  close: {
    alignItems: 'center',
    justifyContent: 'center',
    minWidth: 34,
    paddingHorizontal: 16,
    paddingVertical: 8,
    borderWidth: 1,
  },
  closeText: { fontSize: 14, lineHeight: 20 },
  bodyWrap: { flexShrink: 1, marginTop: 16 },
  body: { gap: 16 },
  actions: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    justifyContent: 'flex-end',
    gap: 8,
    marginTop: 16,
  },
});

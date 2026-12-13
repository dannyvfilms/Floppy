import React from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Modal, ModalCloseButton } from './Modal';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { Title } from './Title';
import { Dialog } from './controls/Dialog';

// The frame both rating editors share (the scale editor and the criteria scoring sheet), and the
// read-only panels that reuse it (Statistics preferences and insights, List Information). Editors
// follow the canonical sheet-editor contract (#2439): with a platform `renderSheet` the header
// Cancel/title/primary toolbar carries the actions (or the Duo rail does), the editor owns the
// bounded keyboard-aware scroll view, every dismissal route runs through `onRequestClose`, and
// `dismissGuarded` tells the host to hold native dismissal while a draft is dirty or a mutation
// is pending. Without a presenter the editors fall back to the shared `Dialog`, exactly like the
// list and progress editors. The read-only panels keep the content-fitting card below unchanged;
// migrating those hosts is separate consumer work. `danger` is trailing body content (the scale
// editor's delete block), rendered inside the scroll/body in every host.
const MOBILE_MAX_WIDTH = 640;

export function RatingSheet({
  renderSheet, open, title, subtitle, onClose, onRequestClose, dismissGuarded = false, children, footer, palette,
  closeLabel = 'Close', fitContent = false,
  primaryLabel, primaryPendingLabel, onPrimary, primaryBusy = false, primaryDisabled = false, cancelLabel = 'Cancel', danger,
}) {
  const { width, height } = useWindowDimensions();
  const mobile = width < MOBILE_MAX_WIDTH;
  const requestClose = onRequestClose || onClose;
  // Editor path: exactly the toolbar contract the canonical presenters accept. The bounded scroll
  // view stays here because both rating editors are long (many criteria/tiers) and may open over the
  // Tracking sheet, so the body must scroll without moving the host toolbar and must not hand its
  // gesture to the sheet underneath (`nestedScrollEnabled`).
  if (renderSheet && onPrimary) return renderSheet({
    open, title, subtitle, subtitleColor: palette.textMuted, editor: true,
    onClose: requestClose, onRequestClose: requestClose,
    cancelLabel,
    primaryAction: {
      label: primaryLabel, pendingLabel: primaryPendingLabel,
      busy: primaryBusy, disabled: primaryDisabled, onPress: onPrimary,
    },
    dismissGuarded: dismissGuarded || primaryBusy,
    children: <ScrollView style={styles.sheetScroll} contentContainerStyle={styles.body}
      automaticallyAdjustKeyboardInsets nestedScrollEnabled keyboardShouldPersistTaps="handled">
      {children}
      {danger}
    </ScrollView>,
  });
  // Read-only panels handed a presenter keep the plain close-only call.
  if (renderSheet) return renderSheet({ open, title, subtitle, subtitleColor: palette.textMuted, onClose: requestClose, onRequestClose: requestClose, children });
  // Editor fallback without a presenter (the browser mounts): the shared Dialog host, with the
  // same guarded dismissal and pending primary as the sheet toolbar. The subtitle becomes the
  // body's first line because Dialog's header carries only the title.
  if (onPrimary) return <Dialog open={open} title={title} closeLabel={closeLabel} onClose={requestClose} palette={palette}
    actions={footer || <View style={styles.dialogFooter}>
      <View style={styles.footerButton}>
        <Button label={cancelLabel} tone="ghost" size="lg" width="full" disabled={primaryBusy} onPress={requestClose}
          palette={{ ...palette, ghost: { background: 'transparent', pressed: palette.surfaceStrong,
            hovered: palette.surfaceStrong, text: palette.textSecondary, border: palette.border } }} />
      </View>
      <View style={styles.footerButton}>
        <Button label={primaryLabel} pendingLabel={primaryPendingLabel} size="lg" width="full" palette={palette} busy={primaryBusy}
          disabled={primaryBusy || primaryDisabled} onPress={onPrimary} />
      </View>
    </View>}>
    {subtitle ? <Text style={[styles.subtitle, { color: palette.textMuted }]}>{subtitle}</Text> : null}
    {children}
    {danger}
  </Dialog>;
  const card = mobile
    ? { width: '100%', maxHeight: '94%', height: fitContent ? undefined : '94%', borderTopLeftRadius: 16, borderTopRightRadius: 16 }
    : { width: Math.min(560, width - 32), maxHeight: Math.min(760, height - 48), borderRadius: 14 };
  return <Modal visible={open} transparent animationType={mobile ? 'slide' : 'fade'} onRequestClose={onClose}>
    <View style={[styles.root, { justifyContent: mobile ? 'flex-end' : 'center' }]}>
      <Pressable accessible={false} style={StyleSheet.absoluteFill} onPress={onClose}>
        <View style={[StyleSheet.absoluteFill, { backgroundColor: 'rgba(9, 9, 11, 0.72)' }]} />
      </Pressable>
      <View accessibilityViewIsModal role="dialog" aria-modal accessibilityLabel={title}
        style={[styles.card, card, { backgroundColor: palette.surfaceDim || palette.background || palette.surface, borderColor: palette.border }]}>
        <View style={[styles.bar, { borderColor: palette.border }]}>
          <View style={styles.barText}>
            <Title size="bar" numberOfLines={2} color={palette.text}>{title}</Title>
            {subtitle ? <Text style={[styles.subtitle, { color: palette.textMuted }]}>{subtitle}</Text> : null}
          </View>
          <ModalCloseButton accessibilityRole="button" accessibilityLabel={closeLabel} onPress={onClose} style={styles.close}>
            <Icon spec={actionIcons.x} color={palette.textMuted} size={20} />
          </ModalCloseButton>
        </View>
        <ScrollView style={styles.scroll} contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          {children}
          {danger}
        </ScrollView>
        {footer || (onPrimary ? <View style={[styles.footer, { borderColor: palette.border }, mobile && { paddingBottom: 30 }]}>
          <View style={styles.footerButton}>
            <Button label={cancelLabel} tone="ghost" size="lg" width="full" onPress={onClose}
              palette={{ ...palette, ghost: { background: 'transparent', pressed: palette.surfaceStrong,
                hovered: palette.surfaceStrong, text: palette.textSecondary, border: palette.border } }} />
          </View>
          <View style={styles.footerButton}>
            <Button label={primaryLabel} size="lg" width="full" palette={palette} busy={primaryBusy}
              disabled={primaryBusy || primaryDisabled} onPress={onPrimary} />
          </View>
        </View> : null)}
      </View>
    </View>
  </Modal>;
}

const styles = StyleSheet.create({
  root: { flex: 1, alignItems: 'center' },
  card: { borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  bar: { flexDirection: 'row', alignItems: 'flex-start', gap: 12, paddingHorizontal: 16, paddingVertical: 14,
    borderBottomWidth: StyleSheet.hairlineWidth },
  barText: { flex: 1, gap: 2 },
  subtitle: { fontSize: 13, lineHeight: 18 },
  close: { padding: 4 },
  scroll: { flexShrink: 1 },
  sheetScroll: { flex: 1 },
  body: { padding: 16, gap: 16 },
  footer: { flexDirection: 'row', gap: 12, padding: 16, borderTopWidth: StyleSheet.hairlineWidth },
  dialogFooter: { flexDirection: 'row', gap: 12, width: '100%' },
  footerButton: { flex: 1 },
});

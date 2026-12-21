import { uiText } from './uiText';
import React from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';
import { ModalSheet } from './Modal';

// The frame both rating editors share (the scale editor and the criteria scoring sheet), and the
// read-only panels that reuse it (Statistics preferences and insights, List Information). Editors
// follow the canonical sheet-editor contract (#2439): with a platform `renderSheet` the header
// Cancel/title/primary toolbar carries the actions (or the Duo rail does), the editor owns the
// bounded keyboard-aware scroll view, every dismissal route runs through `onRequestClose`, and
// `dismissGuarded` tells the host to hold native dismissal while a draft is dirty or a mutation
// is pending. Without a presenter the editors fall back to the shared `Dialog`, exactly like the
// list and progress editors. Read-only panels use the shared `ModalSheet` card, and a panel
// that has been navigated into passes `back` so the presenter owns Back and Close (C-SHEET-NAV).
// `danger` is trailing body content (the scale
// editor's delete block), rendered inside the scroll/body in every host.
export function RatingSheet({
  renderSheet, open, title, subtitle, onClose, onRequestClose, dismissGuarded = false, children, footer, palette,
  closeLabel = uiText('Close'), fitContent = false, back,
  primaryLabel, primaryPendingLabel, onPrimary, primaryBusy = false, primaryDisabled = false, cancelLabel = uiText('Cancel'), danger,
}) {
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
  if (renderSheet) return renderSheet({ open, title, subtitle, subtitleColor: palette.textMuted, onClose: requestClose, onRequestClose: requestClose, back, children });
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
  // Read-only panels without a native presenter: the shared sheet card in the platform Modal.
  return <ModalSheet open={open} title={title} subtitle={subtitle} back={back} closeLabel={closeLabel}
    onClose={onClose} palette={palette} fitContent={fitContent} footer={footer}>
    {children}
    {danger}
  </ModalSheet>;
}

const styles = StyleSheet.create({
  subtitle: { fontSize: 13, lineHeight: 18 },
  sheetScroll: { flex: 1 },
  body: { padding: 16, gap: 16 },
  dialogFooter: { flexDirection: 'row', gap: 12, width: '100%' },
  footerButton: { flex: 1 },
});

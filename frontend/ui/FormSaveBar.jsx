import { uiLabels } from './uiText';
import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { themePalette } from './themePalette';

const defaultPalette = themePalette([
  'text', 'textSecondary', 'textMuted', 'border', 'surface', 'success', 'warning', 'danger',
]);

const defaultLabels = uiLabels({
  appearanceTitle: 'Appearance',
  appearanceCopy: 'Changes apply after saving.',
  savedTitle: 'All changes saved',
  savedCopy: 'Your preferences are up to date.',
  dirtyTitle: 'Unsaved changes',
  dirtyCopy: 'Save your preferences to keep your changes.',
  savingTitle: 'Saving changes',
  savingCopy: 'Applying your preferences…',
  errorTitle: 'Could not save changes',
  save: 'Save Preferences',
  saving: 'Saving…',
});

/** Dirty/saving/error save bar with a polite status announcement. */
export function FormSaveBar({
  appearance = false,
  dirty = false,
  saving = false,
  disabled = false,
  error,
  onSave,
  saveLabel,
  labels = {},
  palette = {},
}) {
  const copy = { ...defaultLabels, ...labels };
  const colors = { ...defaultPalette, ...palette };
  const title = error ? copy.errorTitle : appearance ? copy.appearanceTitle : saving ? copy.savingTitle : dirty ? copy.dirtyTitle : copy.savedTitle;
  const description = error || (appearance ? copy.appearanceCopy : saving ? copy.savingCopy : dirty ? copy.dirtyCopy : copy.savedCopy);
  const dot = error ? colors.danger : dirty ? colors.warning : colors.success;
  return <View style={[styles.bar, { borderColor: colors.surfaceBorder || colors.border, backgroundColor: colors.surface }, appearance && { paddingHorizontal: 16, paddingVertical: 12.8, gap: 16, borderRadius: 8 }]}>
    <View style={styles.statusRow}>
      {!appearance ? <View accessible={false} style={[styles.dot, { backgroundColor: dot }]} /> : null}
      <View accessibilityLiveRegion="polite" aria-atomic style={styles.statusCopy}>
        <Text style={[styles.title, { color: colors.text }, appearance && { fontSize: 16, lineHeight: 24, fontWeight: '500' }]}>{title}</Text>
        <Text style={[styles.copy, { color: colors.textMuted }, appearance && { fontSize: 14, lineHeight: 20 }]}>{description}</Text>
      </View>
    </View>
    <Button
      label={saveLabel || copy.save}
      pendingLabel={copy.saving}
      busy={saving}
      size={appearance ? 'lg' : 'base'}
      disabled={disabled || saving}
      onPress={onSave}
      width="full"
    />
  </View>;
}

const styles = StyleSheet.create({
  bar: { gap: 12, borderWidth: 1, borderRadius: 10, padding: 12 },
  statusRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 10 },
  dot: { width: 8, height: 8, borderRadius: 4, marginTop: 6 },
  statusCopy: { flexShrink: 1, gap: 2 },
  title: { fontSize: 13, fontWeight: '600' },
  copy: { fontSize: 12, lineHeight: 17 },
});

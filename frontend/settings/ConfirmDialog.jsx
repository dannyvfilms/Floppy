import { uiMessage, uiText } from '../ui/uiText';
import React, { useEffect, useRef, useState } from 'react';
import { StyleSheet, Text } from 'react-native';
import { Button } from '../ui/Button';
import { Dialog } from '../ui/controls/Dialog';
import { TextField } from '../ui/TextField';
import { hasSystemConfirm, systemConfirm } from '../ui/systemConfirm';
import { themePalette } from '../ui/themePalette';

const defaultPalette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'danger',
  'warning', 'overlay',
], {
  radius: 10,
  focusStyle: {},
});

export function ConfirmDialog({
  visible = false,
  title = uiText('Are you sure?'),
  message,
  warning,
  confirmLabel = uiText('Confirm'),
  cancelLabel = uiText('Cancel'),
  // Red only when confirming destroys something; a retry or an Apply is `primary`.
  confirmTone = 'danger-solid',
  requirePhrase,
  phraseLabel,
  phrasePlaceholder,
  busy = false,
  error,
  palette = {},
  onCancel,
  onConfirm,
  systemAlert = false,
  children,
}) {
  const colors = { ...defaultPalette, ...palette };
  const cancelRef = useRef(null);
  const [phrase, setPhrase] = useState('');

  useEffect(() => {
    if (!visible) setPhrase('');
  }, [visible]);

  const ready = !requirePhrase || phrase === requirePhrase;
  // A sheet paints its own dialogs inside itself, so they cannot dim the sheet's system buttons.
  // A yes/no prompt that answers at once uses the system alert on a phone. Web has no system alert.
  const system = systemAlert && hasSystemConfirm && !requirePhrase;
  useEffect(() => {
    if (system && visible) systemConfirm({ title, message, cancelLabel, confirmLabel, onCancel, onConfirm });
  }, [system, visible]);
  if (system) return null;

  return <Dialog open={visible} initialFocusRef={cancelRef} title={title} onClose={onCancel} busy={busy} maxWidth={440}
    palette={{ ...colors, surfaceStrong: colors.surface }}
    actions={<>
      <Button buttonRef={cancelRef} label={cancelLabel} tone="surface" disabled={busy} onPress={onCancel} />
      <Button label={confirmLabel} tone={confirmTone} busy={busy} disabled={!ready} onPress={onConfirm} />
    </>}>
    {message ? <Text style={[styles.copy, { color: colors.textSecondary }]}>{message}</Text> : null}
    {warning ? <Text style={[styles.warning, { color: colors.warning }]}>{warning}</Text> : null}
    {requirePhrase ? <TextField
      label={phraseLabel || uiMessage('Type %(value_1)s to confirm.', requirePhrase)}
      accessibilityLabel={phraseLabel || uiMessage('Type %(value_1)s to confirm', requirePhrase)}
      inputProps={{ autoCapitalize: 'characters' }}
      disabled={busy}
      onChangeText={setPhrase}
      placeholder={phrasePlaceholder || requirePhrase}
      value={phrase}
      palette={{ ...colors, inputBackground: colors.surfaceStrong, textSecondary: colors.text }}
    /> : null}
    {children}
    {error ? <Text accessibilityRole="alert" style={[styles.error, { color: colors.danger }]}>{error}</Text> : null}
  </Dialog>;
}

const styles = StyleSheet.create({
  copy: { fontSize: 13, lineHeight: 19 },
  warning: { fontSize: 13, lineHeight: 19, fontWeight: '600' },
  error: { fontSize: 12, lineHeight: 17 },
});

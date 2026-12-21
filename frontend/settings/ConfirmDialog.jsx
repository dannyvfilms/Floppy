import { uiMessage, uiText } from '../ui/uiText';
import React, { useEffect, useState } from 'react';
import { StyleSheet, Text } from 'react-native';
import { Button } from '../ui/Button';
import { Dialog } from '../ui/controls/Dialog';
import { TextField } from '../ui/TextField';
import { hasSystemConfirm, systemConfirm } from '../ui/systemConfirm';

const defaultPalette = {
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#52525b',
  danger: '#ef4444',
  warning: '#f59e0b',
  overlay: 'rgba(0, 0, 0, 0.6)',
  radius: 10,
  focusStyle: {},
};

const defaultButtonPalette = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  radius: 6,
  focusStyle: {},
};

export function ConfirmDialog({
  visible = false,
  title = uiText('Are you sure?'),
  message,
  warning,
  confirmLabel = uiText('Confirm'),
  cancelLabel = uiText('Cancel'),
  requirePhrase,
  phraseLabel,
  phrasePlaceholder,
  busy = false,
  error,
  palette = {},
  buttonPalette = {},
  onCancel,
  onConfirm,
  systemAlert = false,
  children,
}) {
  const colors = { ...defaultPalette, ...palette };
  const buttons = { ...defaultButtonPalette, ...buttonPalette };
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

  return <Dialog open={visible} title={title} onClose={onCancel} busy={busy} maxWidth={440}
    palette={{ ...colors, surfaceStrong: colors.surface }}
    actions={<>
      <Button label={cancelLabel} tone="surface" disabled={busy} onPress={onCancel} palette={buttons} />
      <Button label={confirmLabel} tone="danger-solid" busy={busy} disabled={!ready} onPress={onConfirm} palette={buttons} />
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

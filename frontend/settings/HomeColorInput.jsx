import React, { useState } from 'react';
import { Pressable, Text, TextInput, View } from 'react-native';
import { ConfirmDialog } from './ConfirmDialog';

// The app has no system colour picker, so a swatch opens a hex field. The
// browser version (.web) uses the browser's own colour input.
export function HomeColorInput({ value, label, disabled, onChange, labels, palette, buttonPalette }) {
  const [draft, setDraft] = useState(null);
  const valid = /^#[0-9a-f]{6}$/i.test(draft || '');
  return <>
    <Pressable accessibilityRole="button" accessibilityLabel={label} disabled={disabled} onPress={() => setDraft(value)}
      style={{ width: 44, height: 44, alignItems: 'center', justifyContent: 'center' }}>
      <View style={{ width: 28, height: 24, borderRadius: 4, backgroundColor: value }} />
    </Pressable>
    <ConfirmDialog visible={draft !== null} title={label} confirmLabel={labels.apply} palette={palette} buttonPalette={buttonPalette}
      error={draft !== null && !valid ? labels.colorError : undefined} onCancel={() => setDraft(null)}
      onConfirm={() => {
        if (!valid) return;
        onChange(draft);
        setDraft(null);
      }}>
      <TextInput accessibilityLabel={label} value={draft || ''} autoCapitalize="none" autoCorrect={false} onChangeText={setDraft}
        style={{ color: palette.text, borderColor: palette.border, borderWidth: 1, borderRadius: 6, paddingHorizontal: 12, paddingVertical: 8, fontSize: 14 }} />
    </ConfirmDialog>
  </>;
}

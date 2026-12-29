import { uiText } from '../uiText';
import React, { useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from '../Button';

function filesFrom(value) {
  if (!value || value.canceled) return [];
  if (Array.isArray(value)) return value;
  if (Array.isArray(value.files)) return value.files;
  return [value];
}

/**
 * Shared picker presentation and native adapter seam. The universal component
 * never opens a browser input: native code supplies `pickFiles({ accept,
 * multiple })`, which resolves to an array of file-like objects (or
 * `{ files }`), and receives the same `event.target.files` shape as the web
 * implementation through `onChange`.
 */
export function FilePicker({
  label,
  onChange,
  accept,
  multiple = false,
  disabled = false,
  pickFiles,
  onError,
  tone = 'surface',
  size,
  width,
  testID,
}) {
  const [busy, setBusy] = useState(false);
  const unavailable = disabled || typeof pickFiles !== 'function';
  const hint = `${multiple ? uiText('Choose one or more files') : uiText('Choose a file')}${accept ? `. Accepted types: ${accept}` : ''}`;

  async function choose() {
    if (unavailable || busy) return;
    setBusy(true);
    try {
      const files = filesFrom(await pickFiles({ accept, multiple }));
      const selected = multiple ? files : files.slice(0, 1);
      if (selected.length) {
        onChange?.({ target: { files: selected }, source: 'native', accept, multiple });
      }
    } catch (error) {
      onError?.(error);
    } finally {
      setBusy(false);
    }
  }

  return <View style={width === 'full' ? styles.full : styles.field} testID={testID}>
    <Button label={label} tone={tone} size={size} width={width} disabled={unavailable} busy={busy} onPress={choose}
      accessibilityHint={hint} />
  </View>;
}

const styles = StyleSheet.create({
  full: { alignSelf: 'stretch' },
  field: { alignSelf: 'flex-start', gap: 4 },
});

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
  palette = {},
  pickFiles,
  onError,
  testID,
}) {
  const [busy, setBusy] = useState(false);
  const unavailable = disabled || typeof pickFiles !== 'function';
  const hint = `${multiple ? 'Choose one or more files' : 'Choose a file'}${accept ? `. Accepted types: ${accept}` : ''}`;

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

  return <View style={styles.field} testID={testID}>
    <Button label={label} tone="surface" disabled={unavailable} busy={busy} onPress={choose}
      accessibilityHint={hint} palette={palette} />
  </View>;
}

const styles = StyleSheet.create({
  field: { alignSelf: 'flex-start', gap: 4 },
});

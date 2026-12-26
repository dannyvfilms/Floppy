import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';

// Collection entries and calendar releases share the same row rhythm.
export function CardRow({ leading, children, trailing, onPress, accessibilityLabel, first = false, flush = false,
  // A row that opens a sheet or picks a value is a button; the default is a destination.
  accessibilityRole = 'link', accessibilityState }) {
  const content = <>
    {leading || null}
    <View style={styles.body}>{children}</View>
    {trailing || null}
  </>;
  return onPress ? <Pressable accessibilityRole={accessibilityRole} accessibilityState={accessibilityState} accessibilityLabel={accessibilityLabel}
    onPress={onPress} style={({ pressed }) => [styles.row, first && styles.first, flush && styles.flush, pressed && styles.pressed]}>{content}</Pressable>
    : <View style={[styles.row, first && styles.first, flush && styles.flush]}>{content}</View>;
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingVertical: 8 },
  first: { paddingTop: 16 },
  flush: { paddingHorizontal: 0 },
  body: { flex: 1, minWidth: 0, gap: 3 },
  pressed: { opacity: 0.72 },
});

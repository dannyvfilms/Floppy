import React from 'react';
import { Pressable, StyleSheet } from 'react-native';
import { Icon } from './Icon';

// The circular floating action button both the Statistics preferences
// trigger and the list-detail information trigger use: a 48pt accent
// disc (transparent over Liquid Glass on iOS) with one centred glyph.
// Positioning is the caller's adapter job (web CSS, Expo safe-area
// wrapper), so the same button can sit in a rail, a toolbar or a corner.
export function FloatingActionButton({ palette, icon, label, onPress, testID, glass = false, size = 20 }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} onPress={onPress}
    testID={testID} style={({ hovered, pressed }) => [styles.fab, {
      backgroundColor: glass ? 'transparent' : hovered || pressed ? palette.accent : palette.accentStrong,
    }]}>
    <Icon spec={icon} size={size} color={glass ? palette.text : palette.accentText} />
  </Pressable>;
}

const styles = StyleSheet.create({
  fab: { width: 48, height: 48, borderRadius: 24, alignItems: 'center', justifyContent: 'center' },
});

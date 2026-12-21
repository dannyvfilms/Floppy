import React from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';
import { Icon } from './Icon';

/**
 * A round icon-only button: Now Playing's Pause, Stop and Cancel today, any
 * small round control tomorrow.
 *
 * `glyph` draws a text mark instead of an icon. `toggled` sets aria-pressed on web; give an on/off
 * button a label that names the action (Pin, Unpin), which is what native screen readers read.
 *
 * Presentation only. The caller owns the intent, the busy state and the colours
 * (`palette.surface`, `surfaceHover`, `text`, `danger`, `focusStyle`).
 */
export function IconButton({ icon, label, tone = 'default', busy = false, disabled = false, dimmed = false, size = 32, palette = {}, glyph, toggled, onPress }) {
  const color = tone === 'danger' ? palette.danger : palette.text;
  return <Pressable accessibilityRole="button" accessibilityLabel={label}
    accessibilityState={{ busy, disabled }} aria-pressed={toggled}
    hitSlop={size < 44 ? (44 - size) / 2 : undefined} disabled={disabled} onPress={onPress}
    style={({ pressed, hovered, focused }) => [
      styles.button,
      { width: size, height: size, borderRadius: size / 2,
        backgroundColor: pressed || hovered ? palette.surfaceHover : palette.surface,
        opacity: dimmed ? 0.5 : 1 },
      focused && palette.focusStyle,
    ]}>
    {busy
      ? <Text accessible={false} style={[styles.busy, { color }]}>…</Text>
      : glyph ? <Text accessible={false} style={[styles.textGlyph, { color }]}>{glyph}</Text>
        : <Icon spec={icon} color={color} size={16} style={[styles.glyph, { color }]} />}
  </Pressable>;
}

const styles = StyleSheet.create({
  button: { alignItems: 'center', justifyContent: 'center' },
  busy: { fontSize: 14, fontWeight: '700' },
  glyph: { fontSize: 14, fontWeight: '700' },
  textGlyph: { fontSize: 18, lineHeight: 22 },
});

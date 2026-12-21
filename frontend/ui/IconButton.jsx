import React from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';
import { Icon } from './Icon';

/**
 * An icon-only button for small controls. Round by default, with a square
 * shape for controls embedded in fields.
 *
 * `glyph` draws a text mark instead of an icon. `toggled` sets aria-pressed on web; give an on/off
 * button a label that names the action (Pin, Unpin), which is what native screen readers read.
 *
 * Presentation only. The caller owns the intent, the busy state and the colours
 * (`palette.surface`, `surfaceHover`, `text`, `danger`, `focusStyle`).
 */
export function IconButton({ icon, label, expanded, children, thumbnailWidth, tone = 'default', busy = false, disabled = false, dimmed = false, size = 32, palette = {}, glyph, toggled, onPress, shape = 'round', iconSize = 16, style, hitSlop }) {
  const color = tone === 'danger' ? palette.danger : palette.text;
  return <Pressable accessibilityRole="button" accessibilityLabel={label}
    accessibilityState={{ busy, disabled, ...(expanded === undefined ? {} : { expanded }) }} aria-pressed={toggled}
    hitSlop={hitSlop ?? (size < 44 ? (44 - size) / 2 : undefined)} disabled={disabled} onPress={onPress}
    style={({ pressed, hovered, focused }) => [
      styles.button,
      { width: thumbnailWidth || size, height: size, borderRadius: thumbnailWidth ? 6 : shape === 'square' ? 0 : size / 2,
        overflow: thumbnailWidth ? 'hidden' : 'visible',
        backgroundColor: pressed || hovered ? palette.surfaceHover : palette.surface,
        opacity: dimmed ? 0.5 : 1 },
      focused && palette.focusStyle,
      style,
    ]}>
    {busy
      ? <Text accessible={false} style={[styles.busy, { color }]}>…</Text>
      : children ?? (glyph ? <Text accessible={false} style={[styles.textGlyph, { color }]}>{glyph}</Text>
        : <Icon spec={icon} color={color} size={iconSize} style={[styles.glyph, { color }]} />)}
  </Pressable>;
}

const styles = StyleSheet.create({
  button: { alignItems: 'center', justifyContent: 'center' },
  busy: { fontSize: 14, fontWeight: '700' },
  glyph: { fontSize: 14, fontWeight: '700' },
  textGlyph: { fontSize: 18, lineHeight: 22 },
});

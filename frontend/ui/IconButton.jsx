import React from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';
import { Icon } from './Icon';
import { Spinner } from './Spinner';
import { TOUCH_TARGET } from './buttonSize';

/**
 * An icon-only button for small controls. Round by default, with a square
 * shape for controls embedded in fields.
 *
 * `glyph` draws a text mark instead of an icon. `toggled` sets aria-pressed on web; give an on/off
 * button a label that names the action (Pin, Unpin), which is what native screen readers read.
 * `expanded` says whether the thing the button opens is open.
 * `hint` names the icon when a mouse rests on it (web only: touch screens have no hover).
 *
 * Presentation only. The caller owns the intent, the busy state and the colours
 * (`palette.surface`, `surfaceHover`, `text`, `danger`, `focusStyle`).
 */
export function IconButton({ ref, children, icon, label, tone = 'default', busy = false, disabled = false, dimmed = false, size = 32, palette = {}, glyph, hint, toggled, expanded, onPress, onPressIn, onPressOut, shape = 'round', iconSize = 16, style, glyphStyle, hitSlop }) {
  const color = tone === 'danger' ? palette.danger : palette.text;
  return <Pressable ref={ref} accessibilityRole="button" accessibilityLabel={label}
    accessibilityState={{ busy, disabled, expanded }} aria-expanded={expanded} aria-busy={busy || undefined} aria-pressed={toggled}
    hitSlop={hitSlop ?? (size < TOUCH_TARGET ? (TOUCH_TARGET - size) / 2 : undefined)} disabled={disabled}
    onPress={onPress} onPressIn={onPressIn} onPressOut={onPressOut}
    style={({ pressed, hovered, focused }) => [
      styles.button,
      { width: size, height: size, borderRadius: shape === 'square' ? 0 : size / 2,
        backgroundColor: pressed || hovered ? palette.surfaceHover : palette.surface,
        opacity: dimmed ? 0.5 : 1 },
      focused && palette.focusStyle,
      style,
    ]}>
    {busy
      ? <Spinner size={iconSize} color={color} />
      : children ?? (glyph ? <Text accessible={false} style={[styles.textGlyph, { color }, glyphStyle]}>{glyph}</Text>
        : <Icon spec={icon} description={hint} color={color} size={iconSize} style={[styles.glyph, { color }]} />)}
  </Pressable>;
}

const styles = StyleSheet.create({
  button: { alignItems: 'center', justifyContent: 'center' },
  glyph: { fontSize: 14, fontWeight: '700' },
  textGlyph: { fontSize: 18, lineHeight: 22 },
});

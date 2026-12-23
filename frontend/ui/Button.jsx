import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Icon } from './Icon';
import { Spinner } from './Spinner';
import { TOUCH_TARGET, buttonSize } from './buttonSize';

const defaultTones = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  'danger-deep': { background: '#b91c1c', pressed: '#991b1b', hovered: '#991b1b', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'ghost-danger': { background: 'transparent', pressed: 'rgba(220, 38, 38, 0.2)', hovered: 'rgba(220, 38, 38, 0.2)', text: '#f87171', border: 'transparent' },
};

export function Button({
  label,
  children,
  tone = 'primary',
  size: requestedSize,
  width = 'auto',
  disabled: unavailable = false,
  busy = false,
  pendingLabel,
  onPress,
  accessibilityLabel,
  accessibilityHint,
  palette = {},
  icon,
  expanded,
  iconOnly = false,
  paddingX,
  diameter,
}) {
  // Busy is a pending command, even when the caller has no other validation.
  const disabled = unavailable || busy;
  const content = children ?? label;
  const size = requestedSize ?? palette.size ?? 'sm';
  // A palette may carry a tone object ({ background, pressed, ... }) under the tone's name. The app palette also
  // has a plain `surface` colour under the same key, which is not a tone and drew the button black, so only
  // objects with a background count. The surface tone otherwise follows the theme's own surface colours.
  const custom = palette[tone];
  const themedSurface = tone === 'surface' && palette.surfaceStrong ? {
    background: palette.surfaceStrong, pressed: palette.surfaceMuted || palette.surfaceStrong,
    hovered: palette.surfaceMuted || palette.surfaceStrong, text: palette.text || defaultTones.surface.text,
    border: palette.border || palette.surfaceStrong,
  } : null;
  const colors = (custom && typeof custom === 'object' && custom.background !== undefined ? custom : null)
    || themedSurface || defaultTones[tone] || defaultTones.primary;
  const text = typeof content === 'string' ? content : null;
  // Pending keeps the resting label (or an explicit pending label such as
  // "Saving…") beside a spinner instead of replacing it with an ellipsis.
  // The accessible name stays the resting label, with busy announced through
  // accessibilityState. Callers that need a stable layout use full-width
  // buttons in a flex row, where the spinner slot cannot shift neighbours.
  const shown = busy && typeof pendingLabel === 'string' ? pendingLabel : text;
  const large = size === 'lg';
  const { height, label: fontSize, lineHeight } = buttonSize(size);
  // The button may look smaller than a finger needs, so its touch area grows to the platform's minimum.
  // Sideways it stops at half the usual 8 gap, so neighbours never overlap.
  const reach = Math.max(0, (TOUCH_TARGET - (iconOnly ? styles.iconOnly.height : height)) / 2);
  const side = iconOnly ? reach : Math.min(4, reach);
  return <Pressable
    accessibilityRole="button"
    accessibilityLabel={accessibilityLabel || text || undefined}
    accessibilityHint={accessibilityHint}
    accessibilityState={{ disabled, busy, ...(expanded === undefined ? null : { expanded }) }}
    aria-busy={busy || undefined}
    disabled={disabled}
    hitSlop={{ top: reach, bottom: reach, left: side, right: side }}
    onPress={disabled ? undefined : onPress}
    style={({ pressed, hovered, focused }) => [
      styles.button,
      {
        backgroundColor: pressed ? colors.pressed : hovered ? colors.hovered : colors.background,
        borderColor: colors.border,
        borderWidth: large ? 0 : 1,
        // The button owns its corner (F-SHAPE), so no screen can reshape it: the theme's small radius, 6 by
        // default. Only an icon-only control takes the caller's radius, to be a circle.
        borderRadius: iconOnly ? palette.radius ?? 6 : palette.radiusSmall ?? 6,
        opacity: disabled ? 0.5 : 1,
        // The button owns its height (C-ACTION); a wrapped label may still make it taller.
        minHeight: height,
        paddingVertical: 4,
        // A caller that fits a value into a measured space (a date on a narrow row) may tighten the sides.
        paddingHorizontal: paddingX ?? (large ? 16 : width === 'full' ? 12 : 10),
        width: width === 'full' ? '100%' : undefined,
        alignSelf: width === 'full' ? 'stretch' : 'flex-start',
      },
      // A 40pt square for a control that is only an icon, such as a menu trigger.
      iconOnly && styles.iconOnly,
      // A sheet's round header controls are wider than the 40pt square.
      iconOnly && diameter && { width: diameter, height: diameter },
      focused && palette.focusStyle,
    ]}>
    <View style={styles.content}>
      {busy ? <Spinner size={large ? 16 : size === 'sm' ? 12 : 14} color={colors.text} />
        : icon ? <View style={[styles.icon, { color: colors.text, fontSize: size === 'sm' ? 14 : 16 }]}>
          <Icon spec={icon} color={colors.text} />
        </View> : null}
      {text === null ? content : <Text style={[styles.label, { color: colors.text, fontSize, lineHeight }]}>{shown}</Text>}
    </View>
  </Pressable>;
}

const styles = StyleSheet.create({
  button: { borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  iconOnly: { width: 40, height: 40, paddingVertical: 0, paddingHorizontal: 0 },
  content: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6 },
  icon: { alignItems: 'center', justifyContent: 'center' },
  label: { fontWeight: '600', textAlign: 'center' },
});

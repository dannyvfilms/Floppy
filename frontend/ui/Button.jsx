import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { navigationButton } from './theme';
import { Icon } from './Icon';
import { Spinner } from './Spinner';
import { TOUCH_TARGET, buttonSize } from './buttonSize';
import { buttonChip, buttonRadius, buttonTone } from './buttonTones';
import { systemFillColor } from './separatorColor';

export function Button({
  label,
  children,
  tone = 'primary',
  size = 'sm',
  width = 'auto',
  disabled: unavailable = false,
  busy = false,
  pendingLabel,
  onPress,
  accessibilityLabel,
  accessibilityHint,
  icon,
  expanded,
  iconOnly = false,
  chip = false,
  paddingX,
  navigation = false,
  diameter,
}) {
  // Navigation commands occupy the same row as adjacent destinations.
  if (navigation) {
    const compact = size === 'sm';
    return <Pressable accessibilityRole="button" accessibilityLabel={label}
      accessibilityState={{ disabled: unavailable, expanded }} aria-expanded={expanded}
      disabled={unavailable} onPress={onPress}
      style={({ pressed, hovered, focused }) => [
        styles.navigation, { borderRadius: navigationButton.radius ?? buttonRadius() },
        compact ? styles.compact : { minHeight: buttonSize(size === 'base' ? undefined : size).height },
        unavailable && styles.reserved,
        (pressed || hovered) && { backgroundColor: navigationButton.hoverDim },
        focused && navigationButton.focus,
      ]}>{children}</Pressable>;
  }
  // Busy is a pending command, even when the caller has no other validation.
  const disabled = unavailable || busy;
  const content = children ?? label;
  const colors = chip ? buttonChip(systemFillColor()) : buttonTone(tone);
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
  const reach = Math.max(0, (TOUCH_TARGET - (iconOnly ? diameter || styles.iconOnly.height : height)) / 2);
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
    style={({ pressed, hovered }) => [
      styles.button,
      {
        backgroundColor: pressed || hovered ? colors.pressed : colors.background,
        borderColor: colors.border,
        borderWidth: 1,
        // The button owns its corner (F-SHAPE): the theme's small radius, 6 by default.
        borderRadius: buttonRadius(),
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
      // A sheet's header controls are round, and wider than the 40pt square.
      iconOnly && diameter && { width: diameter, height: diameter, borderRadius: diameter / 2 },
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
  navigation: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingVertical: 8 },
  compact: { gap: 8, paddingRight: 4, paddingVertical: 6 },
  reserved: { opacity: 0, pointerEvents: 'none' },
  button: { borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  iconOnly: { width: 40, height: 40, paddingVertical: 0, paddingHorizontal: 0 },
  content: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6 },
  icon: { alignItems: 'center', justifyContent: 'center' },
  label: { fontWeight: '600', textAlign: 'center' },
});

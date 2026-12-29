import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { navigationButton, theme } from './theme';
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
  busy: pending,
  pendingLabel,
  onPress,
  accessibilityLabel,
  accessibilityHint,
  buttonRef,
  icon,
  expanded,
  selected,
  selectTrigger,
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
  const busy = Boolean(pending);
  const disabled = unavailable || busy;
  const content = children ?? label;
  const colors = chip ? buttonChip(systemFillColor()) : buttonTone(tone);
  const text = typeof content === 'string' ? content : null;
  const pendingText = typeof pendingLabel === 'string' ? pendingLabel : text;
  const large = size === 'lg';
  const { height, label: fontSize, lineHeight } = buttonSize(size);
  const labelStyle = [styles.label, { color: colors.text, fontSize, lineHeight }];
  const iconSize = 20;
  const spinnerSize = icon && !iconOnly ? iconSize : large ? 16 : size === 'sm' ? 12 : 14;
  // Let Yoga measure both labels with the current font scale. The hidden row
  // contributes its width without adding height, a focus stop, or a spinner.
  const reserve = pending !== undefined && text !== null && width !== 'full' && !iconOnly;
  const hiddenIconSize = busy ? (icon ? iconSize : 0) : spinnerSize;
  // The button may look smaller than a finger needs, so its touch area grows to the platform's minimum.
  // Sideways it stops at half the usual 8 gap, so neighbours never overlap.
  const reach = Math.max(0, (TOUCH_TARGET - (iconOnly ? diameter || styles.iconOnly.height : height)) / 2);
  const side = iconOnly ? reach : Math.min(4, reach);
  return <Pressable
    ref={buttonRef}
    accessibilityRole="button"
    accessibilityLabel={accessibilityLabel || text || undefined}
    accessibilityHint={accessibilityHint}
    accessibilityState={{ disabled, busy, ...(expanded === undefined ? null : { expanded }),
      ...(selected === undefined ? null : { selected }) }}
    aria-expanded={expanded}
    aria-pressed={selected}
    aria-busy={busy || undefined}
    disabled={disabled}
    hitSlop={{ top: reach, bottom: reach, left: side, right: side }}
    onPress={disabled ? undefined : onPress}
    style={({ pressed, hovered, focused }) => selectTrigger ? [
      styles.selectTrigger,
      selectTrigger.filter && styles.filterTrigger,
      {
        backgroundColor: selectTrigger.filter ? theme.surfaceStrong : selectTrigger.panel ? theme.panel : theme.surface,
        borderColor: selectTrigger.invalid ? theme.danger : selectTrigger.fieldBorder ? theme.fieldBorder : theme.border,
        opacity: disabled ? 0.5 : 1,
      },
      (pressed || hovered) && !disabled && { backgroundColor: selectTrigger.filter ? theme.surfaceMuted : theme.surfaceStrong },
      selectTrigger.triggerStyle,
      focused && navigationButton.focus,
    ] : [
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
    {selectTrigger ? content : <View style={styles.content}>
      {busy ? <Spinner size={spinnerSize} color={colors.text} />
        : icon ? <Icon spec={icon} color={colors.text} size={iconSize} /> : null}
      {text === null ? content : <Text style={labelStyle}>{busy ? pendingText : text}</Text>}
    </View>}
    {reserve ? <View aria-hidden style={[styles.content, styles.sizing]}>
      {hiddenIconSize ? <View style={{ width: hiddenIconSize }} /> : null}
      <Text style={labelStyle}>{busy ? text : pendingText}</Text>
    </View> : null}
  </Pressable>;
}

const styles = StyleSheet.create({
  selectTrigger: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8,
    borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 9,
  },
  filterTrigger: { minHeight: 40, paddingLeft: 16, paddingRight: 40, borderRadius: 6 },
  navigation: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingVertical: 8 },
  compact: { gap: 8, paddingRight: 4, paddingVertical: 6 },
  reserved: { opacity: 0, pointerEvents: 'none' },
  button: { borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  iconOnly: { width: 40, height: 40, paddingVertical: 0, paddingHorizontal: 0 },
  content: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6 },
  sizing: { height: 0, overflow: 'hidden', opacity: 0 },
  label: { flexShrink: 1, fontWeight: '600', textAlign: 'center' },
});

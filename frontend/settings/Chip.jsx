import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { actionIcons } from '../ui/actionIcons';
import { Icon } from '../ui/Icon';

// A filter chip is 32 high; the extra area brings touch to 44 (iOS) and 48 (Android).
const FILTER_HIT_SLOP = { top: 8, bottom: 8 };

/** Shared chip appearance and interaction. Native consumers use onPress for an
 * action; a web adapter attaches browser link props to the link mode.
 *
 * `icon` trails the label (the x of a removable chip); `large` sits beside 14px row text.
 *
 * `filter` is the category chip of a filter row (C-SELECT.3): a 32-high pill whose
 * `pressed` state is a tint, an accent label and a check. `outlined` draws the
 * resting chip as an outline, the Android form.
 */
export function Chip({ label, palette, onPress, link = false, accessibilityRole,
  accessibilityLabel, accessibilityHint, hasPopup, pressed, pill = false, icon, large = false,
  filter = false, outlined = false,
  testID, ...platformProps }) {
  const accent = palette.link || palette.accent;
  const frame = filter ? [styles.filter, {
    backgroundColor: outlined || pressed ? 'transparent' : palette.surfaceStrong,
    borderColor: pressed ? accent : outlined ? palette.border : 'transparent',
  }] : [styles.frame, {
    borderColor: palette.badgeBorder, backgroundColor: palette.badgeBackground,
    borderRadius: pill ? 9999 : 4,
  }, large && styles.large, icon && styles.withIcon];
  const text = filter ? <>
    {pressed ? <View style={[styles.filterTint, { backgroundColor: palette.accent }]} /> : null}
    {pressed ? <Icon spec={actionIcons.check} color={accent} size={16} /> : null}
    <Text style={[styles.filterText, { color: pressed ? accent : palette.textSecondary }]}>{label}</Text>
  </> : <Text numberOfLines={icon ? 1 : undefined} style={[styles.text, large && styles.largeText, icon && styles.shrink,
    { color: palette.badgeText, fontFamily: palette.fontFamily }]}>{label}</Text>;
  if (onPress || link) {
    return <Pressable accessibilityRole={accessibilityRole || (link ? 'link' : 'button')}
      accessibilityLabel={accessibilityLabel} accessibilityHint={accessibilityHint}
      aria-haspopup={hasPopup} aria-pressed={pressed}
      accessibilityState={pressed === undefined ? undefined : { selected: pressed }}
      onPress={onPress} testID={testID} hitSlop={filter ? FILTER_HIT_SLOP : undefined} {...platformProps}
      style={({ focused, hovered }) => [frame, palette.interactiveStyle,
        focused && palette.focusStyle, hovered && !filter && { backgroundColor: palette.badgeHover }]}>
      {text}
      {icon ? <Icon spec={icon} size={12} color={palette.badgeText} /> : null}
    </Pressable>;
  }
  return <View style={frame} testID={testID}>{text}</View>;
}

const styles = StyleSheet.create({
  frame: { borderWidth: 1, borderStyle: 'solid', paddingHorizontal: 8, paddingVertical: 4,
    flexShrink: 0, maxWidth: '100%', textDecorationLine: 'none' },
  filter: { minHeight: 32, flexDirection: 'row', alignItems: 'center', gap: 6, borderRadius: 9999, borderWidth: 1,
    paddingHorizontal: 12, paddingVertical: 5, overflow: 'hidden', flexShrink: 0 },
  // The accent at 15 %, drawn as a layer so it follows every theme's accent.
  filterTint: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, opacity: 0.15 },
  filterText: { fontSize: 14, lineHeight: 20, fontWeight: '500' },
  large: { paddingHorizontal: 10, paddingVertical: 3 },
  largeText: { fontSize: 14, lineHeight: 20 },
  withIcon: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  shrink: { flexShrink: 1 },
  text: { fontSize: 12, lineHeight: 16, textDecorationLine: 'none' },
});

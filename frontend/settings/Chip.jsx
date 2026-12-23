import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Icon } from '../ui/Icon';

/** Shared chip appearance and interaction. Native consumers use onPress for an
 * action; a web adapter attaches browser link props to the link mode.
 * `icon` trails the label (the x of a removable chip); `large` sits beside 14px row text.
 */
export function Chip({ label, palette, onPress, link = false, accessibilityRole,
  accessibilityLabel, accessibilityHint, hasPopup, pressed, pill = false, icon, large = false,
  testID, ...platformProps }) {
  const frame = [styles.frame, {
    borderColor: palette.badgeBorder, backgroundColor: palette.badgeBackground,
    borderRadius: pill ? 9999 : 4,
  }, large && styles.large, icon && styles.withIcon];
  const text = <Text numberOfLines={icon ? 1 : undefined} style={[styles.text, large && styles.largeText, icon && styles.shrink,
    { color: palette.badgeText, fontFamily: palette.fontFamily }]}>{label}</Text>;
  if (onPress || link) {
    return <Pressable accessibilityRole={accessibilityRole || (link ? 'link' : 'button')}
      accessibilityLabel={accessibilityLabel} accessibilityHint={accessibilityHint}
      aria-haspopup={hasPopup} aria-pressed={pressed}
      accessibilityState={pressed === undefined ? undefined : { selected: pressed }}
      onPress={onPress} testID={testID} {...platformProps}
      style={({ focused, hovered }) => [frame, palette.interactiveStyle,
        focused && palette.focusStyle, hovered && { backgroundColor: palette.badgeHover }]}>
      {text}
      {icon ? <Icon spec={icon} size={12} color={palette.badgeText} /> : null}
    </Pressable>;
  }
  return <View style={frame} testID={testID}>{text}</View>;
}

const styles = StyleSheet.create({
  frame: { borderWidth: 1, borderStyle: 'solid', paddingHorizontal: 8, paddingVertical: 4,
    flexShrink: 0, maxWidth: '100%', textDecorationLine: 'none' },
  large: { paddingHorizontal: 10, paddingVertical: 3 },
  largeText: { fontSize: 14, lineHeight: 20 },
  withIcon: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  shrink: { flexShrink: 1 },
  text: { fontSize: 12, lineHeight: 16, textDecorationLine: 'none' },
});

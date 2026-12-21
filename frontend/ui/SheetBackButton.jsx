import { uiMessage } from './uiText';
import React from 'react';
import { StyleSheet, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { Button } from './Button';

// The leading action of a sheet that has been navigated into (C-SHEET-NAV): a quiet text button
// with a chevron, named after the screen it returns to. Presenters render it in the header's
// leading slot, never a sheet body, so Back and Close can never share a row or a meaning. Its
// palette's ghost tokens make it borderless and link-coloured on every platform, and the wrapper
// gives the small button the 44 pt row a header action needs (HIG: Toolbars, Layout).
export function SheetBackButton({ label, onPress, palette }) {
  const tint = palette.link || palette.text;
  return <View style={styles.slot}>
    <Button label={label} icon={actionIcons.chevronLeft} accessibilityLabel={uiMessage('Back to %(value_1)s', label)}
      size="sm" tone="ghost" onPress={onPress}
      palette={{ ...palette, ghost: {
        background: 'transparent', pressed: palette.surfaceStrong, hovered: palette.surfaceStrong,
        text: tint, border: 'transparent',
      } }} />
  </View>;
}

const styles = StyleSheet.create({
  slot: { minHeight: 44, justifyContent: 'center', alignSelf: 'flex-start' },
});

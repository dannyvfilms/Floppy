import { uiMessage } from './uiText';
import React from 'react';
import { StyleSheet, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { Icon } from './Icon';

// The leading action of a sheet that has been navigated into (C-SHEET-NAV): a chevron alone, so
// a long parent title never crowds the header (HIG: Toolbars, "Prefer the standard symbols").
// `Control` is the presenter's own Close control, so Back and Close look like a pair on every
// platform. The parent's title stays in the accessible name. The slot keeps the 44 pt row.
export function SheetBackButton({ label, onPress, color, Control }) {
  return <View style={styles.slot}>
    <Control accessibilityRole="button" accessibilityLabel={uiMessage('Back to %(value_1)s', label)} onPress={onPress} color={color}
      style={styles.control}>
      <Icon spec={actionIcons.chevronLeft} color={color} size={22} />
    </Control>
  </View>;
}

const styles = StyleSheet.create({
  slot: { minWidth: 44, minHeight: 44, justifyContent: 'center', alignItems: 'center' },
  control: { padding: 4 },
});
